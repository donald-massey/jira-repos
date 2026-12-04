-- LND-9408 Dev E2E, step 4 (READ-ONLY). Run after the Dev Airflow run of csdigital-to-cstitle finishes.
-- Fill the same recordIDs and true values as 03_setup_scenarios.sql.
--
-- Expected:
--   A: title pageCount/fileSizeBytes == true values, _ModifiedBy = the ETL's Dev DB login (NOT 'LND-9408-E2E'), _ModifiedDateTime after the run start.
--   B: title unchanged (true values), _ModifiedBy unchanged from the before-image, result = PASS.
-- Grafana (datasource grafanacloud-logs): {environment="dev", service="csdigital-to-cstitle"} | json | level=~"INFO|WARNING|ERROR"
--   "tblS3Image metadata refresh complete" should show refreshed >= 1 and skipped_s3_unverified >= 1.

DECLARE @RecordA   varchar(36) = 'e947cddb-a98e-44ec-945d-dffbd58a189b';
DECLARE @TrueSizeA bigint      = 274248;
DECLARE @TruePagesA int        = 7;
DECLARE @RecordB   varchar(36) = '664f5e9c-1c1f-4003-a58b-4abddff417ec';
DECLARE @TrueSizeB bigint      = 432593;
DECLARE @TruePagesB int        = 2;

SELECT
    CASE t.[recordID] WHEN @RecordA THEN 'A_refresh' ELSE 'B_s3_guard' END AS scenario,
    t.[recordID],
    t.[pageCount],
    t.[fileSizeBytes],
    t.[_ModifiedBy],
    t.[_ModifiedDateTime],
    s.[pageCount]     AS src_pageCount,
    s.[fileSizeBytes] AS src_fileSizeBytes,
    CASE
        WHEN t.[recordID] = @RecordA AND t.[pageCount] = @TruePagesA AND t.[fileSizeBytes] = @TrueSizeA
             AND t.[_ModifiedBy] <> 'LND-9408-E2E' THEN 'PASS'
        WHEN t.[recordID] = @RecordB AND t.[pageCount] = @TruePagesB AND t.[fileSizeBytes] = @TrueSizeB THEN 'PASS'
        ELSE 'FAIL'
    END AS result
FROM [countyScansTitle].[dbo].[tblS3Image] AS t
INNER JOIN [cs_digital].[dbo].[tblS3Image] AS s ON s.[recordID] = t.[recordID] COLLATE DATABASE_DEFAULT
WHERE t.[recordID] IN (@RecordA, @RecordB)
ORDER BY scenario;
