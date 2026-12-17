# LND-8378: Drop Runtitle and BPX from FTP CH Database Exports

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-8378
**Status:** In Progress
**Phase:** finish

Given: These customers haven't used this data since 2024.

The Runtitle company is no longer a customer.

https://git.drillinginfo.com/Land/ch-database-exports/blob/master/python_modules/deliveries.json

Given: The delivery process prunes old data from the customer-facing location. Pruning permanently deletes the data, so no archive remains.

Expected: Choose one of two options.

1. If a customer wants a clean front end and an archive, add an archive step. It would move pruned data to archive storage instead of deleting it.
2. If no customer needs an archive, remove the prune functions.

Given: The customers only have access to directories in the FTP that can't be shared over the Network. This was verified with Sean Clark that the FTP Custom_Shares the customers use can't be made available over the network shares.

> yeah that's on the main share, which does not allow connection over the network outside of the SFTP hosts
> - Sean Clark

Expected: Add the FTP copy functionality back and verify it works for Riverbend

## Approach

Repo: `Land/ch-database-exports` on git.drillinginfo.com (use `GH_HOST=git.drillinginfo.com gh ...`).

### Decisions

- Remove Runtitle and BP (ticket's "BPX" = `BP` entry, Karnes/Reeves; confirm) from `python_modules/deliveries.json`. Riverbend is the only remaining recipient.
- Archive, not delete: `gis_fss01` (`/mnt/gis_fss01/FTP/<recipient>`) is the archive. Customers cannot see it. `copy_to_network` already writes every delivery there, so stop pruning it (remove `Prune.older_network_folders()` and its call in `export()`).
- FTP is the customer-facing copy: `Custom_Shares/Riverbend/Enverus Courthouse Export` on fileshare.drillinginfo.com. Restore upload and prune folders older than 4 months on the FTP side only. Customers want a clean folder.
- `Custom_Shares` cannot be mounted (Sean Clark), so FTP upload and prune must go through the fileshare API/SFTP client, not a filesystem path.
- Root cause: April 2026 LND-7633 (PR #40, commits `dcefe197`, `ee58c910`, `6586996f`, `e37d5bb7`) replaced `upload_to_sftp` + FTP pruning with `copy_to_network`, so customers stopped receiving data on the FTP.
- Update README and instructions to make the two-location design explicit (FTP = live, gis_fss01 = archive).
- Delete `python_modules/deliveries.backup` (plaintext fileshare creds) and rotate if still live. Credentials go in `.env`.

- Same SFTP host (`fileshare-in.drillinginfo.com`) and account (`fileshareuser`). Rewrite `upload_to_sftp` and `delete_from_ftp` directly on `paramiko` (no `pysftp`), host/user/password from env, verify host key. Do not rotate the password. consul-kv and MyGlue deferred for now (still required before Dev/Prod push).

- FTP prune is archive-verified: delete an FTP `YYYY-MM` folder only if the same folder exists on gis_fss01. Otherwise skip and log a warning. Stranded old folders stay on the FTP; no backfill in this ticket.

- Upload success gates the FTP prune and `notify_customer` per recipient. On upload failure: skip FTP prune, skip customer notification, still run `copy_to_network` so the archive stays complete. Notify only on success.

- Failed upload fails the run: after the archive copy completes, re-raise so `export()` exits non-zero and the Airflow task goes red. No failure email.

- Customer email link: change `CUSTOMER_DOWNLOAD_URLS["Riverbend"]` in `utils.py` from `#/gisfss01/Riverbend/` (LND-8156, not customer-visible) to `https://fileshare.drillinginfo.com/#/Custom_Shares/Riverbend/Enverus%20Courthouse%20Export`. Remove `BP` and `Runtitle` entries from that map.
- Remove `BP` and `Runtitle` from `deliveries.json` and `deliveries_dev.json`. `full_delivery.json` and `tests/test_deliveries.json` have no references.

- Verification: (1) unit tests for prune guard and upload-failure gating (extend `tests/test_prune.py`, mock paramiko, temp dirs for the archive); (2) Dev run with `deliveries_dev.json` against the Dev path; check upload lands, rerun is idempotent, and prune only deletes an FTP month when its copy exists in the archive; (3) final check in Prod is unavoidable, since nothing can run there ahead of time. Prod first run relies on the prune guard.
- Dev config contacts are only `landdevteam@drillinginfo.com`. Never email Riverbend during testing.

- Dev never touches `Custom_Shares`. Dev testing uses gis_fss01 only (TEMP), for both the FTP write and the archive copy. Upload creates missing remote dirs (old code used `makedirs`).
- Customer email link is built in `utils.py` from `remote_path` (portal base + URL-encoded path); delete the hardcoded `CUSTOMER_DOWNLOAD_URLS` map.
- Config keys: add `remote_path` (SFTP target, restored from the old config); keep `network_path` unchanged and document it in the README as the archive (gis_fss01).

- Dev uses separate LIVE (SFTP `remote_path`) and ARCHIVE (`network_path`) folders so the prune guard is genuinely exercised. A Dev run must exercise both the SFTP upload and the archive copy.
- Startup check: refuse to run if `remote_path` and `network_path` are identical for any recipient.

- Dev paths (deliveries_dev.json): `remote_path` = `gisfss01/TEMP/Riverbend/LIVE`, `network_path` = `/mnt/gis_fss01/FTP/TEMP/Riverbend/ARCHIVE`. TEMP keeps Dev prune away from the prod archive (`gisfss01/Riverbend` = `/mnt/gis_fss01/FTP/Riverbend`).
- Prod paths: `remote_path` = `Custom_Shares/Riverbend/Enverus Courthouse Export`, `network_path` = `/mnt/gis_fss01/FTP/Riverbend`.

- `gisfss01/TEMP/` exists on the SFTP side (confirmed).

### Open

- None. Planning complete; ready to implement.

## Handoff

**Real repo:** git.drillinginfo.com/Land/ch-database-exports (default branch: master)
**Clone path:** C:\Users\donald.massey\PycharmProjects\jira-repos\LND-8378\ch-database-exports
**Work branch:** LND-8378-drop-runtitle-bp-restore-sftp

### Implementation checklist

- [x] `python_modules/deliveries.json`: remove `BP` and `Runtitle`; add Riverbend `remote_path` = `Custom_Shares/Riverbend/Enverus Courthouse Export`; keep `network_path` = `/mnt/gis_fss01/FTP/Riverbend`.
- [x] `python_modules/deliveries_dev.json`: remove `BP` and `Runtitle`; Riverbend `remote_path` = `gisfss01/TEMP/Riverbend/LIVE`, `network_path` = `/mnt/gis_fss01/FTP/TEMP/Riverbend/ARCHIVE`; contacts stay `landdevteam@drillinginfo.com` only.
- [x] Delete `python_modules/deliveries.backup` (plaintext fileshare creds). Do not rotate the password.
- [x] `utilities/utils.py`: add `upload_to_sftp` and `delete_from_ftp` on `paramiko` (no pysftp). Host `SFTP_HOST`, `SFTP_USER`, `SFTP_PASSWORD` from env (no hardcoded defaults), verify the host key (decide source: known_hosts file vs `SFTP_HOST_KEY` env; ask if unclear). Upload creates missing remote dirs. `delete_from_ftp` only touches `YYYY-MM` folders older than the window.
- [x] `utilities/utils.py`: delete `CUSTOMER_DOWNLOAD_URLS`; build the customer link in `notify_customer` from `remote_path` (portal base constant + URL-encoded path).
- [x] `utilities/prune.py`: replace `older_network_folders` with an FTP-side prune (`older_ftp_folders`) that deletes an FTP `YYYY-MM` folder only if the same folder exists under `network_path`; otherwise skip and log a warning. Remove the gis_fss01 prune and `delete_from_network` if unused.
- [x] `ch_database_exports.py`: per recipient, after `copy_to_network`, upload to SFTP. Upload success gates the FTP prune and `notify_customer`. On upload failure still run `copy_to_network`, skip prune and customer notification, and re-raise after the archive copy so the run exits non-zero. Remove the gis_fss01 prune call.
- [x] Startup check: refuse to run if `remote_path` equals `network_path` for any recipient.
- [x] `requirements.txt`: confirm `paramiko` present and `pysftp` absent. Add `SFTP_*` vars to any env example/Dockerfile/compose docs.
- [x] Tests: extend `tests/test_prune.py` (guard skips folders missing from archive, deletes when present, ignores non-`YYYY-MM` names); add tests for upload-failure gating and the startup check (mock paramiko, temp dirs for archive).
- [x] README and instructions: document FTP (`remote_path`, `Custom_Shares`, customer-facing, pruned at 4 months) vs gis_fss01 (`network_path`, archive, never pruned), the `SFTP_*` env vars, the prune guard, and the fail-on-upload-failure behavior.

### Verification

- Local: pytest suite incl. new tests.
- Dev run with `deliveries_dev.json`: upload lands in `gisfss01/TEMP/Riverbend/LIVE`, archive copy lands in `/mnt/gis_fss01/FTP/TEMP/Riverbend/ARCHIVE`, rerun is idempotent, an old fake `YYYY-MM` folder in LIVE is pruned only when present in ARCHIVE, email goes only to `landdevteam@drillinginfo.com` with a TEMP link. Never touch `Custom_Shares` in Dev.
- Prod: cannot be run ahead of time. First Prod run relies on the prune guard. Afterwards check the `Custom_Shares/Riverbend/Enverus Courthouse Export` listing and have Riverbend confirm the new month.

### Deployment gates

Before pushing to Dev or Prod: add `SFTP_HOST`, `SFTP_USER`, `SFTP_PASSWORD` (and host key setting) to consul-kv, and make a MyGlue entry for the SFTP secret. Deferred for now by user, but required before release.

## Completed

Session 2 (implement), local commits only on `LND-8378-drop-runtitle-bp-restore-sftp` (not pushed, no PR):

- `ca72bc7` Items 1-3: BP and Runtitle removed from `deliveries.json` and `deliveries_dev.json`; Riverbend `remote_path` added (prod and Dev TEMP LIVE/ARCHIVE paths); `deliveries.backup` deleted (not referenced anywhere).
- `c5a4b1d` Items 4-9: paramiko `sftp_connection`, `upload_to_sftp`, `list_ftp_folders`, `delete_from_ftp`, `validate_delivery_paths` in `utils.py`; `CUSTOMER_DOWNLOAD_URLS` removed and the link built from `remote_path`; `Prune.older_ftp_folders` with the archive guard (`Prune` no longer takes `config`); `export()` uploads after the archive copy, gates prune and `notify_customer` on upload success, and raises `RuntimeError` after all recipients are processed; `paramiko==3.5.1` added to `requirements.txt` (it was not there before; `pysftp` absent).
- `016a001` Item 10: rewrote `tests/test_prune.py` (old one needed a live SFTP container and imported modules that no longer exist), added `tests/test_export.py`, removed a dead `filterwarnings` line from `tests/pytest.ini`. 18 tests pass locally with `python -m pytest tests/test_prune.py tests/test_export.py -o addopts=""` from `python_modules`.
- Item 11: README documents FTP vs archive, `SFTP_*` vars, guard, failure behavior and the corrected config key list.

Decisions made during implementation:

- Host key source: `SFTP_HOST_KEY` env var (`<type> <base64>`), checked before the password is sent. Chosen by user.
- Startup check compares `remote_path` to `network_path` after mapping the SFTP root `gisfss01/` to `/mnt/gis_fss01/FTP/`, case-insensitive. A literal string compare could never catch the Dev aliasing case.
- Archive copy and upload run per month; after the first upload failure for a recipient, later months skip the upload but still archive. FTP prune failure is logged and does not fail the run.

Not done, for Session 3 / the user:

- `tests/test_datetime_ops.py` was already broken (`from deliver import utils`); left alone, out of scope.
- Dev run and the Prod first-run check from Verification. Both need `SFTP_*` vars and the Deployment gates below.
- There is no `.env` example in the repo; env vars are documented in the README only. The Airflow Variable `ch_database_exports` (Nomad meta) must carry `SFTP_HOST`, `SFTP_USER`, `SFTP_PASSWORD`, `SFTP_HOST_KEY`.
