# Locust load test: opening STL files through the s3-proxy (sandbox)

`locustfile.py` simulates people clicking STL previews in Stackboard, one file after another. It measures how much
the Linode assets proxy (s3-proxy) uses when 6, 10 or 12 people download STL files at the same time, to size the
proxy for prod (plan `rencana-loadtest-ulang.md`, run G1).

Each Locust user does what Stackboard's preview does for every click (`src/components/preview`: one file per click;
"Download file" uses the same URL):

1. `asset(id) { url size }` (GraphQL, gateway → `base`): a fresh signed link on the proxy
   (`getSignedUrlByPath` in rata-dynamic, valid 1 hour)
2. `GET` the whole file (Cloudflare → proxy → bucket), without the token: the link is the permission

The file is read in pieces and thrown away: nothing is kept in memory or written to disk, on the VM or your machine.
Its byte count is checked against the asset's size, so a download that stops halfway is a failure.

Once per run, before anyone opens anything, the first user uploads the files to open: one 15 MB STL per user
(`download-files`, rows `0.1` to `0.3`, the same presigned upload as `stl-presign-upload`); the other users wait for
it. Each user then gets a file of its own, opens it `download-opens-per-user` times (20) with no pause, and is done.
When every user is done, the run stops by itself.

N users keep up to N downloads going through the proxy at once. Cloudflare sits in front of the proxy and caches by
the whole URL; users never share a file and every open gets a fresh signed link, so every open reaches the proxy
(see "Cloudflare cache").

## Before the test

