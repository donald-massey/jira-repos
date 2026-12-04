"""LND-9408: restore countyScansTitle tblS3Image rows from the rollback CSV(s) written by backfill_tbls3image.py --apply.

Dry run unless --apply. A row is restored only if it is still exactly as the backfill left it (_ModifiedBy = 'LND-9408' and
pageCount/fileSizeBytes equal to the values the backfill wrote), so later ETL or operator edits are never overwritten.
Restores pageCount, fileSizeBytes, _ModifiedBy and _ModifiedDateTime to their before values. Idempotent.
"""
import argparse
import csv
import os
from datetime import datetime

from backfill_tbls3image import COMMIT_EVERY, NULL_TOKEN, ROLLBACK_HEADER, STAMP, connect, log

GUARD = f"""WHERE recordID = CAST(? AS varchar(36))
  AND s3FilePath = CAST(? AS varchar(1000))
  AND _ModifiedBy = '{STAMP}'
  AND ISNULL(pageCount, -1) = ?
  AND ISNULL(fileSizeBytes, -1) = ?
"""

REVERT_SQL = ("UPDATE [countyscanstitle].[dbo].[tblS3Image]\n"
              "SET pageCount = ?, fileSizeBytes = ?, _ModifiedBy = ?, _ModifiedDateTime = ?\n" + GUARD)

CHECK_SQL = "SELECT COUNT(*) FROM [countyscanstitle].[dbo].[tblS3Image]\n" + GUARD


def parse(value, kind):
    """Inverse of backfill_tbls3image.rollback_value."""
    if value == NULL_TOKEN:
        return None
    if kind == 'int':
        return int(value)
    if kind == 'datetime':
        return datetime.strptime(value, '%Y-%m-%d %H:%M:%S.%f')
    return value


def load_rows(paths):
    """Rollback rows from all files, in write order."""
    rows = []
    for path in paths:
        with open(path, newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ROLLBACK_HEADER:
                raise SystemExit(f'{path}: unexpected header {reader.fieldnames}')
            for row in reader:
                rows.append({
                    'recordID': row['recordID'], 's3FilePath': row['s3FilePath'],
                    'old_pageCount': parse(row['old_pageCount'], 'int'),
                    'old_fileSizeBytes': parse(row['old_fileSizeBytes'], 'int'),
                    'old_ModifiedBy': parse(row['old_ModifiedBy'], 'str'),
                    'old_ModifiedDateTime': parse(row['old_ModifiedDateTime'], 'datetime'),
                    'new_pageCount': parse(row['new_pageCount'], 'int'),
                    'new_fileSizeBytes': parse(row['new_fileSizeBytes'], 'int'),
                    'new_ModifiedBy': row['new_ModifiedBy']})
    return rows


def guard_params(row):
    nulls = lambda v: -1 if v is None else v
    return row['recordID'], row['s3FilePath'], nulls(row['new_pageCount']), nulls(row['new_fileSizeBytes'])


def revert(conn, rows, apply):
    """Returns (restored, skipped). Newest rows are processed first so a row updated twice unwinds to its original values."""
    cursor = conn.cursor()
    restored = skipped = 0
    try:
        for n, row in enumerate(reversed(rows), 1):
            if row['new_ModifiedBy'] != STAMP:
                skipped += 1
                continue
            if apply:
                cursor.execute(REVERT_SQL, row['old_pageCount'], row['old_fileSizeBytes'], row['old_ModifiedBy'],
                               row['old_ModifiedDateTime'], *guard_params(row))
                matched = cursor.rowcount
                if n % COMMIT_EVERY == 0:
                    conn.commit()
            else:
                cursor.execute(CHECK_SQL, *guard_params(row))
                matched = cursor.fetchone()[0]
            if matched == 1:
                restored += 1
            else:
                skipped += 1
        if apply:
            conn.commit()
    except Exception:
        if apply:
            conn.rollback()
        raise
    finally:
        cursor.close()
    return restored, skipped


def main():
    parser = argparse.ArgumentParser(description='Restore tblS3Image rows changed by backfill_tbls3image.py from its rollback CSV(s). '
                                                 'Dry run unless --apply.')
    parser.add_argument('rollback_csv', nargs='+', help='rollback_LND-9408_*.csv file(s) written by the backfill')
    parser.add_argument('--apply', action='store_true', help='Write the restore. Without it nothing is written.')
    args = parser.parse_args()
    rows = load_rows(args.rollback_csv)
    conn = connect('TITLE', read_only=not args.apply)
    target = f"{os.environ['TITLE_SERVER']} / {os.environ['TITLE_DATABASE']}"
    log(f"{'REVERT on' if args.apply else 'Revert dry run against'} {target}: {len(rows)} rows from {len(args.rollback_csv)} file(s)")
    try:
        restored, skipped = revert(conn, rows, args.apply)
    finally:
        conn.close()
    verb = 'Restored' if args.apply else 'Would restore'
    print(f'{verb} {restored}; skipped {skipped} (no longer stamped {STAMP}, already restored, or values changed since the backfill).')


if __name__ == '__main__':
    main()
