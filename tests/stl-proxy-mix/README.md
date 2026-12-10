# Locust load test: STL uploads and downloads through the s3-proxy at the same time (sandbox)

`locustfile.py` puts both kinds of file traffic on the Linode assets proxy (s3-proxy) at once, the way production
will use it after the move from AWS to Linode: half the users upload STL files, half download them. It measures how
much the proxy uses, and whether it fails, under that mix, to size the proxy for prod (plan
`rencana-loadtest-ulang.md`, run M1; meeting of 2026-12-07).

**Half the users upload, half download:** users 1, 3, 5, ... upload, 2, 4, 6, ... download (an odd number of users
has one more uploading user). Each half does what its own test does:

| Half | Like | Per file / per open |
|---|---|---|
| Uploading user: one designer dropping a batch of STL files on Design Export, 3 at a time | `stl-presign-upload` | `U1 generatePresignedUploadUrl` → `U2 PUT` through the proxy → `U3 createAssetFromKey`; one `batch of N files` row per drop |
| Downloading user: one person clicking STL previews, one file after another | `stl-proxy-download` | `D1 asset url` (a fresh signed link) → `D2 GET` the whole file through the proxy |

**Start-up:** before either half starts, the first user uploads the files to open, one 15 MB STL per downloading
user, `upload-parallel` at a time (rows `D0.1` to `D0.3`). Then **every user waits** `mix-start-gap-seconds` (5
minutes in the cases; row `D0.4` ends when the wait is over), so Grafana shows that small setup bump apart from the
main load: its CPU panels average over 5 minutes. Then both halves start at the same moment. Each downloading user
keeps a file of its own and opens it again and again, with a fresh signed link every time, **until every uploading
user is done** (or after `download-opens-per-user` opens, when that is not 0). So both kinds of traffic run together
for the whole run, and the run stops by itself when the uploads are done.

**For Grafana and the report, the main load starts when row `D0.4` is written** (the Logs tab says "main load starts
now"): take the window from there to the end of the run.

With N users the proxy gets up to N/2 × 3 uploads (`upload-parallel` 3) and N/2 downloads at once.

## Before the test

Follow [Run a test on the VM](../../README.md#run-a-test-on-the-vm) (sandbox free, token, start form, after the run).
For this test:
- **User class:** `StlProxyMixUser`.
- **Proxy setting:** for capacity runs, the proxy has a fixed number of pods (HPA min = max), so scaling doesn't
  hide the CPU per upload and download. Write down the setting (pods, CPU limit, HPA) for each run.
- **Cache:** the proxy's nginx cache fills its disk with every download (on 2026-12-07 a full cache disk made the
  downloads fail). Ask SRE for the cache disk usage before the run, or to clear it, and wait about 10 minutes
  between runs.
- **Data:** every case leaves files in the sandbox bucket (see the cases): check the team is fine with the amount.

## Start a case in the Locust dashboard

- **`mix-case`:** choose the case. It fills in Number of users, Ramp up, the `upload-*` and `download-*` fields, and
  under Advanced options Run time and Profile (`mix-caseB-<today>`), from the table below. Host is never filled.
  Start refuses if you change one of them afterwards; to run other values, choose `custom`.
- **Custom parameters:** besides `rata-token` and `run-by`, this test reads the shared `upload-*` fields
  (`common/upload.py`) for the uploading half and the `download-*` fields (`common/download.py`) for the
  downloading half:

| Parameter | Value in the cases | Meaning here |
|---|---|---|
| `mix-start-gap-seconds` | 300 | Wait after the files to open are uploaded, before the main load (row `D0.4`). 0 = no wait |
| `upload-file-mb` | 15 | Size of every file, uploaded and downloaded (0 = 15) |
| `upload-files-per-batch` | 60 | Files per uploading user (0 = 60) |
| `upload-batches-per-user` | 1 | Batches per uploading user; 0 = repeat until stopped (then the downloads go on too) |
| `upload-parallel` | 3 | Files at the same time per uploading user (Stackboard uses 3) |
| `upload-proxy-endpoint` | `https://proxy-sandbox-dynamic.rata.id` | The proxy under test. Leave as is |
| `download-files` | 0 | Files to open: 0 = one per downloading user (at most 80, so at most 160 users) |
| `download-opens-per-user` | 0 | Opens per downloading user; 0 = until every uploading user is done |
| `download-pause-seconds` | 0 | Pause between two opens of one downloading user |

Start refuses fewer than 2 users (nobody would download), `download-files` below the number of downloading
users, and a negative `mix-start-gap-seconds`.

## Cases

| Case (`mix-case`) | Users | Ramp up | Uploads at once | Downloads at once | Run time | Data uploaded |
|---|---|---|---|---|---|---|
| A 18 up + 6 down | 12 | 12/s | 18 | 6 | 30m | 366 files, about 5.4 GB |
| B 30 up + 10 down | 20 | 20/s | 30 | 10 | 40m | 610 files, about 8.9 GB |
| C 36 up + 12 down | 24 | 24/s | 36 | 12 | 40m | 732 files, about 10.7 GB |
| D 60 up + 20 down | 40 | 40/s | 60 | 20 | 60m | 1,220 files, about 17.9 GB |
| E 120 up + 40 down | 80 | 80/s | 120 | 40 | 60m | 1,240 files (30 per uploading user), about 18.2 GB |

- **A** puts together what each test passed alone: upload 18 at once (2026-12-02) and download 12 at once
  (2026-12-07, after the cache disk was cleared).
- **B** is the plan's M1.
- **C** has the upload test's case E as its upload half, which failed alone (2026-12-07, about 18% of files).
- **D** has about 80 files moving at once: the 86 visitors of the busiest hour (see below) as if they all came at
  the same moment, a safe upper bound. Its upload half is far above what passed alone (18), so expect failures until the proxy is scaled; run it to
  find out by how much, and only after the proxy setting for it is agreed with SRE. (Ran on 2026-12-09 before the
  start-up wait existed: 0 failures, but the downloads only overlapped the last ~20 s of the uploads.)
- **E** is twice D, for the headroom above it. 30 files per uploading user instead of 60 halves the data; with 120
  uploads at once the batch still lasts minutes. (40 downloading users was the most `download-files` allowed when E
  was written; it is 80 since 2026-12-10.)

Run them in order, A first, and stop if one fails. The cases are in `_config.py` (`CASES`); change them there and
in this table together.

**Real traffic, for comparison** (Umami, busiest hour on 19 Nov 2026): about 86 visitors in that hour on the pages
that upload or show files, most of them on the photo and x-ray pages (`/process/patient-photo` 42,
`/process/rontgen` 29). That is visitors per hour, not at the same moment, and mostly images, not STL. Turning it
into uploads and downloads at once (visitors per hour × minutes on the page ÷ 60) gives far fewer than case A: the
cases measure the proxy's capacity, not normal use.

## What to read in Locust

| Row | Meaning | Good |
|---|---|---|
| `U1 generatePresignedUploadUrl`, `U3 createAssetFromKey` | Backend calls of the uploading half | Fast, no failures |
| `U2 PUT proxy (15 MB)` | One upload through the proxy | 0 failures |
| `batch of 60 files` | One uploading user's whole drop: what a designer waits for. Fails when any of its files failed | 0 failures |
| `D0.1` to `D0.3` | The one-time upload of the files to open, before the main load | One per downloading user, no failures |
| `D0.4 wait before the main load` | The start-up wait (its time is `mix-start-gap-seconds`). Missing when the files to open failed | One row |
| `D1 asset url` | Backend call that gives the signed link | Fast, no failures |
| `D2 GET proxy 15 MB (cf DYNAMIC, nginx MISS)`, ... | One whole download, split by both caches' answers (Cloudflare, then the proxy's nginx) | No failures. Any `HIT` makes the run invalid (nginx `HIT`: Linode never saw it; Cloudflare `HIT`: the proxy never saw it) |

