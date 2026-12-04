# LND-9408 PROD all-records backfill dry run (2026-12-01)

Read-only dry run of `query_1/backfill_tbls3image.py` against PROD. Nothing was written to any database and `--apply` was never used.

## Run details

| Item | Value |
|---|---|
| Source | `AUS2-CH2-PETL01v.na.drillinginfo.com` / `cs_digital` (`tblS3Image`) |
| Target | `aus2-dtf-pap01v.na.drillinginfo.com` / `countyscanstitle` (`tblS3Image`) |
| Scope | All records, every county, no date filter |
| Started | 2026-12-01 11:15 |
| Duration | about 1 hour 15 minutes |
| Workers | 8 |
| Partitions | 257 (`recordID` prefix `00`..`ff` plus `other`), all completed |
| Transient errors | 5 `OperationalError` retries (partitions `e4`, `f7`, `f8`, `f9`, `ff`), all recovered on the next attempt, 0 failed partitions |
| Output | `query_1/diff_report.csv` (101,813 rows: `stale` and `s3path_differs` only, with county) |

A PROD smoke test (rows modified since 2026-11-24) ran first: 21 stale (all Matagorda), 0 `s3path_differs`, 0 retries. Its report is `query_1/diff_report_smoke_2026-11-24.csv`.

## Totals

111,785,437 source rows scanned.

| Category | Rows | Meaning | Would the script write it? |
|---|---|---|---|
| `missing_in_title` | 101,819,267 (91.1%) | No CSTitle `tblS3Image` row for the recordID | No |
| `match` | 9,864,357 (8.8%) | Same path, same pageCount and fileSizeBytes | No |
| `s3path_differs` | 83,782 | CSTitle row points at a different S3 object | No (same-object guard) |
| `stale` | 18,031 | Same path, pageCount and/or fileSizeBytes differ | Yes, with `--apply` |
| `source_null` | 0 | | No |

The `missing_in_title` share is high but those rows are never touched. The likely cause is counties that are not loaded into CSTitle; a per-county breakdown has not been run to confirm.

## Stale rows (18,031)

### What changed

| Change | Rows |
|---|---|
| Both pageCount and fileSizeBytes differ | 6,366 |
| fileSizeBytes only | 11,664 |
| pageCount only | 1 |
| Title value NULL or 0 | 0 |

Size direction (source vs title): the source is smaller on 13,479 rows and larger on 4,551. 8,799 rows differ by more than 50%. pageCount goes down (source lower than title) on 1,850 rows.

### Who last wrote the title row

| Title `_ModifiedBy` | Rows |
|---|---|
| `LND-8093` | 11,695 |
| `cs_updates` | 6,278 |
| `LDI Image Replace` | 31 |
| `LND-7726` | 13 |
| `LND-8093-repair` | 12 |
| `LND-7546` | 1 |

### Top counties (stale)

McLennan 2,157; Fort Bend 2,047; Polk 1,459; Hood 1,428; Orange 1,344; San Augustine 1,278; Smith 848; Hardin 783; Gregg 740; Jefferson 530; Ellis 464; Wharton 350; Tom Green 327; Panola2 246; Bowie 241; Liberty 239; Nacogdoches 232; Robertson 217; Tarrant 181; Cooke 180. The full list is in the report.

### When the title rows were last modified

The title `_ModifiedDateTime` is dominated by one day: 11,815 rows in 2026-07 (11,695 of them `LND-8093` on 2026-07-13). The remainder is spread from 2025-10 to 2026-11 (for example 2025-10: 547, 2026-06: 816, 2026-09: 227).

## Two groups that need checking before any apply

The refresh assumes cs_digital is the source of truth. In these two groups that assumption is not established.

### 1. LND-8093 rows (11,695)

