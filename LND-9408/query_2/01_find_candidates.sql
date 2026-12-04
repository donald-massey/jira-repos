-- LND-9408 Dev E2E, step 1 (READ-ONLY). Run against the Dev server aus2-phx-dsql01.
-- Finds countyScansTitle.tblS3Image rows whose object lives in the Dev bucket (the only bucket Dev can read),
-- joined to the cs_digital source row. Pick TWO recordIDs: one for scenario A (refresh), one for scenario B (S3 guard).
-- Then run 02_probe_s3.py on each title_s3FilePath to get the true object size and page count.

SELECT TOP (25)
    t.[recordID],
    t.[s3FilePath]       AS title_s3FilePath,
    t.[pageCount]        AS title_pageCount,
    t.[fileSizeBytes]    AS title_fileSizeBytes,
    t.[_ModifiedBy]      AS title_modifiedBy,
    t.[_ModifiedDateTime] AS title_modifiedDateTime,
    s.[s3FilePath]       AS src_s3FilePath,
    s.[pageCount]        AS src_pageCount,
    s.[fileSizeBytes]    AS src_fileSizeBytes,
    s.[_ModifiedDateTime] AS src_modifiedDateTime,
    CASE WHEN s.[s3FilePath] = t.[s3FilePath] THEN 'same_path' ELSE 'different_path' END AS path_state
FROM [countyScansTitle].[dbo].[tblS3Image] AS t
INNER JOIN [cs_digital].[dbo].[tblS3Image] AS s
    ON s.[recordID] = t.[recordID] COLLATE DATABASE_DEFAULT
WHERE t.[s3FilePath] LIKE 's3://enverus-courthouse-dev-chd-plants/%'
  AND t.[s3FilePath] NOT LIKE '%/eog[_]%'
  AND t.[pageCount] > 0
  AND t.[fileSizeBytes] > 0
ORDER BY t.[_ModifiedDateTime] DESC;