Follow [Run a test on the VM](../../README.md#run-a-test-on-the-vm) (sandbox free, token, start form, after the run).
For this test:
- **User class:** `StlProxyDownloadUser`.
- **Proxy setting:** for the capacity runs, the proxy has a fixed number of pods (see the plan: HPA min = max = 5),
  so scaling doesn't hide the CPU per download.
- **Data:** each run leaves one 15 MB file per user (`download-files`) in the sandbox bucket: 6, 10 or 12 files;
  see "After the test".

## Cloudflare cache

`proxy-sandbox-dynamic.rata.id` goes through Cloudflare, and a cache rule for this host stores the files. Its cache
key is the **whole URL, signature included** (sandbox, 2026-12-06/07):
- the same signed URL twice: the second answer was `cf-cache-status: HIT` (`Age: 13`), from Cloudflare, without
  reaching the proxy;
- two different signed URLs for the same file: both reached Linode (different `x-amz-request-id`).

A signed link has no random part: the backend signs it from the file, the current second and the expiry. So two
requests for the same file's link in the same second get the **same URL**, and the second download is a HIT. Users
starting together on one shared file would collide like that all the time. Hence:
- **one file per user** (`download-files` 0, or at least the number of users; Start refuses fewer), so users never
  share a link;
- a user asks for its next link at least 1 second after the previous one was answered. A 15 MB download takes
  longer anyway; this only waits after a fast one (a small rehearsal file).

The test asks for a fresh signed link on every open (`asset(id) { url }`, as Stackboard does) and never reuses one,
so no open is answered from Cloudflare's cache: every one reaches the proxy. Upload (`PUT`, row `0.2`) is not
cached.

As a safeguard, row 2 is split by Cloudflare's answer, the value of `cf-cache-status` as sent:

| Row ends in | Meaning (Cloudflare) | File sent by the s3-proxy? |
|---|---|---|
| `(MISS)` | not in the cache yet: fetched from the proxy, then stored | yes |
| `(DYNAMIC)` | not eligible for caching (no cache rule applied to this request): fetched from the proxy | yes |
| `(EXPIRED)` | in the cache but expired: fetched again from the proxy | yes |
| `(BYPASS)` | the cache was skipped (e.g. the proxy's headers said so): fetched from the proxy | yes |
| `(none)` | no `cf-cache-status` header at all (also when there was no answer) | yes, if the download succeeded |
| `(HIT)` | served from Cloudflare's cache | **no** |
| `(STALE)`, `(UPDATING)`, `(REVALIDATED)` | served from Cloudflare's cache (an old copy, or one checked with the proxy) | **no** |
| `(unexpected)` | a value that isn't one word: look at the header by hand | unknown |

Case A on sandbox (2026-12-07) gave none of `HIT` or `MISS`: all 120 opens landed in what is now one of the
"yes" rows (`DYNAMIC` or `none`), so they all reached the proxy. Write down the rows of every run.

**A row served from Cloudflare's cache (`HIT`, `STALE`, `UPDATING`, `REVALIDATED`) means something changed** (the
cache rule, or a link was reused): those opens didn't reach the proxy, so the run's proxy CPU in Grafana is not
valid. Note it, find out why (SRE: the cache rule), and run again.
Write down the HIT and MISS counts of every run.

## Start a case in the Locust dashboard

- **`stldl-case`:** choose the case (`A 6 at once`, `B 10 at once`, `C 12 at once`). It fills in Number of users,
  Ramp up, the `download-*` fields, `upload-file-mb`, and under Advanced options Run time and Profile
  (`stldl-caseB-<today>`). Host is never filled. Start refuses if you change one of them afterwards; to run other
  values, choose `custom` and type them yourself.
- **Custom parameters:** besides the shared `rata-token` and `run-by`, this test reads the `download-*` fields
  (help text starts with "Download tests"; shared with other download tests, see `common/download.py`), and of
  the upload fields only `upload-file-mb` and `upload-proxy-endpoint` (for the file it uploads at Start).

| Parameter | Value | Meaning |
|---|---|---|
| `download-files` | 0 = one per user | Files uploaded once at Start, one per user: each user opens only its own. At least the number of users, at most 20 (see "Cloudflare cache"). The cases set it to their user count |
| `download-opens-per-user` | 20 | Files each user opens, one after another; then it is done. 0 = repeat until stopped |
| `download-pause-seconds` | 0 | Pause between two opens of one user. 0 keeps N downloads going at once |
| `upload-file-mb` | 0 = 15 MB | Size of the file to open, at most 100 (the proxy takes 30 MB per upload) |
| `upload-proxy-endpoint` | `https://proxy-sandbox-dynamic.rata.id` | Where the test file is uploaded. Leave as is |

Start refuses `download-files` below the number of users (users sharing a file can collide on one signed link)
or over 20 (with 0, more than 20 users), and a negative opens or pause value, and says so on the form.

## Cases

From the plan (`rencana-loadtest-ulang.md`): run G1 is 10 people, each opening 20 STL files in a row. The cases
around it measure the proxy's CPU at 6, 10 and 12 downloads at the same time. How many people open STL previews at
once in real use is not known yet (ask the end users or the PM); these numbers are for sizing.

One Locust user is one person clicking STL previews, one after another.

| Case (`stldl-case`) | Downloads at once | Users | Ramp up | Opens per user | File | Run time | Downloaded | Left in bucket |
|---|---|---|---|---|---|---|---|---|
| A 6 at once | 6 | 6 | 6/s | 20 | 15 MB | 15m | 120 opens, about 1.8 GB | 6 files, about 90 MB |
| B 10 at once (G1) | 10 | 10 | 10/s | 20 | 15 MB | 20m | 200 opens, about 3 GB | 10 files, about 150 MB |
| C 12 at once | 12 | 12 | 12/s | 20 | 15 MB | 20m | 240 opens, about 3.6 GB | 12 files, about 180 MB |

`download-files` is the user count in every case (6, 10, 12). The files are uploaded one after another before the
downloads start (rows `0.x`, about half a minute for 12): leave that minute out when reading Grafana.

Run time is a cap with room to spare: a run usually ends by itself within a few minutes. The cases are in
`_config.py` (`CASES`); change them there and in this table together.

Run them in order (A, B, C), with at least 10 minutes between runs so each run's graphs are apart and the proxy is
back to rest. Write down the start and end time (WIB) of every run.

Upload and view together (plan run M1) will be a separate test, `stl-proxy-mix` (to be written).

## What to read in Locust

| Row | Meaning | Good |
|---|---|---|
| `0.1 generatePresignedUploadUrl`, `0.2 PUT proxy (… MB)`, `0.3 createAssetFromKey` | The one-time upload of the file to open (once per run) | 1 each, no failures |
| `1 asset url` | Backend call that gives the signed link (light: signing happens in `base`, no call to Linode) | Fast, no failures |
| `2 GET proxy … MB (MISS)`, `(DYNAMIC)`, `(none)`, ... | One whole download, split by Cloudflare's cache status: the time a person waits for the STL to show | No failures; time steady as users increase. A row served from the cache (`HIT`, ...) makes the run invalid (see "Cloudflare cache") |

- Row 2's time runs until the last byte, and its size column is the bytes actually received.
- Read the rows, not the **Aggregated** line: it mixes the one-time upload with the downloads.
- If `no file to open` shows on the Failures tab, the upload at Start failed (rows `0.x` say why) and nothing was
  downloaded.
- Locust runs on a VM in Singapore, the same region as the Linode bucket. If downloads are slow but the proxy is
  calm in Grafana, check the VM's own CPU and network: 12 users pull up to 12 × 15 MB at once.

### The Downloads tab

One row per download (newest first, the last 500), also failed ones and ones Stop cut off (`stopped`), to trace a
single download to Cloudflare, the proxy and Linode:

| Column | What it is |
|---|---|
| Time, Test, User, Asset id | when, which test, which Locust user (1, 2, ... in the run) and the file it opened |
| URL (without signature) | scheme, host and path of the download link. The query (`X-Amz-Signature`, ...) is never shown or saved: it would let anyone download the file for an hour |
| Status, cf-cache-status, Age | the answer: HTTP status, Cloudflare's cache status and `Age` (only on an answer from its cache) |
| cf-ray | Cloudflare's id of the request: give it to SRE to find it in Cloudflare's logs |
| x-amz-request-id | Linode's id of the request; missing when Linode never saw it (a `HIT`) |
| URL fingerprint | the first 8 hex characters of the full URL's SHA-256: the same fingerprint twice means the same signed URL was used twice |
| MB, Seconds, Result | bytes received, time until the last byte, and `ok` or the failure reason |

The top row sums up the latest run: `120 downloads · 120 distinct request ids · 0 reused URL fingerprints · 0 HIT`.
In a good run all four tell the same story: as many request ids as downloads (each one reached Linode), no reused
fingerprint (no signed URL used twice), no HIT. Fewer request ids than downloads, with no HIT, means some answers
came without the header: look at those rows.

Download Data → **Download opened files CSV (latest run)** / **(all runs)** has every row (not only the last 500), and
on the VM the list is kept like the Test data list (`downloads.csv` next to it), so it survives a Locust restart.
Save the latest-run CSV with the results.

### Failures and what they mean

| Failure | Cause |
|---|---|
| `Unauthorized` on rows 0.1, 0.3 or 1 | The token is wrong or expired (it works for 1 day after login; Start refuses an empty or expired one). Log in again, copy a new token and restart. |
| `no asset.url in the answer` on row 1 | The backend couldn't sign the link (it answers `url: null`). Check `base`'s log. |
| `status 403: AccessDenied` on row 2 | Storage refused the link: the proxy changed the request, or the link expired (1 hour; it is fresh for every click, so unlikely). |
| `status 502` / `status 504` on row 2 | Proxy overloaded or timed out. This is what the test is looking for: note the case and the time. |
| `cut off after … MB: …` on row 2 | The download started, then stalled for 60 s (`ReadTimeoutError` in brackets) or the connection closed (`ProtocolError`, `IncompleteRead`). |
| `incomplete download` / `size differs from the asset's size` on row 2 | The proxy sent fewer bytes than the file has, or another body (e.g. an error page with status 200). |
| `no response: ConnectionError …` | The connection was refused or dropped before any answer. The name in brackets says which. |
| `status 429`, or `status 403` with a Cloudflare page title | Cloudflare is blocking the test traffic (all from one VM IP), not a server failure. Ask SRE to allow the VM's IP. |

## What to watch in Grafana

The result of this test is which resources rise, and by how much, per case. Use a **1-minute rate** (a 5-minute
rate hides short bursts), and note the normal values for a few minutes before you start (queries in the plan):

| Service | Watch |
|---|---|
| s3-proxy (`namespace="tools"`, `pod=~"s3-proxy.*"`, nginx) | CPU per pod and total of all pods (the main number), CPU throttling, replicas, restarts, memory |
| `gateway`, `base` | CPU, memory |
| Node | Network out |

The total CPU of all proxy pods is the real need only while there is no throttling; with throttling the load is
above what the pods have.

For the report:
- Set the Grafana time range to the run window.
- One screenshot per case, next to the Locust results for that case.

## Rehearsal on your own machine

`run-local` at the repo root starts Locust in Docker with this test's script (Docker must be running):

```powershell
.\run-local.ps1 -Test stl-proxy-download        # Windows
```
```bash
TEST=stl-proxy-download ./run-local.sh          # macOS / Linux
```

Then open `http://localhost:8089`. It runs the same Locust version as the VM.

A local run is only for checking that the token, the settings and the steps work. Fill the start form as on the VM
(Host, token, `run-by`) with small values: 1 user, `upload-file-mb` 1, `download-opens-per-user` 3. It uploads one
real 1 MB test file to sandbox and downloads it 3 times, a second apart (a 1 MB download is fast, and the
backend signs links to the second; see "Cloudflare cache"). Expect 3 rows `2 GET proxy 1 MB (MISS)` and no HIT. Don't run the real cases from a laptop: the downloads would
measure your internet, not the proxy.

## After the test

The test never deletes anything. Each run leaves the files it uploaded at Start (one per user: 6, 10 or 12 files
of 15 MB), with resource key
`loadtest_download|file_asset_id`:
- **Bucket:** under `loadtest-download/file/...` in `assets-dynamic-dev`.
- **Database:** asset rows with resource key `loadtest_download|file_asset_id`.

The downloads themselves leave nothing.

**What to delete:** the dashboard's **Test data** tab lists every file the test put in storage (Test
`stl-proxy-download`), also when the run was stopped right after the upload. Download **Download Data → Download
test data CSV (latest run)** after each run and save it with the results.

