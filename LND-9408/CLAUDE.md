# LND-9408: Fix tblS3Image Metadata Refresh for Existing Records

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-9408
**Status:** Dev E2E test passed; backfill applied on PROD; ETL PROD promotion pending

### Current status (2026-12-04)

- ETL change (refresh with 14-day `S3IMAGE_LOOKBACK_WINDOW` plus S3 verification guard) is committed and pushed on branch `LND-9408` of `csdigital-to-cstitle` (commit `3597652`, 32 offline tests pass). Dev tested via the Airflow-triggered Dev run and a controlled end-to-end test (see Completed): clean, 0 errors; the UPDATE branch and the S3 guard were both exercised in Dev on 2026-12-04 (`query_2/`).
- Backfill DONE on PROD (2026-12-02): 18,031 stale rows found (all-records scan); S3 verification approved 4,068 and rejected 13,963 (S3 already equals the title value). The 4,068 were applied: `updated=4068`, 0 skipped, 0 rowcount != 1; read-only verify afterwards: 4,068 of 4,068 `match`. `s3path_differs` rows (83,782) are explained and none are in the approved set.
- Updated rows are stamped `_ModifiedBy = 'LND-9408'`. Rollback CSV: `query_1/rollback_LND-9408_full.csv` (4,068 rows, backup in `query_1/backup_full_apply_2026-12-02/`); `revert_backfill.py` restores from it. The 5 pilot rows were reverted and re-applied inside the full apply, so they are also in the full CSV; keep `rollback_LND-9408_pilot.csv` as well.
- NEXT: promote the ETL to PROD with the default 14-day window (verify Consul KV and the MyGlue entry first). Open questions remain: 91% `missing_in_title` per-county breakdown, and the 182 San Augustine different-document rows (data owner).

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

- [x] For already-loaded records, update only pageCount and fileSizeBytes (plus _ModifiedBy and _ModifiedDateTime) from CS_Digital tblS3Image when they differ
- [x] Leave s3FilePath unchanged: no S3 copy and no new keys
- [x] Decide the change rule: select by CS_Digital tblS3Image `_ModifiedDateTime` in a lookback window, then compare values (see Approach)
- [x] Add tests for the refresh
- [x] One-time backfill script for existing stale rows (`query_1/backfill_tbls3image.py`)
- [x] One-time backfill applied on PROD (4,068 rows, 2026-12-02)
- [x] Dev verification (Airflow-triggered Dev run, 23 runs, 0 errors; update path not exercised in Dev, see Completed)
- [ ] PROMOTE the ETL to PROD (verify Consul KV and MyGlue first)

## Approach

**Repo:** `C:\Users\donald.massey\PycharmProjects\csdigital-to-cstitle`, branch `LND-9408`. Changes are committed and pushed (`3597652`). `CONTEXT.md` and `docs/adr/` in that repo are untracked and belong to LND-7844, so keep them out of the LND-9408 commit.

### Design decision history

1. **First attempt (discarded).** Refresh inside `update_tbls3image_from_instruments` for instruments in the tblrecord sync window that were not loaded this run. Rejected: candidates only appear if tblrecord `_ModifiedDateTime` falls in the `DAYSTOSYNC` window. A PDF rebuild changes cs_digital `tblS3Image`, not necessarily tblrecord, so it can miss exactly the affected records.
2. **Current design.** Select from cs_digital `tblS3Image` directly by its own `_ModifiedDateTime`, independent of the instruments list.

### Current design

