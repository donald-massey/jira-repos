import pytest
from botocore.exceptions import ClientError

import verify_s3_sizes as v


def row(modified_by='cs_updates', county='Orange'):
    return {'title_modifiedBy': modified_by, 'county': county}


def test_group_of():
    assert v.group_of(row('LND-8093', 'SANAUGUSTINE')) == 'lnd8093'
    assert v.group_of(row('cs_updates', 'SANAUGUSTINE')) == 'san_augustine'
    assert v.group_of(row('cs_updates', 'Orange')) == 'cs_updates_other'
    assert v.group_of(row('LND-7726', 'Orange')) == 'other'


@pytest.mark.parametrize('s3, src, title, expected', [
    (10, 10, 20, 'matches_source'), (20, 10, 20, 'matches_title'), (10, 10, 10, 'matches_both'), (5, 10, 20, 'matches_neither')])
def test_verdict_for(s3, src, title, expected):
    assert v.verdict_for(s3, src, title) == expected


def test_parse_s3_path():
    assert v.parse_s3_path('s3://b/tx/c/ab/x.pdf') == ('b', 'tx/c/ab/x.pdf')
    with pytest.raises(ValueError):
        v.parse_s3_path('s3://bucket-only')


class Client:
    def __init__(self, error=None):
        self.error = error

    def head_object(self, Bucket, Key):
        if self.error:
            raise ClientError({'Error': {'Code': self.error}}, 'HeadObject')
        return {'ContentLength': 42}


def test_page_count_reads_pdf_and_handles_bad_input():
    import io
    from PyPDF2 import PdfWriter
    buf = io.BytesIO()
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=10, height=10)
    w.write(buf)

    class Body:
        def __init__(self, data):
            self.data = data

        def read(self):
            return self.data

    class PdfClient:
        def __init__(self, data):
            self.data = data

        def get_object(self, Bucket, Key):
            return {'Body': Body(self.data)}

    assert v.page_count(PdfClient(buf.getvalue()), 's3://b/k.pdf') == 3
    assert v.page_count(PdfClient(b'not a pdf'), 's3://b/k.pdf') is None


def test_page_count_download_errors_propagate():
    class Failing:
        def __init__(self, exc):
            self.exc = exc

        def get_object(self, Bucket, Key):
            if isinstance(self.exc, ClientError):
                raise self.exc

            class Body:
                def read(_):
                    raise self.exc
            return {'Body': Body()}

    with pytest.raises(ClientError):
        v.page_count(Failing(ClientError({'Error': {'Code': '404'}}, 'GetObject')), 's3://b/k.pdf')
    with pytest.raises(OSError):
        v.page_count(Failing(OSError('connection reset')), 's3://b/k.pdf')


def test_head_size_found_missing_and_error():
    assert v.head_size(Client(), 's3://b/k') == 42
    assert v.head_size(Client('404'), 's3://b/k') is None
    with pytest.raises(ClientError):
        v.head_size(Client('AccessDenied'), 's3://b/k')