| Asset row | What exists | How to delete it |
|---|---|---|
| `created` | the file in the bucket and its asset row | `deleteAssets(ids: [...])` on the gateway with the asset ids (deletes both) |
| `missing (step 3 failed)` | only the file in the bucket | delete the storage key in `assets-dynamic-dev` directly (someone with bucket access, e.g. SRE) |
| `unknown (stopped during step 3)` | the file; maybe its asset row | look it up: `assets(where: { url: { equals: "<storage key>" } })`. Found: `deleteAssets`. Not found: delete the storage key directly |

Files from a run whose CSV was lost can still be found with `assets(where: { resourceKey: { equals:
"loadtest_download|file_asset_id" } })` and by the bucket prefix `loadtest-download/`.

Save the Locust report, the opened files CSV (latest run) and Grafana screenshots of each run in `results/` (e.g.
`results/2026-12-08/`).

## Report template

A run with any open served from the cache ("From cache" above 0) is not valid for sizing: say so in Notes.

| Case | Downloads at once | Start–end (WIB) | Opens | Cache rows (e.g. `DYNAMIC 120`) | From cache (`HIT`, `STALE`, `UPDATING`, `REVALIDATED`) | Failed | Download time p50 / p95 | s3-proxy CPU total (peak) | Throttling | Proxy memory | Replicas / restarts | gateway / base | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 6 | | | | | | | | | | | | | |
| B (G1) | 10 | | | | | | | | | | | | | |
| C | 12 | | | | | | | | | | | | | |