- Read the rows, not the **Aggregated** line: it mixes uploads, downloads and batches.
- Compare with the same rows of the single tests: an upload or download that is slower here than alone is the cost
  of the mix.
- **Downloads tab:** the summary line must show as many distinct request ids as downloads. Fewer means some
  downloads came from the proxy's cache and didn't reach Linode (see `tests/stl-proxy-download/README.md`, "The
  Downloads tab").

### Failures and what they mean

The same as the single tests: see "Failures and what they mean" in `tests/stl-presign-upload/README.md` (rows `U…`)
and `tests/stl-proxy-download/README.md` (rows `D…`). The ones this test is looking for:

| Failure | Cause |
|---|---|
| `status 503: no available server` on U2 or D2 | Traefik had no ready s3-proxy pod: the pods were overloaded or restarting |
| `status 502` / `status 504` on U2 or D2 | The proxy dropped the connection or timed out |
| `cut off after … MB` on D2 | A download stopped in the middle (on 2026-12-07: the cache disk was full) |
| `no file to open` (SETUP) | The upload of the files to open failed (rows `D0.x` say why): the run has no downloads |

## What to watch in Grafana

Use a **1-minute rate**, and note the normal values for a few minutes before you start (queries in the plan):

| Service | Watch |
|---|---|
| s3-proxy (`namespace="tools"`, `pod=~"s3-proxy.*"`, nginx) | CPU per pod and total (the main number), CPU throttling, replicas, restarts, memory, cache disk usage |
| `gateway`, `base` | CPU, memory |
| Node | Network in and out |

Set the time range to the run window, and take one screenshot per case next to the Locust results.

## Rehearsal on your own machine

```powershell
.\run-local.ps1 -Test stl-proxy-mix        # Windows
```
```bash
TEST=stl-proxy-mix ./run-local.sh          # macOS / Linux
```

Then open `http://localhost:8089`. Use small values: 2 users, `upload-file-mb` 1, `upload-files-per-batch` 3,
`download-opens-per-user` 3. It uploads 4 real 1 MB files to sandbox (3 + 1 to open) and downloads one 3 times.
Don't run the real cases from a laptop: they would measure your internet, not the proxy.

## After the test

The test never deletes anything. Everything it uploads has resource key `loadtest_mix|file_asset_id`:
- **Bucket:** under `loadtest-mix/file/...` in `assets-dynamic-dev`.
- **Database:** asset rows with that resource key.

The **Test data** tab lists every file (Test `stl-proxy-mix`), from the moment it is in storage. Download
**Download Data → Download test data CSV (latest run)** after each run and save it with the results; delete the
files as in `tests/stl-presign-upload/README.md`, "After the test" (`deleteAssets` with the asset ids, in chunks of
about 50). Files from a lost CSV: `assets(where: { resourceKey: { equals: "loadtest_mix|file_asset_id" } })`, or
the bucket prefix `loadtest-mix/`.

Save the Locust report, both CSVs (test data, opened files) and the Grafana screenshots of each run in `results/`
(e.g. `results/2026-12-08/`).

## Report template

| Case | Proxy setting (pods × CPU, HPA) | Start–end (WIB) | Uploads: files / failed / batches failed | Upload p95 (U2) | Downloads: done / failed / distinct request ids | Download p95 (D2) | s3-proxy CPU total (peak) | Throttling | Memory / cache disk | Replicas / restarts | gateway / base | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | | | | | | | | | | | | |
| B | | | | | | | | | | | | |
| C | | | | | | | | | | | | |