- Runs once per run in `main.run_s3image_refresh()`, right after `try_load_missing_images`, before the county loop. Uses its own TITLE and DIGITAL connections.
- `sql.get_recently_modified_tbls3image(digital_cursor, days)`: `SELECT recordID, s3FilePath, pageCount, fileSizeBytes FROM dbo.tblS3Image WHERE _ModifiedDateTime >= DATEADD(day, -?, GETDATE())`. Uses `GETDATE()` on the cs_digital server (the clock that writes `_ModifiedDateTime`), not `START_TIMESTAMP`.
- `helpers.refresh_tbls3image_metadata(title_cursor, digital_cursor, days)`: bulk-loads the recordIDs through the existing temp-table lookup `get_tbls3image_data_by_recordids`, matches case-insensitively, and UPDATEs `pageCount`, `fileSizeBytes`, `_ModifiedBy = CURRENT_USER`, `_ModifiedDateTime = GETDATE()` for rows that differ.
- Per field: a NULL or zero source value never overwrites a good target value. `s3FilePath` is never written. No S3 copy.
- **Same-object guard:** a row is updated only when the cs_digital and CSTitle `s3FilePath` are identical (exact, case-sensitive match, since S3 keys are case-sensitive). If CSTitle points at its own copy (for example `tx/historical_montague/...` vs `tx/montague/...`), the row is skipped, because the source size would describe a different file. Skips are logged at DEBUG with both paths and counted in the summary.
- Commits every 1000 rows (`TBLS3IMAGE_REFRESH_COMMIT_BATCH`) plus a final commit, to avoid one huge transaction and lock escalation on CSTitle `tblS3Image`.
- EOG needs no gate: EOG copies get fresh UUID recordIDs that have no cs_digital match, so they drop out of the join.
- `helpers.get_s3image_lookback_window()` reads env `S3IMAGE_LOOKBACK_WINDOW` (days, default 14). Fails closed with `ValueError` unless an integer >= 1. The ValueError is raised before any connection opens, so a bad value stops the run on purpose.
- Any other failure inside the refresh is logged with `logger.exception` (ERROR level, with traceback) and the load continues.
- Logging: per-record old/new values at DEBUG (`Refreshed tblS3Image metadata`). One INFO summary (`tblS3Image metadata refresh complete`) with `days`, `checked`, `matched`, `refreshed`, `skipped_different_path`.
- Docs: `S3IMAGE_LOOKBACK_WINDOW` added to README env table and the CLAUDE.md key vars line in the ETL repo.
- Config: add `S3IMAGE_LOOKBACK_WINDOW` to Consul KV only if a value other than 14 is wanted. Verify Consul KV before pushing to Dev or Prod, and add the MyGlue entry check from the global checklist.

### Windows (two different things, do not confuse)

- `DAYSTOSYNC`: existing. Per county, over tblrecord and the other clerk/IIE tables, relative to each county's `LastProcessedDate`. Unchanged.
- `S3IMAGE_LOOKBACK_WINDOW`: new. Global, over cs_digital `tblS3Image._ModifiedDateTime` only, relative to now. The refresh is idempotent, so a wider window than the run interval is safe.
- The lookback only moves forward from now. Rows modified before the window are never refreshed, so existing stale rows are cleared once by the backfill script (see Backfill Script).

## Findings (verified with real data, 2026-11-30)

- **A rebuild/replacement bumps `_ModifiedDateTime`.** Every mismatched row had a cs_digital `_ModifiedDateTime` after the CSTitle `_ModifiedDateTime` (days to years later). Writers: `cs_updates` and `LDI Image Replace`. The selector is valid.
- **Table size.** cs_digital `tblS3Image` has 111,770,654 rows, 0 NULL `_ModifiedDateTime`, 142,814 rows modified in 14 days, 320,690 in 30 days. No index. The range query returned 53,551 rows in about 1 second, so the unindexed scan is acceptable. No DBA table changes (such as an index on `_ModifiedDateTime`) will be requested.
- **Same object.** All 5 sampled mismatches have identical `s3FilePath` in both DBs (same prod bucket key), so CSTitle mirrors the source object and a metadata-only refresh is a complete fix. Across the 14-day window: 6 mismatched rows, 6 same_object, 0 different_object.
- **Spot checks confirmed by hand:** Fannin 1e641501 now 6 pages / 351,435 bytes (was 1 page); Fannin f13b95ee 2 pages; OK Love cab5a181 changed 2 to 1 page; OK Major b7644143 changed 5 to 2 pages; TX Bowie f1437f01 changed 2 to 1 page.
- **Backlog by lookback window** (mismatched rows, and rows pointing at a different S3 object):

  | Window (days) | Mismatched | Different object |
  |---|---|---|
  | 14 | 27 | 0 |
  | 30 | 160 | 0 |
  | 60 | 1,633 | 0 |
  | 90 | 1,651 | 1 |
  | 180 | 1,961 | 2 |
  | 365 | 2,770 | 3 |

  About 1,470 rows were modified 31-60 days ago (looks like one bulk replacement event, mostly `LDI Image Replace` with CSTitle sizes around 10 KB against about 600 KB in the source). The 14-day default never reaches them, so they are cleared by the one-time backfill script, not by a long first ETL run.
- **The 3 different-object rows** (page counts equal, sizes differ): recordIDs `5fb5a553-4f6b-4597-a745-b531f989ed78`, `60e7bcff-d286-44a8-a44f-4aaf43e346a5`, `ff97e89d-acf4-4930-9667-1babf23c39b8`. CSTitle points at `tx/historical_montague/<id4>/<id>.pdf`, the source at `tx/montague/<id4>/<id>.pdf`. These are genuinely different objects (a historical copy), so they are intentionally skipped by the same-object guard in both the ETL and the backfill.
- **The 14-day mismatch count moves.** The same 14-day check returned 6 earlier in the day and 27 later (about 10k source rows are modified per day, and the window is relative to now). Not a bug, but re-run if a number looks off.
- Dev `s3FilePath` values point at the prod bucket. This does not matter here because there is no S3 copy.

