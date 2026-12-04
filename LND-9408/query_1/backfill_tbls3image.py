"""LND-9408 one-off: refresh stale countyScansTitle tblS3Image pageCount/fileSizeBytes from cs_digital (dry run unless --apply).

With --apply every updated row is stamped _ModifiedBy = 'LND-9408' and its before values are written to a rollback CSV;
revert_backfill.py restores from that CSV.

Resumable: the source table is split into 257 recordID-prefix partitions. Each finished partition is checkpointed, so a crash,
dropped connection or Ctrl+C resumes from the unfinished partitions only. Transient DB errors reconnect and retry the partition.
"""
import argparse
import csv
import json
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import pyodbc

HERE = Path(__file__).parent
REPORT = HERE / 'diff_report.csv'
BATCH = 20000
CHUNK = 500
ID_CHUNK = 2000
COMMIT_EVERY = 200
ACTIONABLE = ('stale', 's3path_differs')
OTHER = 'other'
PREFIXES = [a + b for a in '0123456789abcdef' for b in '0123456789abcdef']
PARTITIONS = PREFIXES + [OTHER]
TRANSIENT_SQLSTATES = ('08S01', '08001', '08003', '08004', 'HYT00', 'HYT01', '40001', '40501', '40613')
REPORT_HEADER = ['category', 'recordID', 'src_pageCount', 'src_fileSizeBytes', 'src_s3FilePath', 'title_pageCount',
                 'title_fileSizeBytes', 'title_s3FilePath', 'title_modifiedBy', 'title_modifiedDateTime']

TITLE_SQL = """
SELECT recordID, s3FilePath, pageCount, fileSizeBytes, _ModifiedBy, _ModifiedDateTime
FROM [countyscanstitle].[dbo].[tblS3Image] WITH (NOLOCK)
WHERE recordID IN ({marks})
"""

SOURCE_BY_ID_SQL = """
SELECT recordID, s3FilePath, pageCount, fileSizeBytes
FROM [cs_digital].[dbo].[tblS3Image] WITH (NOLOCK)
WHERE recordID IN ({marks})
"""

COUNTY_SQL = """
SELECT R.recordID, C.CountyName
FROM [cs_digital].[dbo].[tblrecord] R WITH (NOLOCK)
INNER JOIN [cs_digital].[dbo].[tbllookupCounties] C ON C.CountyID = R.countyID
WHERE R.recordID IN ({marks})
"""

STAMP = 'LND-9408'
NULL_TOKEN = '<NULL>'
ROLLBACK_HEADER = ['recordID', 's3FilePath', 'old_pageCount', 'old_fileSizeBytes', 'old_ModifiedBy', 'old_ModifiedDateTime',
                   'new_pageCount', 'new_fileSizeBytes', 'new_ModifiedBy']

UPDATE_SQL = f"""
UPDATE [countyscanstitle].[dbo].[tblS3Image]
SET pageCount = ?, fileSizeBytes = ?, _ModifiedBy = '{STAMP}', _ModifiedDateTime = GETDATE()
OUTPUT inserted.recordID, inserted.s3FilePath, deleted.pageCount, deleted.fileSizeBytes, deleted._ModifiedBy,
       deleted._ModifiedDateTime, inserted.pageCount, inserted.fileSizeBytes, inserted._ModifiedBy
WHERE recordID = CAST(? AS varchar(36))
  AND s3FilePath = CAST(? AS varchar(1000))
  AND (ISNULL(pageCount, -1) <> ? OR ISNULL(fileSizeBytes, -1) <> ?)
"""

sleep = time.sleep
print_lock = threading.Lock()


def log(message):
    with print_lock:
        print(f'{datetime.now():%H:%M:%S} {message}', flush=True)


def connect(prefix, read_only):
    driver = os.environ[f'{prefix}_DRIVER']
    if not driver.startswith('{'):
        driver = '{' + driver + '}'
    conn_str = (f"DRIVER={driver};SERVER={os.environ[f'{prefix}_SERVER']};DATABASE={os.environ[f'{prefix}_DATABASE']};"
                f"UID={os.environ[f'{prefix}_UID']};PWD={os.environ[f'{prefix}_PWD']};TrustServerCertificate=yes")
    if read_only:
        conn_str += ';ApplicationIntent=ReadOnly'
    conn = pyodbc.connect(conn_str, timeout=15)
    conn.timeout = 600
    return conn


