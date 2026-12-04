import csv
import json
from collections import Counter
from datetime import datetime
from types import SimpleNamespace

import pyodbc
import pytest

import backfill_tbls3image as b


def img(record_id='a', path='s3://x', page=1, size=10):
    return SimpleNamespace(recordID=record_id, s3FilePath=path, pageCount=page, fileSizeBytes=size,
                           _ModifiedBy='u', _ModifiedDateTime='2026-01-01')


def args(**kw):
    base = dict(since=None, until=None, counties=None, apply=False, retries=3, workers=2)
    base.update(kw)
    return SimpleNamespace(**base)


def test_partitions_cover_all_hex_prefixes_plus_other():
    assert len(b.PARTITIONS) == 257 == len(set(b.PARTITIONS))
    assert b.PARTITIONS[-1] == b.OTHER and b.PARTITIONS[0] == '00' and 'ff' in b.PARTITIONS


def test_source_query_prefix_only():
    sql, params = b.source_query('ab', None, None, None)
    assert params == ['ab%'] and 'recordID LIKE ?' in sql and '_ModifiedDateTime' not in sql and 'JOIN' not in sql


def test_source_query_other_partition_has_no_prefix_param():
    sql, params = b.source_query(b.OTHER, None, None, None)
    assert params == [] and 'NOT LIKE' in sql


def test_source_query_param_order_matches_placeholders():
    sql, params = b.source_query('ab', '2025-01-01', '2025-02-01', ['BOWIE', 'FANNIN'])
    assert params == ['2025-01-01', '2025-02-01', 'ab%', 'BOWIE', 'FANNIN']
    assert sql.count('?') == len(params)
    assert sql.index('_ModifiedDateTime >=') < sql.index('LIKE ?') < sql.index('CountyName IN')


def test_is_transient():
    assert b.is_transient(pyodbc.OperationalError('08S01', 'link failure'))
    assert b.is_transient(pyodbc.Error('40001', 'deadlock'))
    assert not b.is_transient(pyodbc.ProgrammingError('42S02', 'bad table'))
    assert not b.is_transient(ValueError('x'))


def test_classify_categories():
    assert b.classify(img(), None) == 'missing_in_title'
    assert b.classify(img(path='s3://a'), img(path='s3://b')) == 's3path_differs'
    assert b.classify(img(page=None, size=0), img()) == 'source_null'
    assert b.classify(img(page=3, size=10), img(page=3, size=10)) == 'match'
    assert b.classify(img(page=4, size=10), img(page=3, size=10)) == 'stale'
    assert b.classify(img(page=None, size=20), img(page=3, size=10)) == 'stale'


def test_fetch_title_keys_are_lowercase():
    class Cursor:
        def execute(self, sql, params):
            self.params = params

        def fetchall(self):
            return [img('AB-CD')]

    assert list(b.fetch_title(Cursor(), ['AB-CD']).keys()) == ['ab-cd']


def test_state_resume_signature_and_restart(tmp_path):
    path = tmp_path / 'state.json'
    sig = {'since': None, 'until': None, 'counties': []}
    state = b.State(path, sig, restart=False)
    assert not state.is_done('00')
    state.record('00', {'totals': {'match': 1}, 'updated': 0, 'unexpected': 0, 'report_rows': 0})
    assert b.State(path, sig, restart=False).is_done('00')
    with pytest.raises(SystemExit):
        b.State(path, {'since': '2025-01-01', 'until': None, 'counties': []}, restart=False)
    assert not b.State(path, {'since': '2025-01-01', 'until': None, 'counties': []}, restart=True).is_done('00')
    assert not path.exists() or json.loads(path.read_text())['partitions'] == {}


def run(monkeypatch, tmp_path, outcomes):
    """Drive run_partition with a scripted sequence of process_partition outcomes (exceptions or results)."""
    sleeps = []
    monkeypatch.setattr(b, 'sleep', sleeps.append)
    calls = iter(outcomes)

    def fake(partition, a):
        outcome = next(calls)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(b, 'process_partition', fake)
    state = b.State(tmp_path / 's.json', {}, restart=False)
    ok = b.run_partition('ab', args(), state, tmp_path / 'parts')
    return ok, state, sleeps


