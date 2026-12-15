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

<!-- Populated during planning session -->

## Completed

<!-- Updated as work is finished -->
