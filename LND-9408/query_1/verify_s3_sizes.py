"""LND-9408 read-only: compare the real S3 object size with cs_digital and CSTitle fileSizeBytes for sampled stale rows.

Reads diff_report.csv, samples N stale rows per group, issues one head_object per row (no DB connections, no writes).
Needs fresh AWS_* env vars with read access to the prod bucket.
"""
import argparse
import csv
import io
import os
import random
from collections import Counter, defaultdict
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from PyPDF2 import PdfReader

HERE = Path(__file__).parent
OUT_HEADER = ['group', 'verdict', 'county', 'recordID', 's3_size', 'src_fileSizeBytes', 'title_fileSizeBytes',
              'src_pageCount', 'title_pageCount', 's3_pages', 'page_verdict', 'title_modifiedBy', 'path']


def load_env_file(path):
    """Export KEY=VALUE lines from a local, gitignored .env into os.environ without overriding existing variables."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, _, value = line.partition('=')
            os.environ.setdefault(key.strip(), value.strip().strip('"\''))


def group_of(row):
    """Bucket a stale report row into the review groups from the dry-run results."""
    modified_by = row['title_modifiedBy']
    county = row['county'].upper()
    if modified_by == 'LND-8093':
        return 'lnd8093'
    if county == 'SANAUGUSTINE':
        return 'san_augustine'
    if modified_by == 'cs_updates':
        return 'cs_updates_other'
    return 'other'


def verdict_for(s3_size, src_size, title_size):
    """Which side the S3 object agrees with."""
    matches_src = s3_size == src_size
    matches_title = s3_size == title_size
    if matches_src and matches_title:
        return 'matches_both'
    if matches_src:
        return 'matches_source'
    if matches_title:
        return 'matches_title'
    return 'matches_neither'


def parse_s3_path(path):
    bucket, _, key = path.replace('s3://', '', 1).partition('/')
    if not bucket or not key:
        raise ValueError(f'Malformed S3 path: {path!r}')
    return bucket, key


def head_size(client, path):
    """Object size in bytes, or None if the object does not exist."""
    bucket, key = parse_s3_path(path)
    try:
        return client.head_object(Bucket=bucket, Key=key)['ContentLength']
    except ClientError as exc:
        if exc.response['Error']['Code'] in ('404', 'NoSuchKey', 'NotFound'):
            return None
        raise


def page_count(client, path):
    """Page count of the S3 PDF (same PyPDF2 call the ETL uses); None only if the PDF cannot be parsed, download errors propagate."""
    bucket, key = parse_s3_path(path)
    body = client.get_object(Bucket=bucket, Key=key)['Body'].read()
    try:
        return len(PdfReader(io.BytesIO(body)).pages)
    except Exception:
        return None


def sample_rows(report_path, per_group, seed, page_diff_only=False):
    """Deterministic sample of stale rows per group, optionally only rows whose page counts differ."""
    by_group = defaultdict(list)
    with open(report_path, newline='') as f:
        for row in csv.DictReader(f):
            if row['category'] == 'stale' and (not page_diff_only or row['src_pageCount'] != row['title_pageCount']):
                by_group[group_of(row)].append(row)
    rng = random.Random(seed)
    return {g: rng.sample(rows, min(per_group, len(rows))) for g, rows in sorted(by_group.items())}, \
        {g: len(rows) for g, rows in by_group.items()}


def main():
    parser = argparse.ArgumentParser(description='Read-only: compare S3 object size with cs_digital/CSTitle sizes for sampled '
                                                 'stale rows in diff_report.csv.')
    parser.add_argument('--report', default=str(HERE / 'diff_report.csv'))
    parser.add_argument('--per-group', type=int, default=20)
    parser.add_argument('--seed', type=int, default=9408)
    parser.add_argument('--out', default=str(HERE / 's3_verify_report.csv'))
    parser.add_argument('--pages', action='store_true', help='Also download each object whose cs_digital and CSTitle page '
                                                              'counts differ and compare its real page count')
    args = parser.parse_args()
    if args.per_group < 1:
        parser.error('--per-group must be >= 1')

    load_env_file(HERE / '.env')
    client = boto3.client('s3')
    samples, population = sample_rows(args.report, args.per_group, args.seed, page_diff_only=args.pages)
    results = Counter()
    with open(args.out, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(OUT_HEADER)
        for group, rows in samples.items():
            for row in rows:
                path = row['title_s3FilePath']
                s3_size = head_size(client, path)
                if s3_size is None:
                    verdict = 'missing_in_s3'
                else:
                    verdict = verdict_for(s3_size, int(row['src_fileSizeBytes']), int(row['title_fileSizeBytes']))
                s3_pages, page_verdict = '', 'not_checked'
                if args.pages and s3_size is not None and row['src_pageCount'] != row['title_pageCount']:
                    s3_pages = page_count(client, path)
                    page_verdict = 'unreadable_pdf' if s3_pages is None else verdict_for(
                        s3_pages, int(row['src_pageCount']), int(row['title_pageCount']))
                results[(group, verdict)] += 1
                if page_verdict != 'not_checked':
                    results[(group, 'pages_' + page_verdict)] += 1
                writer.writerow([group, verdict, row['county'], row['recordID'], s3_size, row['src_fileSizeBytes'],
                                 row['title_fileSizeBytes'], row['src_pageCount'], row['title_pageCount'], s3_pages,
                                 page_verdict, row['title_modifiedBy'], path])
    for group, rows in samples.items():
        counts = {v: n for (g, v), n in results.items() if g == group}
        print(f'{group} (sampled {len(rows)} of {population[group]}): {counts}')
    print(f'Report: {args.out}')


if __name__ == '__main__':
    main()