def test_run_partition_retries_transient_then_checkpoints(monkeypatch, tmp_path):
    result = (Counter(match=2, stale=1), [('stale', img('r1', page=4), img('r1', page=3))], 0, 0)
    ok, state, sleeps = run(monkeypatch, tmp_path, [pyodbc.OperationalError('08S01', 'x'),
                                                    pyodbc.OperationalError('08S01', 'x'), result])
    assert ok and state.is_done('ab') and sleeps == [5, 10]
    assert state.data['partitions']['ab']['totals'] == {'match': 2, 'stale': 1}
    assert (tmp_path / 'parts' / 'ab.csv').read_text().count('\n') == 2


def test_run_partition_gives_up_after_retries_and_does_not_checkpoint(monkeypatch, tmp_path):
    err = pyodbc.OperationalError('08S01', 'x')
    ok, state, _ = run(monkeypatch, tmp_path, [err, err, err])
    assert not ok and not state.is_done('ab')


def test_run_partition_nontransient_fails_immediately(monkeypatch, tmp_path):
    ok, state, sleeps = run(monkeypatch, tmp_path, [ValueError('boom')])
    assert not ok and not state.is_done('ab') and sleeps == []


class OutputCursor:
    """Fake cursor: each execute pops the next OUTPUT result (a row tuple, or None for a no-match UPDATE)."""

    def __init__(self, outputs):
        self.outputs, self.calls, self.current = iter(outputs), [], []

    def execute(self, sql, *params):
        self.calls.append(params)
        row = next(self.outputs)
        self.current = [] if row is None else [row]

    def fetchall(self):
        return self.current

    def close(self):
        pass


class OutputConn:
    def __init__(self, outputs, log=None):
        self.cur = OutputCursor(outputs)
        self.commits = 0
        self.log = log

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1
        if self.log is not None:
            self.log.append(('commit', self.commits))

    def rollback(self):
        self.rolled_back = True


def out_row(rid, old_page, old_size, new_page, new_size, old_by='cs_updates', old_dt=datetime(2026, 7, 13, 9, 30, 15, 123000)):
    return (rid, 's3://x', old_page, old_size, old_by, old_dt, new_page, new_size, b.STAMP)


def test_update_sql_stamps_ticket_and_outputs_before_values():
    assert "_ModifiedBy = 'LND-9408'" in b.UPDATE_SQL and 'CURRENT_USER' not in b.UPDATE_SQL
    assert 'deleted.pageCount' in b.UPDATE_SQL and 'deleted._ModifiedDateTime' in b.UPDATE_SQL
    assert b.UPDATE_SQL.index('OUTPUT') < b.UPDATE_SQL.index('WHERE')


def test_apply_updates_uses_title_recordid_counts_matches_and_logs_before_values(tmp_path):
    conn = OutputConn([out_row('a1', 3, 30, 5, 50), None])
    stale = [('stale', img('A1', page=5, size=50), img('a1', page=3, size=30)),
             ('stale', img('B2', page=None, size=60), img('b2', page=2, size=20))]
    rollback = b.RollbackLog(tmp_path / 'rb.csv')
    assert b.apply_updates(conn, stale, rollback) == (1, 1)
    assert conn.cur.calls[0] == (5, 50, 'a1', 's3://x', 5, 50)
    assert conn.cur.calls[1] == (2, 60, 'b2', 's3://x', 2, 60)
    assert conn.commits == 1
    rows = list(csv.DictReader(open(tmp_path / 'rb.csv')))
    assert rows == [{'recordID': 'a1', 's3FilePath': 's3://x', 'old_pageCount': '3', 'old_fileSizeBytes': '30',
                     'old_ModifiedBy': 'cs_updates', 'old_ModifiedDateTime': '2026-07-13 09:30:15.123',
                     'new_pageCount': '5', 'new_fileSizeBytes': '50', 'new_ModifiedBy': 'LND-9408'}]


def test_rollback_is_written_before_each_commit(monkeypatch, tmp_path):
    monkeypatch.setattr(b, 'COMMIT_EVERY', 2)
    events = []
    rollback = b.RollbackLog(tmp_path / 'rb.csv')
    real_write = rollback.write
    rollback.write = lambda rows: (events.append(('write', len(rows))), real_write(rows))[1]
    conn = OutputConn([out_row(f'r{i}', 1, 1, 2, 2) for i in range(3)], events)
    stale = [('stale', img(f'r{i}', page=2, size=2), img(f'r{i}', page=1, size=1)) for i in range(3)]
    assert b.apply_updates(conn, stale, rollback) == (3, 0)
    assert events == [('write', 2), ('commit', 1), ('write', 1), ('commit', 2)]


