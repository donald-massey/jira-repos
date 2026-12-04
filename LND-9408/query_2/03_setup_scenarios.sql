-- LND-9408 Dev E2E, step 3. DEV ONLY (aus2-phx-dsql01). Fill the six variables, then run block 3a (read), save its output,
-- then run 3b and 3c. This file modifies Dev rows on request; each block is one transaction scoped to a single recordID.
--
-- Scenario A (refresh): title row made STALE, source row = same s3FilePath + TRUE values + fresh _ModifiedDateTime.
--   Expect the ETL to overwrite the title row with the true values.
-- Scenario B (S3 guard): title row left correct, source row = same path + a WRONG size + fresh _ModifiedDateTime.
--   Expect the ETL to skip it (skipped_s3_unverified) and leave the title row untouched.

DECLARE @RecordA   varchar(36) = 'e947cddb-a98e-44ec-945d-dffbd58a189b';
DECLARE @TrueSizeA bigint      = 274248;  -- DB value; CONFIRM with 02_probe_s3.py before running 3b
DECLARE @TruePagesA int        = 7;
DECLARE @RecordB   varchar(36) = '664f5e9c-1c1f-4003-a58b-4abddff417ec';
DECLARE @TrueSizeB bigint      = 432593;  -- DB value; CONFIRM with 02_probe_s3.py before running 3c
DECLARE @TruePagesB int        = 2;

-- 3a. BEFORE-IMAGE (read-only). Save this output; 05_restore.sql needs it.
SELECT 'title' AS side, [recordID], [s3FilePath], [pageCount], [fileSizeBytes], [_ModifiedBy], [_ModifiedDateTime]
FROM [countyScansTitle].[dbo].[tblS3Image] WHERE [recordID] IN (@RecordA, @RecordB)
UNION ALL
SELECT 'source', [recordID], [s3FilePath], [pageCount], [fileSizeBytes], [_ModifiedBy], [_ModifiedDateTime]
FROM [cs_digital].[dbo].[tblS3Image] WHERE [recordID] IN (@RecordA, @RecordB)
ORDER BY [recordID], 1;

-- 3b. Scenario A
BEGIN TRAN;
DECLARE @nTitleA int, @nSrcA int;

UPDATE [countyScansTitle].[dbo].[tblS3Image]
SET [pageCount] = @TruePagesA + 5,
    [fileSizeBytes] = @TrueSizeA + 1000,
    [_ModifiedBy] = 'LND-9408-E2E',
    [_ModifiedDateTime] = GETDATE()
WHERE [recordID] = @RecordA;
SET @nTitleA = @@ROWCOUNT;

UPDATE s
SET s.[s3FilePath] = t.[s3FilePath],
    s.[pageCount] = @TruePagesA,
    s.[fileSizeBytes] = @TrueSizeA,
    s.[_ModifiedDateTime] = GETDATE()
FROM [cs_digital].[dbo].[tblS3Image] AS s
INNER JOIN [countyScansTitle].[dbo].[tblS3Image] AS t ON t.[recordID] = s.[recordID] COLLATE DATABASE_DEFAULT
WHERE s.[recordID] = @RecordA;
SET @nSrcA = @@ROWCOUNT;

IF @nTitleA = 1 AND @nSrcA = 1 BEGIN COMMIT; PRINT 'Scenario A committed'; END
ELSE BEGIN ROLLBACK; PRINT 'Scenario A ROLLED BACK (expected 1 row per side)'; END;

-- 3c. Scenario B
BEGIN TRAN;
DECLARE @nSrcB int;

UPDATE s
SET s.[s3FilePath] = t.[s3FilePath],
    s.[pageCount] = @TruePagesB,
    s.[fileSizeBytes] = @TrueSizeB + 12345,
    s.[_ModifiedDateTime] = GETDATE()
FROM [cs_digital].[dbo].[tblS3Image] AS s
INNER JOIN [countyScansTitle].[dbo].[tblS3Image] AS t ON t.[recordID] = s.[recordID] COLLATE DATABASE_DEFAULT
WHERE s.[recordID] = @RecordB
  AND t.[fileSizeBytes] = @TrueSizeB;
SET @nSrcB = @@ROWCOUNT;

IF @nSrcB = 1 BEGIN COMMIT; PRINT 'Scenario B committed'; END
ELSE BEGIN ROLLBACK; PRINT 'Scenario B ROLLED BACK (title size must equal @TrueSizeB)'; END;
