# LND-9482: Backfill ch-database-exports Monthly Exports April–November 2026

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-9482
**Status:** In Progress

**Summary**
ch-lease-exporter hasn't run for several months. Backfill one export per month for April through November 2026 (8 runs), using the legacy Airflow DAG if feasible. Riverbend reached out about the data not being available, which is why this is expedited.

**REQUIRED BEFORE RUNNING ANY EXPORT**

1. LND-8378 must be done and deployed. Without it, Runtitle and BPX (former customers) would receive the backfilled exports.
2. The code that deletes exports older than 3 months must be disabled. If it is active, the backfill will delete the older months as it loads. Check whether this code is in place, and disable it if so.

**Do not run any export until both are done.**

**Given**
The planned alternative delivery method isn't finished, so we're re-enabling the old method.

**Expect**
One completed export per month, April through November 2026.

**Definition of Done**

- [ ] LND-8378 is done and deployed (before any export)
- [ ] The 3-month deletion is disabled, or confirmed not in place (before any export)
- [ ] Confirm the legacy Airflow DAG can be used for the backfill [TBD]
- [ ] Run exports for April, May, June, July, August, September, October and November 2026
- [ ] Check each month's output (record counts, no gaps, Runtitle and BPX absent)
- [ ] Put the 3-month deletion back as it was, unless told otherwise
- [ ] Confirm the regular scheduled run works again

## Approach

<!-- Populated during planning session -->

## Completed

<!-- Updated as work is finished -->
