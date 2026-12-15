# LND-9567: Investigate 321 Reagan and Upton Records Missing Images

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-9567
**Status:** In Progress

**Summary**
Lindsey Chambers reported, on behalf of a customer, 321 Enverus records (319 Reagan, 2 Upton) that have no image. For each record, determine its status and why the image doesn't exist, and recover the image where it can be found. Done means every record has a documented status and cause, and recoverable images are restored.

**Given**
The attached file 2026-12-11-enverus-records-without-images.csv lists the records with no image. Columns are county, recordID, fileDate, instrumentType, DRVolumePage and DRRecordNumber. DRVolumePage and DRRecordNumber are empty on every row, so recordID is the only lookup key. File dates run from 1944-02-23 to 2024-05-24.

**Expect**
A per-record findings sheet with recordID, tblRecord status, image path and S3 key, whether the file exists in storage, and a root cause category. Likely causes: never scanned, file missing from the image store, wrong path or S3 key, record in a bad status, or a loader failure.

**Definition of Done**

- [ ] Resolve all 321 recordIDs against tblRecord and capture StatusID and image path
- [ ] Check each image path and S3 key to see whether the file exists
- [ ] Categorize the root cause per record and summarize counts by cause
- [ ] Restore or re-source recoverable images and re-verify them
- [ ] Send the findings sheet back to Lindsey Chambers

## Approach

**Scope:** Investigate only. No writes to tblRecord, tblS3Image, S3, or status. Any fix (status change, S3 upload, tblS3Image insert/correction) gets its own follow-up card. DoD item 4 ("Restore or re-source") is satisfied by recommending a fix per category in the findings sheet, not by performing it.

**Delivery:** Riverbend (ch-database-exports, `python_modules/deliveries.json`). Reagan (192) and Upton (263) are both in Riverbend's countyIDs.

**Why a record can be excluded from the Riverbend delivery** (ch-database-exports `deliver.py`, `ch_database_exports.py`):
1. Status not in (4, 10, 16): image query filters `r.statusID in (4, 10, 16)`.
2. No `tblS3Image` row: LEFT JOIN yields null `s3Path`, silently skipped (`if row[0]`), not logged.
3. S3 object missing or key wrong: download fails, logged to `Lost_Images.json` (no recordID, overwritten each run, not delivered for Riverbend since `copy_lost_images` is false).
4. Window miss: exporter only ships records whose `_ModifiedDateTime` falls in the previous calendar month; an eligible record never modified in a window never ships.

**Method:** Lookup key is recordID. Load the 321 recordIDs into a `#temp` table; join `[countyScansTitle].[dbo].[tblrecord]` and `[countyScansTitle].[dbo].[tblS3Image]` (read-only) for StatusID, `_ModifiedDateTime`, `s3FilePath`. Then `head_object` each parsed bucket/key via boto3 (reuse `_parse_s3_path` / `_get_s3_client` pattern from `deliver.py:30-56`). Refresh `AWS_*` env vars first. `Lost_Images.json` is not used as evidence.

**Output:** Per-record findings sheet (recordID, StatusID, `_ModifiedDateTime`, s3FilePath, bucket/key, S3 exists, root cause category, verdict) plus counts by category.

**Verdict (the core question per record):** did it fail to ship, or is the image supposed to be missing?
- Supposed to be missing: StatusID not in (4, 10, 16) and no S3 object. Delivery filter worked as designed.
- Failed to ship: an image exists or should exist but did not reach the customer. Covers status in (4, 10, 16) with no `tblS3Image` row, S3 object missing or wrong key, or eligible but never in a window; also StatusID not in (4, 10, 16) with an S3 object present (stale status). Each gets a recommended fix for a follow-up card.

## Completed

<!-- Updated as work is finished -->