def is_transient(exc):
    """Connection/timeout/deadlock errors worth a reconnect and retry."""
    if isinstance(exc, (pyodbc.OperationalError, pyodbc.InterfaceError)):
        return True
    return isinstance(exc, pyodbc.Error) and bool(exc.args) and exc.args[0] in TRANSIENT_SQLSTATES


def source_query(partition, since, until, counties):
    """Build (sql, params) selecting one recordID-prefix partition of cs_digital tblS3Image."""
    where, params = [], []
    if since:
        where.append('S._ModifiedDateTime >= CAST(? AS datetime)')
        params.append(since)
    if until:
        where.append('S._ModifiedDateTime < CAST(? AS datetime)')
        params.append(until)
    if partition == OTHER:
        where.append("S.recordID NOT LIKE '[0-9a-fA-F][0-9a-fA-F]%'")
    else:
        where.append('S.recordID LIKE ?')
        params.append(partition + '%')
    join = ''
    if counties:
        join = ('INNER JOIN [cs_digital].[dbo].[tblrecord] R WITH (NOLOCK) ON R.recordID = S.recordID\n'
                'INNER JOIN [cs_digital].[dbo].[tbllookupCounties] C ON C.CountyID = R.countyID\n')
        where.append(f"C.CountyName IN ({','.join('?' * len(counties))})")
        params.extend(counties)
    sql = ('SELECT S.recordID, S.s3FilePath, S.pageCount, S.fileSizeBytes\n'
           'FROM [cs_digital].[dbo].[tblS3Image] S WITH (NOLOCK)\n' + join + 'WHERE ' + '\n  AND '.join(where))
    return sql, params


def fetch_title(cursor, record_ids):
    """Title rows keyed by lowercased recordID. CAST keeps params varchar: nvarchar params force a column conversion and scan."""
    found = {}
    for i in range(0, len(record_ids), CHUNK):
        chunk = record_ids[i:i + CHUNK]
        marks = ','.join(['CAST(? AS varchar(36))'] * len(chunk))
        cursor.execute(TITLE_SQL.format(marks=marks), chunk)
        for row in cursor.fetchall():
            found[str(row.recordID).lower()] = row
    return found


def resolve_values(src, title):
    """Per-field values to write: a NULL/zero source value never overwrites the title value (matches the pipeline)."""
    page_count = src.pageCount if src.pageCount and src.pageCount > 0 else title.pageCount
    file_size = src.fileSizeBytes if src.fileSizeBytes and src.fileSizeBytes > 0 else title.fileSizeBytes
    return page_count, file_size


def classify(src, title):
    if title is None:
        return 'missing_in_title'
    if src.s3FilePath != title.s3FilePath:
        return 's3path_differs'
    if not any(value and value > 0 for value in (src.pageCount, src.fileSizeBytes)):
        return 'source_null'
    if resolve_values(src, title) == (title.pageCount, title.fileSizeBytes):
        return 'match'
    return 'stale'


def rollback_value(value):
    """CSV form of a before/after value: NULL is an explicit token so it survives the round trip distinct from ''."""
    if value is None:
        return NULL_TOKEN
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
    return str(value)


class RollbackLog:
    """Append-only, fsynced CSV of every updated row's before values; written before the commit that makes the update permanent."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def write(self, rows):
        if not rows:
            return
        with self.lock:
            new_file = not self.path.exists() or self.path.stat().st_size == 0
            with open(self.path, 'a', newline='') as f:
                writer = csv.writer(f)
                if new_file:
                    writer.writerow(ROLLBACK_HEADER)
                writer.writerows([rollback_value(v) for v in row] for row in rows)
                f.flush()
                os.fsync(f.fileno())


def apply_updates(conn, stale, rollback):
    """Update stale rows, recording each row's true before values (from OUTPUT deleted.*) to `rollback` before every commit."""
    cursor = conn.cursor()
    updated = unexpected = 0
    pending = []
    try:
        for n, (_, src, title) in enumerate(stale, 1):
            page_count, file_size = resolve_values(src, title)
            cursor.execute(UPDATE_SQL, page_count, file_size, title.recordID, src.s3FilePath, page_count, file_size)
            changed = cursor.fetchall()
            if len(changed) == 1:
                updated += 1
                pending.append(tuple(changed[0]))
            else:
                unexpected += 1
            if n % COMMIT_EVERY == 0:
                rollback.write(pending)
                pending = []
                conn.commit()
        rollback.write(pending)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
    return updated, unexpected


