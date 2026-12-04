-- LND-9408 Dev E2E, step 5. DEV ONLY. Puts both scenario records back to the before-image saved from 03_setup_scenarios.sql block 3a.
-- Fill the values from that saved output. Each block is scoped to one recordID and rolls back unless exactly 1 row changes.
-- Use '<NULL>'-style handling manually: if an original value was NULL, replace the variable with NULL.

DECLARE @RecordA varchar(36) = 'e947cddb-a98e-44ec-945d-dffbd58a189b';
DECLARE @RecordB varchar(36) = '664f5e9c-1c1f-4003-a58b-4abddff417ec';

-- Original TITLE values, scenario A (B's title row is never modified)
DECLARE @A_title_pages int = 7;
DECLARE @A_title_size bigint = 274248;
DECLARE @A_title_modBy varchar(100) = 'cs_updates';
DECLARE @A_title_modDt datetime = '2026-12-02 09:49:45.727';

-- Original SOURCE values, A and B
DECLARE @A_src_path varchar(1000) = 's3://enverus-courthouse-dev-chd-plants/ok/roger mills/e947/e947cddb-a98e-44ec-945d-dffbd58a189b.pdf';
DECLARE @A_src_pages int = 7;
DECLARE @A_src_size bigint = 274248;
DECLARE @A_src_modDt datetime = '2026-12-02 09:34:01.967';
DECLARE @B_src_path varchar(1000) = 's3://enverus-courthouse-dev-chd-plants/tx/wichita/664f/664f5e9c-1c1f-4003-a58b-4abddff417ec.pdf';
DECLARE @B_src_pages int = 2;
DECLARE @B_src_size bigint = 432593;
DECLARE @B_src_modDt datetime = '2026-12-04 06:02:11.113';

BEGIN TRAN;
DECLARE @n1 int, @n2 int, @n3 int;

UPDATE [countyScansTitle].[dbo].[tblS3Image]
SET [pageCount] = @A_title_pages, [fileSizeBytes] = @A_title_size,
    [_ModifiedBy] = @A_title_modBy, [_ModifiedDateTime] = @A_title_modDt
WHERE [recordID] = @RecordA;
SET @n1 = @@ROWCOUNT;

UPDATE [cs_digital].[dbo].[tblS3Image]
SET [s3FilePath] = @A_src_path, [pageCount] = @A_src_pages, [fileSizeBytes] = @A_src_size, [_ModifiedDateTime] = @A_src_modDt
WHERE [recordID] = @RecordA;
SET @n2 = @@ROWCOUNT;

UPDATE [cs_digital].[dbo].[tblS3Image]
SET [s3FilePath] = @B_src_path, [pageCount] = @B_src_pages, [fileSizeBytes] = @B_src_size, [_ModifiedDateTime] = @B_src_modDt
WHERE [recordID] = @RecordB;
SET @n3 = @@ROWCOUNT;

IF @n1 = 1 AND @n2 = 1 AND @n3 = 1 BEGIN COMMIT; PRINT 'Restored'; END
ELSE BEGIN ROLLBACK; PRINT 'ROLLED BACK (expected exactly 1 row per statement)'; END;