"""LND-9408 read-only: S3-verify every stale row in a backfill report and emit the rows that are safe to apply.

A stale row is approved only when the values that would be written describe the real S3 object: size equals the value
to be written, and, when the page count would change, the PDF's real page count equals the value to be written.
Threaded and resumable: each result is appended to the --out CSV as it finishes and already-verified rows are skipped on
re-run. Writes nothing to any database. Needs fresh AWS_* (query_1/.env) with read access to the prod bucket.
"""
import argparse
import csv
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from verify_s3_sizes import group_of, head_size, load_env_file, page_count

HERE = Path(__file__).parent
OUT_HEADER = ['recordID', 'county', 'group', 'apply_ok', 'reason', 's3_size', 's3_pages', 'src_fileSizeBytes',
              'title_fileSizeBytes', 'src_pageCount', 'title_pageCount', 'title_modifiedBy', 'path']
SIGNATURE = ('src_fileSizeBytes', 'title_fileSizeBytes', 'src_pageCount', 'title_pageCount', 'path')
EXPIRED_CODES = {'ExpiredToken', 'ExpiredTokenException', 'RequestExpired', 'InvalidToken'}
BREAKER_LIMIT = 25
PROGRESS_EVERY = 500


class ExpiredCredentials(Exception):
    pass


class ErrorBreaker:
    """Trips after `limit` consecutive identical ClientError codes: HEAD returns bare 400/403 for expired or revoked keys, which fail every row."""

    def __init__(self, limit):
        self.limit, self.code, self.count = limit, None, 0

    def record_error(self, code):
        self.count = self.count + 1 if code == self.code else 1
        self.code = code
        return self.count >= self.limit

    def record_ok(self):
        self.code, self.count = None, 0


def ensure_trailing_newline(path):
    """Terminate a partial last line left by a crash so the next appended row starts on its own line."""
    if path.exists() and path.stat().st_size:
        with open(path, 'rb+') as f:
            f.seek(-1, 2)
            if f.read(1) not in (b'\n', b'\r'):
                f.write(b'\n')


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def effective(src, title):
    """Value the backfill would write: a NULL/zero source never overwrites the title value."""
    return src if src > 0 else title


def decide(s3_size, s3_pages, src_size, title_size, src_pages, title_pages):
    """(apply_ok, reason): the values to be written must describe the S3 object."""
    if s3_size is None:
        return False, 'missing_in_s3'
    new_size = effective(src_size, title_size)
    if s3_size != new_size:
        return False, 'size_matches_title' if s3_size == title_size else 'size_matches_neither'
    new_pages = effective(src_pages, title_pages)
    if new_pages == title_pages:
        return True, 'size_matches'
    if s3_pages is None:
        return False, 'unreadable_pdf'
    if s3_pages == new_pages:
        return True, 'size_and_pages_match'
    return False, 'pages_match_title' if s3_pages == title_pages else 'pages_match_neither'


def check_row(client, row):
    """Verify one report row against S3; returns the output record."""
    path = row['title_s3FilePath']
    src_size, title_size = to_int(row['src_fileSizeBytes']), to_int(row['title_fileSizeBytes'])
    src_pages, title_pages = to_int(row['src_pageCount']), to_int(row['title_pageCount'])
    try:
        s3_size = head_size(client, path)
        s3_pages = None
        if s3_size == effective(src_size, title_size) and effective(src_pages, title_pages) != title_pages:
            s3_pages = page_count(client, path)
    except ClientError as exc:
        if exc.response['Error']['Code'] in EXPIRED_CODES:
            raise ExpiredCredentials(str(exc))
        raise
    apply_ok, reason = decide(s3_size, s3_pages, src_size, title_size, src_pages, title_pages)
    return {'recordID': row['recordID'], 'county': row['county'], 'group': group_of(row), 'apply_ok': apply_ok,
            'reason': reason, 's3_size': '' if s3_size is None else s3_size, 's3_pages': '' if s3_pages is None else s3_pages,
            'src_fileSizeBytes': row['src_fileSizeBytes'], 'title_fileSizeBytes': row['title_fileSizeBytes'],
            'src_pageCount': row['src_pageCount'], 'title_pageCount': row['title_pageCount'],
            'title_modifiedBy': row['title_modifiedBy'], 'path': path}


def load_cache(path):
    """Previously verified rows keyed by lowercased recordID (the last row for a recordID wins)."""
    cache = {}
    if path.exists():
        with open(path, newline='') as f:
            for row in csv.DictReader(f):
                cache[row['recordID'].lower()] = row
    return cache


