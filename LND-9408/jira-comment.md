---
ticket: LND-9408
central_comment_id: 6083686
---

# LND-9408 status comment

## Central comment

**Summary**
When a record's page count or file size changed in CS_Digital after it was first loaded, the pipeline did not copy the new values into countyScansTitle. This was first found in Fannin County and fixed there by hand. The fix makes the pipeline update just those two values for already-loaded records, and only when the file in S3 confirms the new numbers. It never changes the file location and never copies files. A one-time cleanup handled the records that went outdated before the fix.

**In-Progress**

:info: Promoting the pipeline fix to Prod once the config and secret-storage entries are confirmed, then checking the first Prod runs.

:question: 182 San Augustine records have a different document in each database under the same ID. These are left out of the cleanup until a data owner says which document is correct.

:question: About 91% of CS_Digital records have no matching countyScansTitle row. They are not touched and this card does not add them, but the rate is high, so a county breakdown is still to do.

**Complete**

:check_mark: Built and reviewed the pipeline fix, now on branch LND-9408.

:check_mark: Built the one-time cleanup, including a saved record of the old values so any change can be reversed.

:check_mark: Checked every outdated record against the actual file in S3 to decide which ones are safe to update.

:check_mark: Ran the one-time cleanup on Prod after a 5-record trial that was reversed successfully: 4,068 records updated and all confirmed correct afterward.

:check_mark: Tested the pipeline fix end to end in Dev: a record with wrong values was corrected from the file in S3, and a record with a wrong source value was correctly left alone.

## Side comments (pending)

(none)

## Side comments (posted)

(none)