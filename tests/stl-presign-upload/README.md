# Locust load test: STL presigned upload (sandbox)

`locustfile.py` simulates designers dropping STL files on Design Export after the presign change.
Each Locust user does what Stackboard does for every file:

1. `generatePresignedUploadUrl` (GraphQL, gateway → `base`)
2. `PUT` the file to the upload link (Linode assets proxy → bucket)
3. `createAssetFromKey` (GraphQL, gateway → `base`)

A user uploads one batch of files, 3 at a time (same as Stackboard), and is then done. When every user is done, the
run stops by itself.
Each file is a real binary STL (a mesh that opens in a 3D viewer), built in memory at Start in the size you set, with a
unique id in its header so no two uploads are the same file (`common/files.py`).

The upload always goes through the proxy. If the backend returns a `*.linodeobjects.com` address
(sandbox does, until the backend PR is merged), the script sends it to the proxy the same way the frontend does.

## Before the test

Follow [Run a test on the VM](../../README.md#run-a-test-on-the-vm) (sandbox free, token, start form, after the run).
For this test:
- **User class:** `StlPresignUploadUser`.
- **Data:** every case leaves files in the sandbox bucket (see the cases below): check the team is fine with the
  amount before running B, C and F (F alone leaves about 35 GB).

## Start a case in the Locust dashboard

- **`stl-case`:** choose the case (`A normal`, `B busy`, `C worst`, `D 30 at once`, `E 36 at once`, `F 240 at once`). It fills in Number of users, Ramp up, the
  `upload-*` fields, and under Advanced options Run time and Profile (`stl-caseB-<today>`), from the table below.
  Host is never filled. Start refuses if you change one of
  them afterwards; to run other values, choose `custom` and type them yourself.
- **Number of users / Ramp up:** see the cases below (filled in by `stl-case`).
- **Custom parameters:** besides the shared `rata-token` and `run-by`, this test reads the `upload-*` fields (help
  text starts with "Upload tests"; shared with any other upload test, see `common/upload.py`).

| Parameter | Value | Meaning |
|---|---|---|
| `upload-file-mb` | 0 = 15 MB | Size of each file in MB, at most 100. Set it per case (see table) |
| `upload-files-per-batch` | 0 = 25 | Files in one batch (one patient's Design Export drop). Set it per case |
| `upload-batches-per-user` | 1 | Batches each user uploads; then it is done. 0 = repeat until stopped |
| `upload-parallel` | 3 | Files at the same time per user (Stackboard uses 3), at most 10 |
| `upload-wait-seconds` | 10 | Pause between two batches of the same user (only matters with more than 1 batch) |
| `upload-proxy-endpoint` | `https://proxy-sandbox-dynamic.rata.id` | The proxy under test. Leave as is |

`0` in `upload-file-mb` or `upload-files-per-batch` means this test's default: 15 MB and 25 files (case A).

With `upload-batches-per-user` 1, every user uploads its batch once. When every user is done, the run stops by itself
and the bar at the top turns grey ("Last run"); you don't need to press **Stop**.

Start refuses `upload-file-mb` over 100 and `upload-parallel` over 10, and says so on the form. The file is built
in the Locust VM's memory at Start (the uploads then share it), so a typo there (1500 for 15) could take the shared
dashboard down;
a file over 100 MB couldn't pass Cloudflare anyway. Type decimals with a dot (`1.5`): Start refuses a comma (`1,5`)
or an empty number field, and says which field.

## Cases

From the end users (Rt. Export / Design Export, November 2026):
- 1–2 people upload design exports; each uploads up to 3 patients at the same time.
- A patient's upload has about 25 files on average (new aligners usually 11–42, refinements 6–8, retainers 1–2),
  up to 160. Files are about 15 MB.
- About 50 patients a day per person. Dynamic and manufacture patients use the same upload (same page and resource
  key in Stackboard), so this one test covers both.

One Locust user is one patient's drop, so one person with 3 patients at once is 3 users.

| Case (`stl-case`) | Situation | Users | Ramp up | `upload-files-per-batch` | `upload-file-mb` | Run time | Data uploaded |
|---|---|---|---|---|---|---|---|
| A normal | 1 person, 3 patients at once | 3 | 3/s | 25 | 15 | 15m | 75 files, about 1.1 GB |
| B busy | 2 people, 3 patients each | 6 | 6/s | 60 | 15 | 20m | 360 files, about 5.3 GB |
| C worst | 2 people, 3 of the largest patients each | 6 | 6/s | 160 | 15 | 40m | 960 files, about 14 GB |
| D 30 at once | Capacity: 30 uploads at the same time | 10 | 10/s | 60 | 15 | 30m | 600 files, about 8.8 GB |
| E 36 at once | Capacity: 36 uploads at the same time (about the worst case of the Aligner imprint form) | 12 | 12/s | 60 | 15 | 30m | 720 files, about 10.5 GB |
| F 240 at once | Capacity: 80 uploading users, 240 uploads at the same time | 80 | 80/s | 30 | 15 | 60m | 2,400 files, about 35 GB |

B, D, E and F measure the proxy's CPU at 18, 30, 36 and 240 uploads at the same time (users × `upload-parallel` 3). For
these, run the proxy with a fixed number of pods (no scaling during the run) and read the total CPU of all pods
with a 1-minute rate, plus CPU throttling: a 5-minute rate hides short bursts.

Run time is a cap with room to spare: case A on 2026-11-30 uploaded about 11 MB/s in total, so B takes about
8 minutes, C about 22, D about 14 and E about 16. The cases are in `_config.py` (`CASES`); change them there and in this table together.

**F** is 80 uploading users with no downloads next to them: twice the upload half of `stl-proxy-mix` case E (40
users, 120 at once), with the same 30 files per user. Its download twin is `stl-proxy-download` case `D 80 at once`.
It is not measured yet: mix case E uploaded about 42 MB/s next to as much download (2026-12-09), at which F takes
about 14 minutes. Three things to know before running it:
- It leaves about 35 GB in the sandbox bucket: agree on that with the team first.
- An upload slower than Traefik's `readTimeout` fails with a Cloudflare `502` page (sandbox: 60 s by default, 300 s
  since 2026-12-09). With 240 at once each upload gets a small share of the speed, so check the Seconds column of the
  Failed requests tab: failures all above the limit mean the timeout, not the proxy.
- All 240 uploads leave from one VM: check the VM's own CPU and network before reading slow uploads as the proxy's.

Run them in order and stop if one fails: B only after A passes, C only after B.
To find how far above real use the setup goes, B can be repeated with more users (e.g. 12, then 20), only if agreed
with the team: it is beyond what the users do and uploads more data.
Write down the start and end time of every case.

## What to read in Locust

| Row | Meaning | Good |
|---|---|---|
| `1 generatePresignedUploadUrl` | Backend call that gives the upload link | Fast, no failures |
| `2 PUT proxy (… MB)` | The upload itself, through the proxy | 0 failures |
| `3 createAssetFromKey` | Backend call that records the asset | Fast, no failures |
| `batch of … files` | One whole drop: the time a designer waits | 0 failures; time stays steady as users increase |

- A batch counts as failed when any of its files failed. In the real app such a batch is not handed to Design Export at all, so this row is the one that matters most.
- Read the rows, not the **Aggregated** line: it also counts the batch rows.
- If row 2 says `direct to Linode` instead of `proxy`, the `upload-proxy-endpoint` field was empty and the proxy was not tested.
- Start refuses Host and `upload-proxy-endpoint` in different places (one on a fake server on your machine, `127.0.0.1` or `localhost`, the other not): the files would go somewhere else than the backend looks for them. To try the test on the dry run's fake server, put both on it (e.g. `http://127.0.0.1:8300`).
- Check the **Failures** tab for the reasons, and download the report (Download Data) after each case.
- Locust runs on a VM in Singapore, the same region as the Linode bucket (confirmed by SRE, 2026-11-20), and calls
  the public gateway and proxy like a browser. A small VM can still be the bottleneck: if uploads are slow but the
  proxy is calm in Grafana, check the VM's CPU and network.

### Failures and what they mean

| Failure | Cause |
|---|---|
| `Unauthorized` on steps 1 or 3 | The token is wrong, or it expired during the run (it works for 1 day after login; Start already refuses an empty or expired one). Log in again, copy the new token and restart the case. |
| `status 413` on step 2 | File over the proxy limit (30 MB). Only happens if `upload-file-mb` is above 30. |
| `status 403: AccessDenied` on step 2 | Storage refused the link: it expired before the upload started (links last 5 minutes), or the proxy changed the request. |
| `status 502` / `status 504` on step 2 | Proxy overloaded or timed out. This is what the test is looking for: note the case and the user count. A Cloudflare `502` page only on uploads longer than a fixed time (Failed requests tab, Seconds) is Traefik's `readTimeout` instead (found 2026-12-09: 60 s by default). |
| `no response: ReadTimeout …` | No answer for 2 minutes (1 minute for the backend calls). The request hung. |
| `no response: ConnectionError …` | The connection was refused or dropped. The name in brackets says which. |
| `status 429`, or `status 403` with a Cloudflare page title | Cloudflare is blocking the test traffic (all from one VM IP), not a server failure. Ask SRE to allow the VM's IP. |

## What to watch in Grafana

Find these services on sandbox before the test, and note their normal values for a few minutes before you start:

| Service | Watch | Bad sign |
|---|---|---|
| Linode assets proxy (`proxy-sandbox-dynamic`, nginx) | CPU, memory, network in, 5xx/413 | Memory keeps climbing, 502/504 |
| `base` | CPU, memory, pod restarts | A restart (crash), memory near its limit |
| `gateway` | CPU, request latency | Latency climbs as users increase |
| Database (if there is a dashboard) | Connections, slow queries | Connections near the limit |

The files no longer go through `base`; it only handles two small GraphQL calls per file.
If `base` stays flat while the proxy carries the load, that shows the presign change works.

For the report:
- Set the Grafana time range to the test window.
- Take one screenshot per case (A to F), next to the Locust results for that case.

## Rehearsal on your own machine

`run-local` at the repo root starts Locust in Docker with this test's script (Docker must be running):

```powershell
.\run-local.ps1 -Test stl-presign-upload        # Windows
```
```bash
TEST=stl-presign-upload ./run-local.sh          # macOS / Linux
```

Then open `http://localhost:8089`. It runs the same Locust version as the VM.

A local run is only for checking that the token, the settings and the three steps work. Fill the start form as on
the VM (Host, token, `run-by`) with small values: 1 user, `upload-file-mb` 1, `upload-files-per-batch` 3. It uploads 3 real test files to sandbox.
Don't run the real cases from a laptop: the 15 MB uploads would measure your internet, not the server.

## After the test

Everything uses resource key `loadtest_presign|file_asset_id`:
- **Bucket:** files are under `loadtest-presign/file/...` in `assets-dynamic-dev`.
- **Database:** asset rows have resource key `loadtest_presign|file_asset_id`.

Nothing is deleted automatically. Cases A, B and C together leave about 20 GB (1,395 files), D and E another
19 GB (1,320 files), and F about 35 GB (2,400 files), so clean up afterwards.

**What to delete:** the dashboard lists every file the test put in storage, from the moment its upload succeeded
(also when the run was stopped right after).
- **Test data** tab: one row per file, newest first (the last 500).
- **Download Data → Download test data CSV (latest run)**: the files of your run. Download it after each run and
  save it with the results. **(all runs)** has every run's files.
- On the VM the list is also kept in a file, so it is still there after a Locust restart. On your own machine
  (`run-local`) it is in memory only.

Each row has the storage key, the size, and the asset id:

| Asset row | What exists | How to delete it |
|---|---|---|
| `created` | the file in the bucket and its asset row | `deleteAssets(ids: [...])` on the gateway with the asset ids: it deletes both the row and the file. Run it by hand (e.g. a GraphQL client with a sandbox token), in chunks of about 50 ids |
| `missing (step 3 failed)` | only the file in the bucket | delete the storage key in `assets-dynamic-dev` directly (someone with bucket access, e.g. SRE) |
| `unknown (stopped during step 3)` | the file in the bucket; maybe its asset row (the run was stopped before step 3 answered) | look the asset up by its storage key: `assets` query with `where: { url: { equals: "<storage key>" } }`. Found: `deleteAssets` with its id. Not found: delete the storage key directly |

Files from a run whose CSV was lost can still be found by their resource key (`assets` query with
`where: { resourceKey: { equals: "loadtest_presign|file_asset_id" } }`) and by the bucket prefix
`loadtest-presign/`.

Save the Locust report and Grafana screenshots of each run in `results/` (e.g. `results/2026-11-24/`).

## Report template

| Case | Users | Files per batch | File size | Files uploaded | Failed files | Failed batches | Time per batch (p95) | Proxy (CPU / memory) | `base` | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 3 | 25 | 15 MB | | | | | | | |
| B | 6 | 60 | 15 MB | | | | | | | |
| C | 6 | 160 | 15 MB | | | | | | | |
| D | 10 | 60 | 15 MB | | | | | | | |
| E | 12 | 60 | 15 MB | | | | | | | |
| F | 80 | 30 | 15 MB | | | | | | | |