## Backfill Script (one-time, replaces a long first ETL run)

`query_1/backfill_tbls3image.py` clears the existing backlog so the ETL only has to carry the 14-day window afterwards.

- Dry run by default. Nothing is written without `--apply`. Idempotent, safe to re-run.
- Same rules as the ETL: update only when `s3FilePath` is identical, per-field NULL/zero protection, never writes `s3FilePath`, no S3 copy.
- All records and every county by default. `--since`/`--until` (both optional) and `--counties` narrow it.
- Resumable: the source is split into 257 `recordID` prefix partitions (`00`..`ff` plus an `other` catch-all so nothing is missed). Each finished partition is checkpointed in `backfill_state_dryrun.json` / `backfill_state_apply.json` (dry run and apply keep separate state). A crash, dropped connection or Ctrl+C resumes from the unfinished partitions by re-running the same command. `--restart` discards the checkpoint; changing `--since/--until/--counties` against an existing checkpoint is refused.
- Transient DB errors (10054/10060, timeouts, deadlocks) reconnect and retry the partition up to `--retries` (default 5) with backoff. A partition that still fails is listed at the end, the exit code is 1, and re-running resumes only the failed ones. `--workers` (default 4) runs partitions in parallel, each on its own connections.
- recordIDs are matched case-insensitively.
- Commits every 200 rows; the UPDATE re-checks the path and changed values, so a retried partition is idempotent. Any row count other than 1 exits non-zero. After a retry the printed `updated` is a lower bound; a follow-up dry run should show `stale=0`.
- `diff_report.csv` holds only the actionable categories (`stale`, `s3path_differs`) with both paths and a best-effort CS_Digital county column. Per-partition files are in `backfill_parts_dryrun/` and `backfill_parts_apply/`.
- Needs the `TITLE_*` and `DIGITAL_*` env vars. A dry run connects read-only. Offline tests: `query_1/test_backfill_tbls3image.py` and `query_1/test_revert_backfill.py` (56 passing together with the verifier tests).
- `--apply` runs so far (PROD, 2026-12-02): the 5-row pilot (`pilot_report.csv`, rollback `rollback_LND-9408_pilot.csv`), reverted afterwards with `revert_backfill.py`, then the full apply on the 4,068 approved rows (`approved_stale_report.csv`, rollback `rollback_LND-9408_full.csv`): `updated=4068`, post-verify 4,068 `match`. Both ran through scratchpad runners that parse the commented PROD block of the ETL `docker-compose.yml` without echoing credentials.
- Stamp and rollback (validated on PROD by the pilot and the full apply): with `--apply` every updated row gets `_ModifiedBy = 'LND-9408'` (not `CURRENT_USER`) and `_ModifiedDateTime = GETDATE()`. The UPDATE uses `OUTPUT deleted.*`, so the before values are the true values at write time, not the earlier SELECT. They are appended and fsynced to `rollback_LND-9408_<timestamp>.csv` (override with `--rollback-out`) before each 200-row commit, so every committed row has a before-image on disk. NULL is written as `<NULL>`. Columns: recordID, s3FilePath, old_pageCount, old_fileSizeBytes, old_ModifiedBy, old_ModifiedDateTime, new_pageCount, new_fileSizeBytes, new_ModifiedBy. Keep every rollback CSV; they are the only rollback record.
- `query_1/revert_backfill.py <rollback.csv> [...]` restores pageCount, fileSizeBytes, `_ModifiedBy` and `_ModifiedDateTime` from the CSV(s). Dry run unless `--apply`. A row is restored only if it still has `_ModifiedBy = 'LND-9408'` and the exact values the backfill wrote, so later ETL or operator edits are never overwritten. Idempotent. Newest rows first, so a row updated twice unwinds to its original. Run the dry run first: it prints how many would be restored.
- Before the first real `--apply`: `OUTPUT` without `INTO` fails if `tblS3Image` has an enabled trigger (nothing is written in that case, the batch rolls back). Check with `SELECT name FROM [countyScansTitle].sys.triggers WHERE parent_id = OBJECT_ID('[countyScansTitle].[dbo].[tblS3Image]')`.
- `--from-report diff_report.csv` re-reads only the `stale` rows listed in a previous dry run (current source and title values, re-classified) and, with `--apply`, updates just those that are still stale. It avoids a second full-table scan; without `--apply` it only verifies how many are still stale.

```
python backfill_tbls3image.py --from-report diff_report.csv   # verify only, no table rescan
python backfill_tbls3image.py                        # dry run, all records
python backfill_tbls3image.py --apply               # write, all records
python backfill_tbls3image.py --since 2025-09-01    # only rows modified since the migration
```

### Dry-run results so far (2026-12-01)

