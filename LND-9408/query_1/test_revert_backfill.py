from datetime import datetime

import backfill_tbls3image as b
import revert_backfill as r

OLD_DT = datetime(2026, 7, 13, 9, 30, 15, 123000)


class Table:
    """Minimal in-memory tblS3Image honoring the revert guard, so the test exercises the real CSV round trip."""

    def __init__(self, rows):
        self.rows = {row['recordID']: dict(row) for row in rows}


class Cursor:
    def __init__(self, table):
        self.table, self.rowcount, self.result = table, 0, 0

    def matches(self, rid, path, page, size):
        row = self.table.rows.get(rid)
        return row if row and row['path'] == path and row['by'] == 'LND-9408' and \
            (-1 if row['page'] is None else row['page']) == page and (-1 if row['size'] is None else row['size']) == size else None

    def execute(self, sql, *params):
        if sql.lstrip().startswith('UPDATE'):
            page, size, by, dt, rid, path, gpage, gsize = params
            row = self.matches(rid, path, gpage, gsize)
            self.rowcount = 1 if row else 0
            if row:
                row.update(page=page, size=size, by=by, dt=dt)
        else:
            self.result = 1 if self.matches(*params) else 0

    def fetchone(self):
        return (self.result,)

    def close(self):
        pass


class Conn:
    def __init__(self, table):
        self.table, self.commits = table, 0

    def cursor(self):
        return Cursor(self.table)

    def commit(self):
        self.commits += 1

    def rollback(self):
        raise AssertionError('no rollback expected')


def seed():
    return [{'recordID': 'a', 'path': 's3://x', 'page': 3, 'size': 30, 'by': 'cs_updates', 'dt': OLD_DT},
            {'recordID': 'b', 'path': 's3://x', 'page': None, 'size': None, 'by': None, 'dt': None}]


def backfill(table, tmp_path):
    """Run the real apply_updates logic against the fake table's before values to produce a genuine rollback CSV."""
    log = b.RollbackLog(tmp_path / 'rb.csv')
    pending = []
    for rid, new_page, new_size in (('a', 5, 50), ('b', 7, 70)):
        row = table.rows[rid]
        pending.append((rid, row['path'], row['page'], row['size'], row['by'], row['dt'], new_page, new_size, b.STAMP))
        row.update(page=new_page, size=new_size, by=b.STAMP, dt=datetime(2026, 12, 3))
    log.write(pending)
    return tmp_path / 'rb.csv'


def test_round_trip_restores_every_before_value_including_nulls(tmp_path):
    table = Table(seed())
    csv_path = backfill(table, tmp_path)
    assert table.rows['a']['by'] == 'LND-9408'
    restored, skipped = r.revert(Conn(table), r.load_rows([csv_path]), apply=True)
    assert (restored, skipped) == (2, 0)
    assert table.rows == {row['recordID']: row for row in seed()}


def test_dry_run_counts_but_writes_nothing(tmp_path):
    table = Table(seed())
    csv_path = backfill(table, tmp_path)
    restored, skipped = r.revert(Conn(table), r.load_rows([csv_path]), apply=False)
    assert (restored, skipped) == (2, 0)
    assert table.rows['a']['by'] == 'LND-9408'


def test_rows_edited_after_the_backfill_are_not_overwritten(tmp_path):
    table = Table(seed())
    csv_path = backfill(table, tmp_path)
    table.rows['a'].update(by='operator', page=9)
    table.rows['b'].update(size=71)
    assert r.revert(Conn(table), r.load_rows([csv_path]), apply=True) == (0, 2)
    assert table.rows['a']['page'] == 9 and table.rows['b']['size'] == 71


def test_revert_is_idempotent(tmp_path):
    table = Table(seed())
    csv_path = backfill(table, tmp_path)
    r.revert(Conn(table), r.load_rows([csv_path]), apply=True)
    assert r.revert(Conn(table), r.load_rows([csv_path]), apply=True) == (0, 2)
    assert table.rows == {row['recordID']: row for row in seed()}


def test_row_updated_twice_unwinds_to_original(tmp_path):
    table = Table(seed())
    log = b.RollbackLog(tmp_path / 'rb.csv')
    row = table.rows['a']
    log.write([('a', 's3://x', 3, 30, 'cs_updates', OLD_DT, 5, 50, b.STAMP)])
    row.update(page=5, size=50, by=b.STAMP, dt=datetime(2026, 12, 3))
    log.write([('a', 's3://x', 5, 50, b.STAMP, datetime(2026, 12, 3), 6, 60, b.STAMP)])
    row.update(page=6, size=60, by=b.STAMP, dt=datetime(2026, 12, 4))
    assert r.revert(Conn(table), r.load_rows([tmp_path / 'rb.csv']), apply=True) == (2, 0)
    assert table.rows['a'] == seed()[0]
