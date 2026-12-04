import csv

import pytest
from botocore.exceptions import ClientError

import verify_stale_s3 as v


@pytest.mark.parametrize('args, expected', [
    # s3_size, s3_pages, src_size, title_size, src_pages, title_pages
    ((10, None, 10, 20, 3, 3), (True, 'size_matches')),
    ((10, 3, 10, 20, 3, 2), (True, 'size_and_pages_match')),
    ((20, None, 10, 20, 3, 3), (False, 'size_matches_title')),
    ((99, None, 10, 20, 3, 3), (False, 'size_matches_neither')),
    ((None, None, 10, 20, 3, 3), (False, 'missing_in_s3')),
    ((10, 2, 10, 20, 3, 2), (False, 'pages_match_title')),
    ((10, 7, 10, 20, 3, 2), (False, 'pages_match_neither')),
    ((10, None, 10, 20, 3, 2), (False, 'unreadable_pdf')),
    # NULL/zero source values never overwrite the title value
    ((20, None, 0, 20, 3, 3), (True, 'size_matches')),
    ((10, 3, 10, 20, 0, 3), (True, 'size_matches')),
])
def test_decide(args, expected):
    assert v.decide(*args) == expected


def row(rid='a', src_size='10', title_size='20', src_pages='3', title_pages='3'):
    return {'category': 'stale', 'county': 'X', 'recordID': rid, 'src_pageCount': src_pages, 'src_fileSizeBytes': src_size,
            'src_s3FilePath': 's3://b/k', 'title_pageCount': title_pages, 'title_fileSizeBytes': title_size,
            'title_s3FilePath': 's3://b/k', 'title_modifiedBy': 'cs_updates', 'title_modifiedDateTime': 'd'}


class Client:
    def __init__(self, size=10, error=None):
        self.size, self.error = size, error

    def head_object(self, Bucket, Key):
        if self.error:
            raise ClientError({'Error': {'Code': self.error}}, 'HeadObject')
        return {'ContentLength': self.size}


def test_check_row_approves_size_match_without_download():
    result = v.check_row(Client(10), row())
    assert result['apply_ok'] is True and result['reason'] == 'size_matches' and result['s3_pages'] == ''


def test_check_row_rejects_title_correct_row():
    assert v.check_row(Client(20), row())['reason'] == 'size_matches_title'


def test_check_row_missing_object():
    assert v.check_row(Client(error='404'), row())['reason'] == 'missing_in_s3'


def test_check_row_expired_credentials_raise():
    with pytest.raises(v.ExpiredCredentials):
        v.check_row(Client(error='ExpiredToken'), row())


def test_bare_http_codes_are_not_immediately_fatal():
    for code in ('400', '403'):
        with pytest.raises(ClientError):
            v.check_row(Client(error=code), row())


def test_error_breaker_trips_on_consecutive_identical_codes_only():
    b = v.ErrorBreaker(3)
    assert [b.record_error('403'), b.record_error('403'), b.record_error('403')] == [False, False, True]
    b = v.ErrorBreaker(3)
    assert not any([b.record_error('403'), b.record_error('400'), b.record_error('403')])
    b = v.ErrorBreaker(3)
    b.record_error('403'), b.record_error('403')
    b.record_ok()
    assert not b.record_error('403')


def test_ensure_trailing_newline(tmp_path):
    p = tmp_path / 'c.csv'
    p.write_bytes(b'a,b\n1,2')
    v.ensure_trailing_newline(p)
    assert p.read_bytes() == b'a,b\n1,2\n'
    v.ensure_trailing_newline(p)
    assert p.read_bytes() == b'a,b\n1,2\n'
    v.ensure_trailing_newline(tmp_path / 'missing.csv')


class PdfClient(Client):
    def __init__(self, size, pages):
        super().__init__(size)
        import io
        from PyPDF2 import PdfWriter
        buf = io.BytesIO()
        w = PdfWriter()
        for _ in range(pages):
            w.add_blank_page(width=10, height=10)
        w.write(buf)
        self.pdf = buf.getvalue()

    def get_object(self, Bucket, Key):
        data = self.pdf

        class Body:
            def read(_):
                return data
        return {'Body': Body()}