- **DEV (not representative):** the original single-scan version crashed on dropped connections (10054/10060) after 20-40 minutes. Post-2025-09-01 (9.9M rows) completed: 1,858 stale, 10,061 `s3path_differs` (DEV source paths point at the dev bucket, CSTitle at the prod bucket), 87% `missing_in_title`. A partial migration-era sample (about 49.8M of about 100M rows) showed 1,202 stale, mostly page/size decreases (San Augustine 543, Polk 171, Robertson 87; 643 on 2025-03-13 alone). DEV counts say nothing about PROD, and about 100M of the 110M source rows are bulk migration loads from 2025-03 to 2025-08.
- **PROD smoke test (rows modified since 2026-11-24, read-only):** 257 of 257 partitions in about 14.5 minutes, 0 retries, 0 failures. 54,315 source rows: 21 stale (all Matagorda), 16,458 match, 37,836 `missing_in_title` (70%, cause not yet confirmed; probably counties not loaded into CSTitle), 0 `s3path_differs`. The smoke report is kept as `query_1/diff_report_smoke_2026-11-24.csv`.
- **PROD all-records dry run (finished 2026-12-01, read-only, about 1h15m, 8 workers, 257 of 257 partitions, 5 transient retries, 0 failures):** 111,785,437 source rows. `missing_in_title` 101,819,267 (91%), `match` 9,864,357, `s3path_differs` 83,782, `stale` 18,031. Full write-up: `PROD_DRY_RUN_RESULTS_2026-12-01.md` in this folder; rows in `query_1/diff_report.csv`.
  - **Stale rows by title writer:** `LND-8093` 11,695 (all written 2026-07-13; McLennan, Fort Bend, Hood, Polk), `cs_updates` 6,278, others 58. Size differs on every stale row (source smaller on 13,479); page count decreases on 1,850 (San Augustine 1,242).
  - **Do not apply the full set yet.** LND-8093 measured page count and size from the file it uploaded, so for those 11,695 rows the title may be right and cs_digital stale (median source/title size 0.57). The San Augustine page-count decreases are also unexplained. Verify against S3 sizes for a sample of each group first; the script has no filter by title writer yet.
  - **S3 size verification (2026-12-01, `query_1/verify_s3_sizes.py`, read-only `head_object`, 20 random stale rows per group, report `query_1/s3_verify_report.csv`).** Compares the real object size with cs_digital and CSTitle `fileSizeBytes`:

    | Group | Population | S3 matches CSTitle | S3 matches cs_digital |
    |---|---|---|---|
    | `LND-8093` | 11,695 | 20 of 20 | 0 |
    | San Augustine | 1,278 | 18 of 20 | 2 |
    | other `cs_updates` | 5,000 | 3 of 20 | 17 |
    | other (`LND-8093-repair`, `LND-7726`, ...) | 58 | 7 of 20 | 13 |

    - `LND-8093`: cs_digital is the stale side. Must be excluded from any apply.
    - San Augustine: mixed. The page-count decreases are mostly correct in CSTitle, so a blanket apply is wrong. Page counts were not verified (size only).
    - `cs_updates` outside San Augustine: about 85% match the source (the intended fix), but about 15% (Jack, Tarrant, Polk) have S3 equal to the title, so a blanket apply would corrupt roughly 750 rows. Example: Polk source 1,693,570 bytes vs S3 and title 8,635,617.
    - `LND-8093-repair` rows (Throckmorton2, Bastrop) match the title.
    - Conclusion: no group-level rule is safe. The apply must be row-level: update only where the S3 object size equals the cs_digital size.
  - **365-day PROD dry run (`--since 2025-12-01`, finished 2026-12-01, 257/257 partitions, 0 failures) plus S3 verification.** Totals: 2,767 stale, 60 `s3path_differs`, 2,654,922 match, 7,580,598 `missing_in_title`. 658 stale rows S3-checked (all of the small groups, 500 of 2,609 `cs_updates`):

    | Group | Population | S3 matches cs_digital | S3 matches CSTitle |
    |---|---|---|---|
    | `cs_updates` (non-San Augustine) | 2,609 | 495 of 500 | 5 (Rusk2, Harrison2) |
    | San Augustine | 23 | 23 | 0 |
    | `LND-8093` | 88 | 0 | 88 of 88 |
    | `LND-8093-repair` / other | 47 | 41 | 6 (all Throckmorton2 `LND-8093-repair`) |

    - Recently modified cs_digital rows are about 99% correct for `cs_updates`, so the ETL 14-day window is sound for the main case.
    - **All 88 LND-8093 rows in the window were modified recently in cs_digital yet the title is correct on all of them (Rusk2 47, Nacogdoches 16, LaSalle2 9, Harrison2 5, Childress 4).** A recent source modification is not proof the source is right for those rows, so the ETL refresh would overwrite them. The ETL needs a guard (S3 size check or a title `_ModifiedBy` writer check; see Open Items).
  - **`s3path_differs` (83,782, skipped by the guard):** 80,284 title paths under `eog_<county>` (Cooke, Atascosa, Gonzales, McMullen, Jack), 972 `historical_*` (includes the 3 Montague rows), 2,526 not examined.