- All were written on 2026-07-13 by the LND-8093 backfill, which uploaded files from the network share and measured page count and size from the file it uploaded (see `jira-repos/LND-8093/CLAUDE.md`).
- fileSizeBytes differs on every one of these rows. The source size is smaller on 9,317, and the median source/title size ratio is 0.566.
- pageCount differs on 3,165 rows (207 with the source lower).
- Counties: McLennan 2,157, Fort Bend 1,565, Hood 1,428, Polk 1,232, and others.
- Hypothesis (unverified): the title row describes the file LND-8093 actually put at that S3 key, and cs_digital `tblS3Image` is the stale side. If so, applying would overwrite correct metadata with stale values, the opposite of the Fannin bug this card fixes.

### 2. Page-count decreases (1,850)

- San Augustine accounts for 1,242 (source 1 page, title 2 to 6 pages; fileSizeBytes also differs on every row). All of the San Augustine stale rows (1,278) were last written by `cs_updates`, 1,242 of them on 2025-03-25.
- Other counties: Panola2 186, Robertson 165, Bowie 60, Cooke 55, Roger Mills 30, Nacogdoches 27, Jefferson 19.
- A page-count decrease could be a legitimate rebuild, or a source row that lost pages. The Fannin bug was the opposite direction (source gained pages).

### The `cs_updates` group (6,278)

Last written by `cs_updates` on a handful of dates (1,242 on 2025-03-25, 475 on 2026-06-17, rest spread out). Counties: Orange 1,344, San Augustine 1,278, Fort Bend 482, Wharton 348, and others. This looks like the original bug (source rebuilt after the first load) and is probably safe, but it has not been sampled against S3.

## `s3path_differs` (83,782, skipped by the same-object guard)

| Kind | Rows | Notes |
|---|---|---|
| Title path under `eog_<county>` | 80,284 | Same recordID, separate EOG hosted copy (Cooke 27,771; Atascosa 24,751; Gonzales 23,046; McMullen 4,716; Jack 2,026). Skipped by design. |
| `historical_*` copies | 972 | Montague 557 and others. Includes all 3 known Montague rows (`5fb5a553-...`, `60e7bcff-...`, `ff97e89d-...`). Skipped by design. |
| Other | 2,526 | Not examined (San Augustine 472, Palo Pinto 391, Henderson 20, Stephens 11, and others). |

The guard is working as intended: none of these would be updated, so the title metadata for a different object is never overwritten with the source object's values.

## Comparison with the earlier expectations

- The earlier lookback-window counts (27 stale within 14 days, 2,770 within 365 days) were measured against rows modified in cs_digital recently. The all-records result is 18,031, about 6.5 times the one-year figure, because it also covers rows modified long ago and the LND-8093 bulk write.
- The earlier DEV dry run is not comparable (DEV source paths point at the dev bucket).

## Recommendation

1. Do not apply the full set yet.
2. Verify against S3 first: for about 20 rows each from the LND-8093 group and the San Augustine group, compare the S3 object's actual size (and page count if practical) with the cs_digital and CSTitle values. This is read-only but needs fresh `AWS_*` keys.
3. If the title values match S3 for the LND-8093 group, exclude title rows last written by `LND-8093` (and likewise any other group where the title is correct) from the apply. The script has no such filter yet.
4. The `cs_updates` rows outside San Augustine look like the intended fix. Sample them against S3 the same way before applying.
5. Decide separately about page-count decreases.
6. After any apply, re-run the dry run: `stale` should drop to the rows intentionally left alone.

## Files

- `query_1/diff_report.csv`: this run's actionable rows (overwritten by the next run).
- `query_1/diff_report_smoke_2026-11-24.csv`: the PROD smoke test.
- `query_1/backfill_state_dryrun.json` and `query_1/backfill_parts_dryrun/`: checkpoint and per-partition reports for this run.
- `query_1/backfill_tbls3image.py`: the runner; `query_1/test_backfill_tbls3image.py`: 14 offline tests.

## Not yet done

- No S3 verification of the two groups above.
- No per-county breakdown of `missing_in_title`.
- No analysis of the 2,526 "other" `s3path_differs` rows.
- The ETL has not been Dev tested and nothing is committed.
