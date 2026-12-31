# LND-7742: Hood- Records out of order preventing thru date from updating, not flagged by stored procedure

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-7742
**Status:** Cancelled
**Phase:** done

Issue: Coverage Date in Hood was not updating after Alejandra had corrected and overridden records flagged by the stored procedure, and showing a thru date of 1/18, with no more gaps pending.

Action taken: Ellen noticed recordNumber 2026-0000011 (recordID 70ee6a24-0c51-41aa-af91-6a30603da5dc) was out of order and it has been corrected. A second record out of order was found by the stored procedure, after record 2026-0000011 was corrected. This record (2026-0000016, recordID 514396a8-4d7b-49ae-8778-b191d67153d5) has also been corrected.

Results: We expect that Coverage Date in 3.0 will be reflecting the correct thru date, 1/18/2026 by tomorrow (1/26/26).

Extra notes: Why do you think these out of order records were not flagged as gaps, like in other counties (ex. Tom Green, Lubbock send a lot of bad dates which do get flagged as gaps)? Another issue that we have encountered when Hood doesn't update the thru date has been "ghost gaps" from the past, which I also found and corrected one, last week (and the gap was from July), records 2025-000P1081 to 2025-000P1083, plats, recorded in different sequence; I originally thought that was the issue because it happened before.

Thank you!

## Approach

<!-- Populated during planning session -->

### Findings (2026-12-31, from code only, not yet checked against data)

- Gap logic: `[courthouseDirectTitle].[dbo].[usp_GetCountyCoverageDates]` (git.drillinginfo.com `Land/land-team-databases`, snapshot from late 2024; prod copy not compared). Databricks port: `enverus-ea/land.coverage-dates`, `databricks/src/coverage_dates/pipeline.py`, preserves the same rules.
- Hood (countyID 111) and Taylor (221) have an exception: a break in `(fileDate, recordNumber)` order is not a gap if the preceding number exists anywhere in the run window. Backward steps (difference <= 1, including negative) never count as gaps in any county. So out-of-order records in Hood are not flagged by design.
- The proc casts `fileDate` to `date` before ordering, so the time-of-day explanation in Daniel Garza's 2026-01-29 comment is not supported by this code.
- Not explained yet: why the thru date stayed stuck with no gaps pending.
- Untested lead: Hood plat numbers like `2025-000P1081` appear to cast to NULL `recordNumber_bigint` (the `P-` replace does not match), which could produce the "ghost gaps".
- Coverage end date written to 3.0 was published by Airflow `chdtitle_coverage_dates`; `land.coverage-dates` has a replacement job whose README says the ES alias swap is disabled. Not verified.

### Verification against prod data (2026-12-31, `ea_land_prod`)

- Records `70ee6a24...` (2026-0000011) and `514396a8...` (2026-0000016) both have FileDate 2026-01-02, updated 2026-01-26, in line with neighbours.
- Plats 2025-000P1081..1083 are dated 07/29, 07/29, 07/30: in sequence.
- Hood (countyID 111 confirmed) EndDate = 2026-12-07, well past 1/18.
- Current hold at 12/07 is ordinary missing numbers (2026-0016849, 0016867-0016869), not this issue. Latest Hood override is fileDate 2026-12-01. Records are loaded through 12/23.
- The NULL-bigint plat lead was not pursued.

### Decision

- Investigate and close as Cancelled, not Done, since no code work was done (user, 2026-12-31). Further work: pull the card back or create a new one.

## Handoff

<!-- Written at the end of the planning session (step 10) -->

## Completed

- 2026-12-31: verified ticket items against prod data, posted the explanation (comment 6110288), moved to Cancelled. No PR.