The earlier lookback-window estimate (about 2,770 stale in 365 days) was far below the all-records result (18,031) because of the LND-8093 bulk write and older rows. Review the groups in `PROD_DRY_RUN_RESULTS_2026-12-01.md`, especially rows where `pageCount` goes down, before applying. Run in a quiet period because each partition scans the unindexed source table. After the backfill, deploy the ETL with the default 14-day window; rows modified between the backfill run and the first ETL run are covered by the window overlap.

## Adversarial Review

Two rounds of independent reviewers on the uncommitted diff. No blockers in either round.

- Round 1 (first design): NULL/0 overwrite, case-sensitive recordID keys, metadata drift from the S3 object, volume, candidate selection gap (the reason for the redesign).
- Round 2 (current design): fixed single huge transaction (now batched commits), connection leak and connections outside the try, wrapper name shadowing the helper, vacuous test removed, wrapper/query/batch tests added, docs, blank-line and `with` formatting nits.
- Intentionally not changed: `fast_executemany` in the existing temp-table helper, and a query timeout (the 1-second result makes both low value).
- Verified OK by reviewers: case-insensitive match, per-field NULL/0 fallback, duplicate handling, temp-table session isolation, EOG never matching, statusID 18 untouched, log levels.

## Verification Queries (read-only, run from the CSTitle DB, linked server `[LINKTOPETL].[CS_Digital]`)

Top 5 mismatches in the window, with path comparison:

```sql
SELECT TOP 5
       t.recordID,
       d.pageCount AS src_pages, t.pageCount AS tgt_pages,
       d.fileSizeBytes AS src_size, t.fileSizeBytes AS tgt_size,
       d._ModifiedDateTime AS src_modified, d._ModifiedBy AS src_modified_by,
       t._ModifiedDateTime AS tgt_modified,
       d.s3FilePath AS src_path, t.s3FilePath AS tgt_path,
       CASE WHEN d.s3FilePath = t.s3FilePath THEN 1 ELSE 0 END AS same_object
FROM dbo.tblS3Image t
JOIN [LINKTOPETL].[CS_Digital].[dbo].[tblS3Image] d ON d.recordID = t.recordID
WHERE d._ModifiedDateTime >= DATEADD(day, -14, GETDATE())
  AND (   (d.pageCount     > 0 AND d.pageCount     <> ISNULL(t.pageCount, -1))
       OR (d.fileSizeBytes > 0 AND d.fileSizeBytes <> ISNULL(t.fileSizeBytes, -1)))
ORDER BY d._ModifiedDateTime DESC;
```

Same-object count for the window:

```sql
SELECT SUM(CASE WHEN d.s3FilePath = t.s3FilePath THEN 1 ELSE 0 END) AS same_object,
       SUM(CASE WHEN d.s3FilePath <> t.s3FilePath THEN 1 ELSE 0 END) AS different_object,
       COUNT(*) AS total_mismatched
FROM dbo.tblS3Image t
JOIN [LINKTOPETL].[CS_Digital].[dbo].[tblS3Image] d ON d.recordID = t.recordID
WHERE d._ModifiedDateTime >= DATEADD(day, -14, GETDATE())
  AND (   (d.pageCount     > 0 AND d.pageCount     <> ISNULL(t.pageCount, -1))
       OR (d.fileSizeBytes > 0 AND d.fileSizeBytes <> ISNULL(t.fileSizeBytes, -1)));
```

Backlog size by window (scans the source once per window size, slower):

```sql
SELECT w.days,
       COUNT(*) AS total_mismatched,
       SUM(CASE WHEN d.s3FilePath = t.s3FilePath THEN 0 ELSE 1 END) AS different_object
FROM (VALUES (14),(30),(60),(90),(180),(365)) AS w(days)
JOIN [LINKTOPETL].[CS_Digital].[dbo].[tblS3Image] d
  ON d._ModifiedDateTime >= DATEADD(day, -w.days, GETDATE())
JOIN dbo.tblS3Image t ON t.recordID = d.recordID
WHERE (   (d.pageCount     > 0 AND d.pageCount     <> ISNULL(t.pageCount, -1))
       OR (d.fileSizeBytes > 0 AND d.fileSizeBytes <> ISNULL(t.fileSizeBytes, -1)))
GROUP BY w.days
ORDER BY w.days;
```

## Open Items

