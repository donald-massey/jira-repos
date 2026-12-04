"""Print the true S3 size and PDF page count for each s3:// path given (read-only; needs Dev AWS keys in query_1/.env or the shell)."""
import sys
from pathlib import Path

import boto3
from botocore.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'query_1'))
from verify_s3_sizes import head_size, load_env_file, page_count

load_env_file(Path(__file__).resolve().parent.parent / 'query_1' / '.env')
client = boto3.client('s3', config=Config(retries={'max_attempts': 5, 'mode': 'standard'}))

for path in sys.argv[1:]:
    size = head_size(client, path)
    if size is None:
        print(f'{path}\n  MISSING in S3')
        continue
    print(f'{path}\n  fileSizeBytes={size}  pageCount={page_count(client, path)}')
