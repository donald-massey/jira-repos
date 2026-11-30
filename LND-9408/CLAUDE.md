# LND-9408: Fix tblS3Image Metadata Refresh for Existing Records

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-9408
**Status:** Ready for Dev

Summary

When CS_Digital tblS3Image pageCount or fileSizeBytes change after a record was first loaded, the ETL does not copy the new values into countyScansTitle tblS3Image. This was found in Fannin County, where PDFs originally contained only page 1 and were rebuilt with all pages. The Fannin data was corrected manually. This card is the pipeline fix for standard counties: update pageCount and fileSizeBytes for already-loaded records. No image re-upload is needed, because the image was stored when the CS_Digital tblS3Image row was created. EOG hosted counties are handled in a separate card.

Steps to Reproduce

1. Load a record from CS_Digital. A tblS3Image row is created in countyScansTitle.
2. Update pageCount and fileSizeBytes in CS_Digital tblS3Image for that record.
3. Re-run the ETL.
4. Compare the two tblS3Image rows for that recordID.

Expected Behavior

The countyScansTitle row picks up the new pageCount and fileSizeBytes, and _ModifiedDateTime is updated.

Actual Behavior

The countyScansTitle row keeps the old values, and _ModifiedDateTime does not change.

Impact / Severity

Any record whose source image metadata changes after its first load stays stale in countyScansTitle, with no error. Fannin County was the known case and is already corrected. Other counties may have the same problem.

Environment

Found in Fannin County. The behavior is in the shared ETL code, so it applies to every county the job loads.

Reference / Evidence (from code review, not reproduced by running the job)

- tblRecord loading is insert-only on purpose so operator edits are not overwritten (INSERT ... EXCEPT, etl/sql.py near line 1033).
- Commit a5994ff (2026-06-25) limited the image sync to records inserted in the current run (loaded_recordids, etl/sql.py:595) to stop re-copying S3 objects. Side effect: tblS3Image is never refreshed for existing records.
- write_s3images_row (etl/helpers.py:171) would update an existing row through its MERGE, but it is never called for existing records.
- Nothing edits tblS3Image by hand, so the insert-only rule protects nothing there.

Remediation

- [ ] For already-loaded records, update only pageCount and fileSizeBytes (plus _ModifiedBy and _ModifiedDateTime) from CS_Digital tblS3Image when they differ
- [ ] Leave s3FilePath unchanged: no S3 copy and no new keys
- [ ] Decide the change rule: compare values, or compare _ModifiedDateTime
- [ ] Add a test for the existing-record refresh

## Approach

<!-- Populated during planning session -->

## Completed

<!-- Updated as work is finished -->