def test_rollback_keeps_nulls_distinct_from_empty_strings(tmp_path):
    rollback = b.RollbackLog(tmp_path / 'rb.csv')
    rollback.write([('a', 's3://x', None, None, None, None, 5, 50, 'LND-9408'), ('b', 's3://x', 1, 1, '', None, 5, 50, 'LND-9408')])
    rows = list(csv.DictReader(open(tmp_path / 'rb.csv')))
    assert rows[0]['old_pageCount'] == rows[0]['old_ModifiedBy'] == rows[0]['old_ModifiedDateTime'] == b.NULL_TOKEN
    assert rows[1]['old_ModifiedBy'] == ''


def test_failed_batch_rolls_back_and_does_not_log_uncommitted_rows(tmp_path):
    class Boom(OutputCursor):
        def execute(self, sql, *params):
            if len(self.calls) == 1:
                raise ValueError('boom')
            super().execute(sql, *params)

    conn = OutputConn([out_row('r0', 1, 1, 2, 2)])
    conn.cur = Boom([out_row('r0', 1, 1, 2, 2)])
    stale = [('stale', img(f'r{i}', page=2, size=2), img(f'r{i}', page=1, size=1)) for i in range(2)]
    rollback = b.RollbackLog(tmp_path / 'rb.csv')
    with pytest.raises(ValueError):
        b.apply_updates(conn, stale, rollback)
    assert conn.rolled_back and not (tmp_path / 'rb.csv').exists()


def test_recheck_applies_only_rows_still_stale(monkeypatch):
    source = {'a': img('a', page=5, size=50), 'b': img('b', page=3, size=30), 'c': img('c', path='s3://new')}
    titles = {'a': img('a', page=3, size=30), 'b': img('b', page=3, size=30), 'c': img('c', path='s3://old'),
              'd': img('d')}
    monkeypatch.setattr(b, 'fetch_source_by_ids', lambda cursor, ids: source)
    monkeypatch.setattr(b, 'fetch_title', lambda cursor, ids: titles)
    applied = []
    monkeypatch.setattr(b, 'apply_updates', lambda conn, stale, rollback: applied.extend(s[1].recordID for s in stale) or (len(stale), 0))
    conn = SimpleNamespace(cursor=lambda: None)

    totals, updated, unexpected = b.recheck_and_apply(None, conn, ['a', 'b', 'c', 'D', 'e'], apply=True)
    assert dict(totals) == {'stale': 1, 'match': 1, 's3path_differs': 1, 'missing_in_source': 2}
    assert applied == ['a'] and (updated, unexpected) == (1, 0)


def test_recheck_skips_rows_whose_source_changed_since_report(monkeypatch):
    source = {'a': img('a', page=5, size=50), 'b': img('b', page=9, size=90)}
    titles = {'a': img('a', page=3, size=30), 'b': img('b', page=3, size=30)}
    monkeypatch.setattr(b, 'fetch_source_by_ids', lambda cursor, ids: source)
    monkeypatch.setattr(b, 'fetch_title', lambda cursor, ids: titles)
    applied = []
    monkeypatch.setattr(b, 'apply_updates', lambda conn, stale, rollback: applied.extend(s[1].recordID for s in stale) or (len(stale), 0))
    expected = {'a': (5, 50), 'b': (4, 40)}
    totals, updated, unexpected = b.recheck_and_apply(None, SimpleNamespace(cursor=lambda: None), ['a', 'b'], apply=True,
                                                      expected=expected)
    assert dict(totals) == {'stale': 1, 'changed_since_report': 1}
    assert applied == ['a']


def test_recheck_without_apply_never_writes(monkeypatch):
    monkeypatch.setattr(b, 'fetch_source_by_ids', lambda cursor, ids: {'a': img('a', page=5)})
    monkeypatch.setattr(b, 'fetch_title', lambda cursor, ids: {'a': img('a', page=3)})
    monkeypatch.setattr(b, 'apply_updates', lambda *a: pytest.fail('must not write in verify mode'))
    totals, updated, unexpected = b.recheck_and_apply(None, SimpleNamespace(cursor=lambda: None), ['a'], apply=False)
    assert totals['stale'] == 1 and (updated, unexpected) == (0, 0)