def test_check_row_page_change_downloads_and_verifies_pages():
    changing = row(src_pages='3', title_pages='2')
    ok = v.check_row(PdfClient(10, 3), changing)
    assert ok['apply_ok'] is True and ok['reason'] == 'size_and_pages_match' and ok['s3_pages'] == 3
    wrong = v.check_row(PdfClient(10, 2), changing)
    assert wrong['apply_ok'] is False and wrong['reason'] == 'pages_match_title'


def test_check_row_other_client_error_propagates():
    with pytest.raises(ClientError):
        v.check_row(Client(error='AccessDenied'), row())


def test_cache_skips_unchanged_and_rechecks_changed_rows(tmp_path):
    out = tmp_path / 'out.csv'
    result = v.check_row(Client(10), row())
    with open(out, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=v.OUT_HEADER)
        w.writeheader()
        w.writerow(result)
    cache = v.load_cache(out)
    assert v.is_cached(cache, row())
    assert v.is_cached(cache, row(rid='A'))
    assert not v.is_cached(cache, row(src_size='11'))
    assert not v.is_cached(cache, row(rid='b'))


def test_write_approved_keeps_report_format(tmp_path):
    report = tmp_path / 'r.csv'
    rows = [row('a'), row('b')]
    with open(report, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    cache = {'a': {'apply_ok': 'True'}, 'b': {'apply_ok': 'False'}}
    approved = tmp_path / 'approved.csv'
    assert v.write_approved(report, rows, cache, approved) == 1
    out = list(csv.DictReader(open(approved)))
    assert [r['recordID'] for r in out] == ['a'] and out[0]['category'] == 'stale'

class SizeClient:
    def __init__(self, sizes=None, error=None):
        self.sizes, self.error = sizes or {}, error

    def head_object(self, Bucket, Key):
        if self.error:
            raise ClientError({'Error': {'Code': self.error}}, 'HeadObject')
        if Key not in self.sizes:
            raise ClientError({'Error': {'Code': '404'}}, 'HeadObject')
        return {'ContentLength': self.sizes[Key]}


def write_report(path, rows):
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def run_main(monkeypatch, tmp_path, client):
    monkeypatch.setattr(v, 'load_env_file', lambda path: None)
    monkeypatch.setattr(v.boto3, 'client', lambda *a, **k: client)
    monkeypatch.setattr('sys.argv', ['x', '--report', str(tmp_path / 'r.csv'), '--out', str(tmp_path / 'out.csv'),
                                     '--approved-out', str(tmp_path / 'approved.csv'), '--workers', '4'])
    v.main()


def test_main_end_to_end_approves_and_resumes(monkeypatch, tmp_path, capsys):
    rows = []
    for i in range(6):
        r = row(f'id{i}')
        r['title_s3FilePath'] = f's3://b/k{i}'
        rows.append(r)
    write_report(tmp_path / 'r.csv', rows)
    sizes = {f'k{i}': 10 if i % 2 == 0 else 20 for i in range(6)}
    run_main(monkeypatch, tmp_path, SizeClient(sizes))
    approved = [r['recordID'] for r in csv.DictReader(open(tmp_path / 'approved.csv'))]
    assert sorted(approved) == ['id0', 'id2', 'id4']
    assert len(list(csv.DictReader(open(tmp_path / 'out.csv')))) == 6

    capsys.readouterr()
    run_main(monkeypatch, tmp_path, SizeClient(error='AccessDenied'))
    assert '6 already verified, 0 to check' in capsys.readouterr().out
    assert len(list(csv.DictReader(open(tmp_path / 'out.csv')))) == 6


def test_main_circuit_breaker_stops_run_and_records_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(v, 'BREAKER_LIMIT', 3)
    rows = []
    for i in range(40):
        r = row(f'id{i}')
        r['title_s3FilePath'] = f's3://b/k{i}'
        rows.append(r)
    write_report(tmp_path / 'r.csv', rows)
    with pytest.raises(SystemExit) as exc:
        run_main(monkeypatch, tmp_path, SizeClient(error='403'))
    assert exc.value.code == 1
    assert 'consecutive ClientError 403' in capsys.readouterr().out
    assert len(list(csv.DictReader(open(tmp_path / 'out.csv')))) == 0