- Optionally check windows older than 365 days (730, 1095) with the backlog-by-window query to see whether older stale rows exist.
- DONE (size only, 20 per group, see Findings): S3 verification of the risk groups. Page counts are not verified; that needs downloading PDFs (San Augustine only, if still needed).
- DONE: PROD dry run `--since 2025-12-01` and `verify_s3_sizes.py --per-group 500` (results in Findings). It overwrote `query_1/diff_report.csv` and `s3_verify_report.csv`; the all-records report is in `query_1/backup_full_run_2026-12-01/` and the 20-per-group S3 report is `query_1/s3_verify_report_20per_group.csv`.
- DONE 2026-12-02 (run clean: 18,031 verified, 0 errors, 1,448 PDF downloads): `verify_stale_s3.py` approved 4,068 of 18,031 stale rows; 13,963 rejected as `size_matches_title` (S3 already equals the title value, cs_digital is the stale side). By group: cs_updates_other 3,999 approved (2,551 size only, 1,448 size and page count verified) / 1,001 rejected; lnd8093 0 / 11,695; san_augustine 28 / 1,250; other 41 / 17. No `missing_in_s3`, `size_matches_neither`, `unreadable_pdf` or `pages_match_*` rows. Output: `query_1/s3_verified.csv`, `query_1/approved_stale_report.csv`. `backfill_tbls3image.py --from-report approved_stale_report.csv` (verify only, no `--apply`) against PROD confirmed 4,068 of 4,068 still stale and unchanged since the report. NEXT: apply only on the user's say-so, soon after this verify (S3 results are not re-checked at apply).
- Tool description (verify_stale_s3.py): `query_1/verify_stale_s3.py` (read-only, 11 offline tests in `test_verify_stale_s3.py`). Threaded (`--workers`, default 16) S3 verification of every stale row in a report. A row is approved only when the values the backfill would write describe the real S3 object: S3 size equals the value to be written (NULL/zero source falls back to the title value), and, only when the page count would change, the PDF's real page count (PyPDF2 `len(PdfReader(...).pages)`, same call as the ETL) equals the value to be written. Missing object, unreadable PDF, or any mismatch means not approved. Results append to `s3_verified.csv` per row, so a re-run skips rows already verified (re-checked if the report's values changed); expired AWS credentials stop the run cleanly and a re-run resumes. Output `approved_stale_report.csv` is in `diff_report.csv` format for `backfill_tbls3image.py --from-report approved_stale_report.csv` (verify first, then `--apply` only on the user's say-so). Run: `python verify_stale_s3.py --report backup_full_run_2026-12-01/diff_report.csv`. Excluding `LND-8093` rows is no longer a separate rule; the S3 check rejects them.
- Also built: `verify_s3_sizes.py --pages` (sampling mode, downloads only page-count-differing rows) for spot checks.
- Adversarial review of `verify_stale_s3.py` (independent reviewer, 2026-12-02): no wrong-approve bug found; all findings fixed, 47 offline tests pass. Fixed: (1) `page_count` only maps PDF parse errors to `unreadable_pdf`; download/network errors propagate and are retried on re-run instead of being cached as permanent rejections. (2) Bare HTTP 400/403 from HEAD (how expired or revoked keys appear) no longer abort on the first row; an `ErrorBreaker` stops the run after 25 consecutive identical `ClientError` codes, named expiry codes still stop immediately, and Ctrl-C cancels queued work cleanly. (3) `backfill_tbls3image.py --from-report` now skips any row whose current cs_digital pageCount/fileSizeBytes differ from the report's (`changed_since_report`), closing the verify-to-apply gap. NITs: a partial last CSV line from a crash is terminated before appending. Operational: `s3_verified.csv` has no staleness control for S3 itself, so run the `--from-report` verify and any apply soon after the S3 verification.
- DONE 2026-12-02 (uncommitted, offline tests only, not yet run in Dev): ETL S3 guard in `csdigital-to-cstitle/etl/helpers.py`. Decision: S3 check, not a date or writer comparison. A newer cs_digital `_ModifiedDateTime` proves nothing (all 88 LND-8093 rows in the 365-day window were modified after the title was written, yet the title is correct on every one; rebuilds bump the date without fixing size/pages), so S3 is the only independent source of truth. `verify_s3_metadata(s3_path, new_size, new_pages, current_pages)` runs per candidate row, after the same-object and unchanged checks and before the UPDATE: `head_object` size must equal the value to be written; the PDF is downloaded (PyPDF2, same as the ETL) only when the page count would change and must match. Rejections (`missing_in_s3`, `s3_size_mismatch`, `s3_pages_mismatch`, `unreadable_pdf`, `malformed_s3_path`) skip the row and log DEBUG; any S3 or download error skips the row, logs WARNING, and the row is retried on the next run while it is inside the window. Summary log now also reports `skipped_s3_unverified` and `skipped_s3_error`. Cost is about 27 to 160 HEAD calls per 14-day run. 10 new tests in `test/test_functions.py` (32 offline tests pass). The ETL role needs read access to the prod bucket (confirmed). Dev test plan step 5 should now expect `refreshed` to equal the same-object mismatch count minus `skipped_s3_unverified`.
- DONE 2026-12-02: the 2,526 "other" `s3path_differs` rows (output `query_1/s3path_investigation.csv`, HEAD on both the source and title path of every row). All 2,526 have a real object at BOTH paths, and on every row each side's recorded fileSizeBytes equals the S3 object at its own path, so the metadata is not stale; the rows just point at different keys. Three patterns: (1) `none_folder` 1,656 rows (Jack 1,611, Henderson 20, Stephens 11, Brooks 11, Leflore 3): title key starts with a literal `none/` instead of `tx|ok/<county>/`; all byte-identical to the source key's object, same pageCount/fileSizeBytes. The ETL builds the folder from `S3Key` (`etl/helpers.py:322`), so the likely cause is `S3Key` = 'none' when the title pointer was written (unverified). (2) `space_variant` 863 rows (San Augustine 472, Palo Pinto 391): `palopinto` vs `palo pinto`, `sanaugustine` vs `san augustine`, spelled one way in the source and the other in the title. 681 are byte-identical copies. 182 San Augustine rows (137 `cs_updates`, 45 `LND-8093`) are DIFFERENT documents under the same recordID: size differs and the title has 2-4 pages where the source says 1. That is a data question for the San Augustine owners (which document is right), not stale metadata. (3) `county_mismatch` 7 Oklahoma rows: title folder names a different county (for example Lincoln vs Garvin), objects byte-identical. Impact on this ticket: none. All are skipped by the same-object guard and none are in the 4,068 approved rows, so the full apply is unaffected. Repointing keys or deleting duplicate objects is out of scope; open a separate card if wanted. EOG (80,284) and `historical_*` (972) rows were already explained.
- Find out why 91% of PROD source rows are `missing_in_title` (per-county breakdown). They are never updated, but the rate is high.
- Then deploy the ETL with the default 14-day window. Note the ETL refresh has the same source-of-truth assumption; check whether it can touch LND-8093-written rows inside its window.
- **Decision: we will not ask the DBAs for any table changes** (no index on cs_digital `tblS3Image._ModifiedDateTime` or anything else). The ETL and the backfill work with the unindexed table as it is.
- Note on the card: rows pointing at a different S3 object (historical copies such as `historical_montague`) are skipped by design. If an image is re-uploaded to a different key, the refresh does not follow it (`s3FilePath` is never written).
- `query_1/diff_report.csv` is overwritten by every run. It currently holds the output of the in-progress or latest run (the `--since 2025-12-01` run); the all-records report is in `query_1/backup_full_run_2026-12-01/`.

## Dev Test Plan

1. Refresh the `AWS_*` env vars first.
2. Confirm Consul KV changes (only if overriding the default) and the MyGlue entry before pushing to Dev.
3. Run the backfill script dry run against Dev first if Dev has the same stale data, then the top-5 query, and record the recordIDs and values.
4. Run `python main.py` (or the container) in Dev with the default window, `LOG_LEVEL=DEBUG` if per-record old/new lines are wanted.
5. Expect one INFO line `tblS3Image metadata refresh complete` with `refreshed` equal to the same-object mismatch count from the window query and `skipped_different_path` equal to the different-object count, and DEBUG lines `Refreshed tblS3Image metadata` per record.
6. Re-run the top-5 query: those recordIDs should drop out and CSTitle `_ModifiedDateTime` should be fresh while `s3FilePath` is unchanged.
7. Confirm in Grafana Loki: `| json | level="ERROR"` shows no `tblS3Image metadata refresh failed`.
8. Confirm an EOG sibling county produces no refreshed rows and nothing else in the load changed.

## Completed

- 2026-11-30: Redesigned to select by cs_digital `tblS3Image._ModifiedDateTime` in a configurable lookback window (`S3IMAGE_LOOKBACK_WINDOW`).
- 2026-11-30: Two adversarial review rounds, all should-fix items applied.
- 2026-11-30: Same-object guard added after finding 3 rows pointing at `historical_montague` objects (skipped, counted in the summary log).
- 2026-12-01: Backfill script rewritten as a resumable, partitioned runner: all records, 257 recordID-prefix partitions, checkpointing, reconnect-and-retry, case-insensitive recordID match, `--from-report` verify/apply mode, county column in the report. 14 offline tests pass.
- 2026-12-01: PROD read-only smoke test passed (21 stale, 0 `s3path_differs`, 0 retries). DEV dry run completed for the post-2025-09 period only; DEV is not representative.
- 2026-12-01: PROD all-records dry run completed (111.8M rows, 18,031 stale, 83,782 `s3path_differs`, 0 failed partitions). Results and risk groups written up in `PROD_DRY_RUN_RESULTS_2026-12-01.md`.
- 2026-12-01: 24 ETL unit tests pass (excluding the two that need live infrastructure).
- 2026-12-01: Built `query_1/verify_s3_sizes.py` (read-only S3 size check, 7 offline tests in `test_verify_s3_sizes.py`; loads `AWS_*` from the gitignored `query_1/.env`, delete or let the keys expire after use). Sampled 20 rows per risk group: `LND-8093` title correct 20/20, San Augustine 18/20, other `cs_updates` source correct 17/20.
- 2026-12-02: Built `verify_stale_s3.py` (threaded, resumable, S3 size and page-count verification), adversarial review applied (47 offline tests), ran it on all 18,031 stale rows: 4,068 approved, 13,963 rejected. `--from-report` dry-run verify on the approved set: 4,068 of 4,068 still stale. Never applied.
- 2026-12-02: ETL S3 guard implemented (`verify_s3_metadata`, 10 new tests, 32 offline tests pass). ETL changes committed and pushed to `LND-9408` (`3597652`), six files; `CONTEXT.md` and `docs/` (LND-7844) left out.
- 2026-12-02: Backfill stamps `_ModifiedBy = 'LND-9408'`, captures before values with `OUTPUT deleted.*` into a rollback CSV (fsynced before each commit); `revert_backfill.py` built (guarded, idempotent, newest-first). 56 offline tests pass across the four test files. No triggers on `tblS3Image` (confirmed by the user).
- 2026-12-02: PROD pilot on 5 rows (Bowie, Fayette, Wharton, Dawson, San Augustine): `updated=5`, rollback CSV correct, re-verify `match` 5, stamp `LND-9408` returned by the database. Revert then restored all four columns on 5 of 5; a second revert run was a no-op. Full approved set re-verified afterwards: 4,068 of 4,068 still stale.
- 2026-12-02: Investigated the 2,526 "other" `s3path_differs` rows (HEAD on both paths, `s3path_investigation.csv`); no impact on the apply (see Open Items).
- 2026-12-02: Full PROD backfill apply on the 4,068 approved rows (explicit user go): fresh verify 4,068 of 4,068 stale, then `--from-report approved_stale_report.csv --apply --rollback-out rollback_LND-9408_full.csv`: `updated=4068`, 0 skipped, 0 rowcount != 1. Read-only verify afterwards: 4,068 `match`, 0 stale. Rollback CSV (4,068 rows) backed up to `query_1/backup_full_apply_2026-12-02/`.
- 2026-12-02 to 2026-12-04: Dev test of the ETL (image built by Jenkins `csdigital-to-cstitle-docker-build-publish`, run by the Dev Airflow DAG, verified in Grafana Loki `{environment="dev", service="csdigital-to-cstitle"}`). 23 `tblS3Image metadata refresh complete` lines from 2026-12-02 21:50Z to 2026-12-04 14:40Z (about hourly): `days=14`, `checked` 9,539 to 9,546, `matched` 7,511 to 7,515, `refreshed=0`, `skipped_different_path=4710`, `skipped_s3_unverified=0`, `skipped_s3_error=0` on every run. 0 ERROR or CRITICAL lines in 72h; the only WARNINGs are the existing `Unable to get manifest from datalake` baseline. Limit: Dev had no stale same-path row in the window, so the S3-verified UPDATE branch was never exercised in Dev; it is covered by the offline tests and the PROD pilot/backfill.
- 2026-12-04: Dev end-to-end test (`query_2/`): scenario A, record `e947cddb-a98e-44ec-945d-dffbd58a189b` (Roger Mills OK) had its title row made outdated (12 pages, 275,248 bytes) with the same-path source row holding the true 7 pages and 274,248 bytes (confirmed against the S3 object); scenario B, record `664f5e9c-1c1f-4003-a58b-4abddff417ec` (Wichita TX) had a source size 12,345 bytes larger than the S3 object. After the Dev Airflow run (summary line 2026-12-04T17:41Z: `refreshed=1`, `skipped_s3_unverified=1`, `skipped_s3_error=0`), A's title row was back to 7 pages and 274,248 bytes and B's title row was untouched: `04_verify_after_etl.sql` returned PASS on both. Restored both records to the saved before-image with `05_restore.sql` (verified field for field). The earlier Dev limit (UPDATE branch never exercised) is closed.
- 2026-12-04: Jira comment 6083686 rewritten in plain language with the jira-comment skill (draft in `jira-comment.md`). Shortcodes (`:info:`, `:check_mark:`, `:question:`) posted via markdown render as literal text, not emoji.
- 2026-11-30: Verified with real data that rebuilds bump `_ModifiedDateTime` and CSTitle mirrors the source S3 object.