class State:
    """Thread-safe checkpoint of finished partitions; the JSON file is the commit marker for each partition."""

    def __init__(self, path, signature, restart):
        self.path = path
        self.lock = threading.Lock()
        if restart and path.exists():
            path.unlink()
        data = json.loads(path.read_text()) if path.exists() else None
        if data and data['signature'] != signature:
            raise SystemExit(f'{path.name} was created with different --since/--until/--counties '
                             f'({data["signature"]}). Re-run with --restart to discard it.')
        self.data = data or {'signature': signature, 'partitions': {}}

    def is_done(self, partition):
        return partition in self.data['partitions']

    def record(self, partition, entry):
        with self.lock:
            self.data['partitions'][partition] = entry
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data))
            os.replace(tmp, self.path)


def part_path(parts_dir, partition):
    return parts_dir / f'{partition}.csv'


def write_part(parts_dir, partition, report):
    parts_dir.mkdir(exist_ok=True)
    tmp = parts_dir / f'{partition}.tmp'
    with open(tmp, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(REPORT_HEADER)
        for category, src, title in report:
            writer.writerow([category, src.recordID, src.pageCount, src.fileSizeBytes, src.s3FilePath, title.pageCount,
                             title.fileSizeBytes, title.s3FilePath, title._ModifiedBy, title._ModifiedDateTime])
    os.replace(tmp, part_path(parts_dir, partition))


def process_partition(partition, args):
    """Scan one partition end to end on fresh connections; returns (totals, report_rows, updated, unexpected)."""
    digital = connect('DIGITAL', read_only=True)
    digital.timeout = 0
    title_conn = connect('TITLE', read_only=not args.apply)
    totals = Counter()
    report = []
    updated = unexpected = 0
    try:
        sql, params = source_query(partition, args.since, args.until, args.counties)
        cursor = digital.cursor()
        cursor.execute(sql, params)
        while True:
            rows = cursor.fetchmany(BATCH)
            if not rows:
                break
            titles = fetch_title(title_conn.cursor(), [str(r.recordID) for r in rows])
            classified = []
            for row in rows:
                title = titles.get(str(row.recordID).lower())
                classified.append((classify(row, title), row, title))
            totals.update(category for category, _, _ in classified)
            report.extend(item for item in classified if item[0] in ACTIONABLE)
            stale = [item for item in classified if item[0] == 'stale']
            if args.apply and stale:
                batch_updated, batch_unexpected = apply_updates(title_conn, stale, args.rollback)
                updated += batch_updated
                unexpected += batch_unexpected
        return totals, report, updated, unexpected
    finally:
        for conn in (digital, title_conn):
            try:
                conn.close()
            except pyodbc.Error:
                pass


def run_partition(partition, args, state, parts_dir):
    """Run a partition with reconnect-and-retry on transient errors; True once checkpointed, False if it failed."""
    started = time.time()
    for attempt in range(1, args.retries + 1):
        try:
            totals, report, updated, unexpected = process_partition(partition, args)
        except Exception as exc:
            if is_transient(exc) and attempt < args.retries:
                log(f'partition {partition}: transient {type(exc).__name__} (attempt {attempt}/{args.retries}), retrying')
                sleep(min(60, 5 * 2 ** (attempt - 1)))
                continue
            log(f'partition {partition}: FAILED {type(exc).__name__}: {exc}')
            return False
        write_part(parts_dir, partition, report)
        state.record(partition, {'totals': dict(totals), 'updated': updated, 'unexpected': unexpected,
                                 'report_rows': len(report), 'seconds': round(time.time() - started)})
        log(f'partition {partition}: source={sum(totals.values())} stale={totals["stale"]} '
            f's3path_differs={totals["s3path_differs"]} updated={updated}')
        return True
    return False


def fetch_source_by_ids(cursor, record_ids):
    """Current source rows keyed by lowercased recordID (unindexed table: one scan per ID_CHUNK ids)."""
    found = {}
    for i in range(0, len(record_ids), ID_CHUNK):
        chunk = record_ids[i:i + ID_CHUNK]
        marks = ','.join(['CAST(? AS varchar(36))'] * len(chunk))
        cursor.execute(SOURCE_BY_ID_SQL.format(marks=marks), chunk)
        for row in cursor.fetchall():
            found[str(row.recordID).lower()] = row
    return found


def recheck_and_apply(digital_cursor, title_conn, record_ids, apply, expected=None, rollback=None):
    """Re-read current source/title values for report rows, re-classify, and (with apply) update only those still stale.

    expected maps lowercased recordID to the (pageCount, fileSizeBytes) source values the report (and any S3 verification
    of it) was built from; a stale row whose current source values differ is reported as changed_since_report and skipped.
    """
    source = fetch_source_by_ids(digital_cursor, record_ids)
    titles = fetch_title(title_conn.cursor(), record_ids)
    totals = Counter()
    stale = []
    for record_id in record_ids:
        src, title = source.get(record_id.lower()), titles.get(record_id.lower())
        category = 'missing_in_source' if src is None else classify(src, title)
        if category == 'stale' and expected is not None:
            if (src.pageCount or 0, src.fileSizeBytes or 0) != expected.get(record_id.lower()):
                category = 'changed_since_report'
        totals[category] += 1
        if category == 'stale':
            stale.append((category, src, title))
    updated = unexpected = 0
    if apply and stale:
        updated, unexpected = apply_updates(title_conn, stale, rollback)
    return totals, updated, unexpected


def run_from_report(args):
    """Apply (or verify) only the stale rows listed in a previous dry-run report, without rescanning the table."""
    with open(args.from_report, newline='') as f:
        stale_rows = [row for row in csv.DictReader(f) if row['category'] == 'stale']
    record_ids = [row['recordID'] for row in stale_rows]
    expected = {row['recordID'].lower(): (int(row['src_pageCount'] or 0), int(row['src_fileSizeBytes'] or 0))
                for row in stale_rows}
    target = f"{os.environ['TITLE_SERVER']} / {os.environ['TITLE_DATABASE']}"
    log(f"{'APPLY to' if args.apply else 'Verify against'} {target}: {len(record_ids)} stale rows from {args.from_report}")
    if args.apply:
        log(f'Rollback CSV: {args.rollback.path}')
    digital = connect('DIGITAL', read_only=True)
    digital.timeout = 0
    title_conn = connect('TITLE', read_only=not args.apply)
    try:
        totals, updated, unexpected = recheck_and_apply(digital.cursor(), title_conn, record_ids, args.apply, expected,
                                                        args.rollback)
    finally:
        digital.close()
        title_conn.close()
    print('Current classification of report rows:', dict(totals))
    if args.apply:
        print(f'Applied to {target}: updated={updated}, rowcount != 1: {unexpected}. '
              f"{totals['match']} were already correct and {totals['s3path_differs']} now point at a different object (skipped).")
        if unexpected:
            sys.exit(1)
    else:
        print(f"Verify only: {totals['stale']} of {len(record_ids)} are still stale and would be updated.")


def county_lookup(record_ids):
    """Best-effort CS_Digital county names for report rows; blank on failure."""
    names = {}
    try:
        conn = connect('DIGITAL', read_only=True)
        try:
            cursor = conn.cursor()
            for i in range(0, len(record_ids), CHUNK):
                chunk = record_ids[i:i + CHUNK]
                marks = ','.join(['CAST(? AS varchar(36))'] * len(chunk))
                cursor.execute(COUNTY_SQL.format(marks=marks), chunk)
                for row in cursor.fetchall():
                    names[str(row.recordID).lower()] = row.CountyName
        finally:
            conn.close()
    except Exception as exc:
        log(f'county lookup failed ({type(exc).__name__}); county column left blank')
    return names


def merge_report(parts_dir, state):
    """Merge finished partition reports into diff_report.csv (actionable rows only) and return rows written."""
    rows = []
    for partition in PARTITIONS:
        path = part_path(parts_dir, partition)
        if state.is_done(partition) and path.exists():
            with open(path, newline='') as f:
                rows.extend(csv.DictReader(f))
    counties = county_lookup([row['recordID'] for row in rows]) if rows else {}
    with open(REPORT, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['category', 'county'] + REPORT_HEADER[1:])
        for row in rows:
            writer.writerow([row['category'], counties.get(row['recordID'].lower(), '')] +
                            [row[column] for column in REPORT_HEADER[1:]])
    return rows, counties


def main():
    parser = argparse.ArgumentParser(description='Refresh stale CSTitle tblS3Image pageCount/fileSizeBytes from CS_Digital '
                                                 'for ALL records (or a date range). Dry run unless --apply. Resumable, '
                                                 'idempotent and safe to re-run.')
    parser.add_argument('--since', help='YYYY-MM-DD; only source rows modified on/after this date (default: no lower bound)')
    parser.add_argument('--until', help='YYYY-MM-DD (exclusive); default: no upper bound. Later changes are handled by the ETL lookback.')
    parser.add_argument('--counties', nargs='*', help='Optional CS_Digital county names, e.g. BOWIE VICTORIA; default is every county')
    parser.add_argument('--workers', type=int, default=4, help='Partitions processed in parallel (each uses its own connections)')
    parser.add_argument('--retries', type=int, default=5, help='Attempts per partition on transient DB errors')
    parser.add_argument('--restart', action='store_true', help='Discard the checkpoint and start over')
    parser.add_argument('--from-report', help='Path to a diff_report.csv from an earlier dry run: re-verify and update only its '
                                              'stale rows, with no table rescan. Use with --apply to write.')
    parser.add_argument('--apply', action='store_true', help='Update CSTitle. Without it nothing is written.')
    parser.add_argument('--rollback-out', help=f'With --apply: CSV of before values for revert_backfill.py '
                                               f'(default: rollback_{STAMP}_<timestamp>.csv next to this script)')
    args = parser.parse_args()
    if args.workers < 1 or args.retries < 1:
        parser.error('--workers and --retries must be >= 1')
    args.rollback = None
    if args.apply:
        args.rollback = RollbackLog(args.rollback_out or HERE / f'rollback_{STAMP}_{datetime.now():%Y%m%d_%H%M%S}.csv')
    if args.from_report:
        run_from_report(args)
        return
    for name in ('since', 'until'):
        value = getattr(args, name)
        if value:
            datetime.strptime(value, '%Y-%m-%d')

    mode = 'apply' if args.apply else 'dryrun'
    parts_dir = HERE / f'backfill_parts_{mode}'
    signature = {'since': args.since, 'until': args.until, 'counties': sorted(args.counties or [])}
    state = State(HERE / f'backfill_state_{mode}.json', signature, args.restart)
    pending = [p for p in PARTITIONS if not state.is_done(p)]
    target = f"{os.environ['TITLE_SERVER']} / {os.environ['TITLE_DATABASE']}"
    log(f"{'APPLY to' if args.apply else 'Dry run against'} {target}; {len(PARTITIONS) - len(pending)} of {len(PARTITIONS)} "
        f'partitions already done, {len(pending)} to run with {args.workers} workers')
    if args.apply:
        log(f'Rollback CSV: {args.rollback.path}')

    failed = []
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(run_partition, p, args, state, parts_dir): p for p in pending}
        for future in as_completed(futures):
            if not future.result():
                failed.append(futures[future])

    totals = Counter()
    updated = unexpected = 0
    for entry in state.data['partitions'].values():
        totals.update(entry['totals'])
        updated += entry['updated']
        unexpected += entry['unexpected']
    rows, counties = merge_report(parts_dir, state)
    stale_by_county = Counter(counties.get(row['recordID'].lower(), '') for row in rows if row['category'] == 'stale')
    print('Totals:', dict(totals))
    print('Stale by county:', dict(stale_by_county.most_common()))
    print(f'Report (stale and s3path_differs rows only): {REPORT}')
    if failed:
        print(f'INCOMPLETE: {len(failed)} partitions failed: {sorted(failed)}. Re-run the same command to resume them.')
    if args.apply:
        print(f'Applied to {target}: updated={updated} (a lower bound if a partition was retried), rowcount != 1: {unexpected}. '
              f'Re-run as a dry run to confirm stale=0.')
    else:
        print(f"Dry run: {totals['stale']} stale rows would be updated. Re-run with --apply to write.")
    if failed or unexpected:
        sys.exit(1)


if __name__ == '__main__':
    main()