def is_cached(cache, row):
    """A cached result is reused only if the report row's inputs are unchanged since it was verified."""
    cached = cache.get(row['recordID'].lower())
    if cached is None:
        return False
    report_values = {**row, 'path': row['title_s3FilePath']}
    return all(str(cached[k]) == str(report_values[k]) for k in SIGNATURE)


def read_stale(report_path):
    with open(report_path, newline='') as f:
        return [row for row in csv.DictReader(f) if row['category'] == 'stale']


def write_approved(report_path, stale, cache, approved_path):
    """Write the report rows whose cached verdict is apply_ok in the same format as diff_report.csv (for --from-report)."""
    with open(report_path, newline='') as f:
        header = csv.DictReader(f).fieldnames
    approved = [row for row in stale if cache.get(row['recordID'].lower(), {}).get('apply_ok') == 'True']
    with open(approved_path, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        writer.writerows(approved)
    return len(approved)


def main():
    parser = argparse.ArgumentParser(description='Read-only: S3-verify every stale row in a backfill report; emit approved rows.')
    parser.add_argument('--report', default=str(HERE / 'diff_report.csv'))
    parser.add_argument('--out', default=str(HERE / 's3_verified.csv'), help='Result/cache CSV; re-runs skip rows already in it')
    parser.add_argument('--approved-out', default=str(HERE / 'approved_stale_report.csv'),
                        help='diff_report-format CSV of approved rows, for backfill_tbls3image.py --from-report')
    parser.add_argument('--workers', type=int, default=16)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('--workers must be >= 1')

    load_env_file(HERE / '.env')
    client = boto3.client('s3', config=Config(retries={'max_attempts': 10, 'mode': 'standard'},
                                              max_pool_connections=args.workers + 4))
    out_path = Path(args.out)
    stale = read_stale(args.report)
    cache = load_cache(out_path)
    pending = [row for row in stale if not is_cached(cache, row)]
    print(f'{len(stale)} stale rows in {args.report}; {len(stale) - len(pending)} already verified, {len(pending)} to check '
          f'with {args.workers} workers', flush=True)

    errors = Counter()
    abort = threading.Event()
    stop_reason = []
    breaker = ErrorBreaker(BREAKER_LIMIT)

    def work(row):
        if abort.is_set():
            return None
        return check_row(client, row)

    ensure_trailing_newline(out_path)
    new_file = not out_path.exists() or out_path.stat().st_size == 0
    pool = ThreadPoolExecutor(args.workers)
    try:
        with open(out_path, 'a', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=OUT_HEADER)
            if new_file:
                writer.writeheader()
            futures = {pool.submit(work, row): row for row in pending}
            done = 0
            for future in as_completed(futures):
                try:
                    result = future.result()
                except ExpiredCredentials:
                    abort.set()
                    stop_reason.append('AWS credentials expired')
                    continue
                except ClientError as exc:
                    code = exc.response['Error']['Code']
                    errors[f'ClientError:{code}'] += 1
                    if breaker.record_error(code) and not abort.is_set():
                        abort.set()
                        stop_reason.append(f'{BREAKER_LIMIT} consecutive ClientError {code} (expired, revoked or denied credentials?)')
                    continue
                except Exception as exc:
                    errors[type(exc).__name__] += 1
                    continue
                if result is None:
                    continue
                breaker.record_ok()
                writer.writerow(result)
                f.flush()
                cache[result['recordID'].lower()] = {k: str(v) for k, v in result.items()}
                done += 1
                if done % PROGRESS_EVERY == 0:
                    print(f'{done}/{len(pending)} verified', flush=True)
    except KeyboardInterrupt:
        abort.set()
        stop_reason.append('interrupted')
    finally:
        pool.shutdown(wait=True, cancel_futures=True)

    approved = write_approved(args.report, stale, cache, args.approved_out)
    verdicts = Counter((cache[r['recordID'].lower()]['group'], cache[r['recordID'].lower()]['reason'])
                       for r in stale if r['recordID'].lower() in cache)
    for (group, reason), n in sorted(verdicts.items()):
        print(f'{group:18} {reason:22} {n}')
    verified = sum(1 for r in stale if r['recordID'].lower() in cache)
    print(f'Verified {verified} of {len(stale)}; approved {approved}; results {args.out}; approved report {args.approved_out}')
    if stop_reason:
        print(f'STOPPED: {stop_reason[0]}. Fix the cause (for credentials, refresh query_1/.env) and re-run the same command to resume.')
    if errors:
        print(f'Rows not recorded (will be retried on re-run): {dict(errors)}')
    if stop_reason or errors:
        raise SystemExit(1)


if __name__ == '__main__':
    main()