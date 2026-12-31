# LND-7742: Hood- Records out of order preventing thru date from updating, not flagged by stored procedure

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-7742
**Status:** CANDIDATE FOR DEV
**Phase:** plan

Issue: Coverage Date in Hood was not updating after Alejandra had corrected and overridden records flagged by the stored procedure, and showing a thru date of 1/18, with no more gaps pending.

Action taken: Ellen noticed recordNumber 2026-0000011 (recordID 70ee6a24-0c51-41aa-af91-6a30603da5dc) was out of order and it has been corrected. A second record out of order was found by the stored procedure, after record 2026-0000011 was corrected. This record (2026-0000016, recordID 514396a8-4d7b-49ae-8778-b191d67153d5) has also been corrected.

Results: We expect that Coverage Date in 3.0 will be reflecting the correct thru date, 1/18/2026 by tomorrow (1/26/26).

Extra notes: Why do you think these out of order records were not flagged as gaps, like in other counties (ex. Tom Green, Lubbock send a lot of bad dates which do get flagged as gaps)? Another issue that we have encountered when Hood doesn't update the thru date has been "ghost gaps" from the past, which I also found and corrected one, last week (and the gap was from July), records 2025-000P1081 to 2025-000P1083, plats, recorded in different sequence; I originally thought that was the issue because it happened before.

Thank you!

## Approach

<!-- Populated during planning session -->

## Handoff

<!-- Written at the end of the planning session (step 10) -->

## Completed

<!-- Updated as work is finished -->
