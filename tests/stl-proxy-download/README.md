# Locust load test: opening STL files through the s3-proxy (sandbox)

`locustfile.py` simulates people clicking STL previews in Stackboard, one file after another. It measures how much
the Linode assets proxy (s3-proxy) uses when 6, 10, 12 or 80 people download STL files at the same time, to size the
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
it. Each user then gets a file of its own, opens it `download-opens-per-user` times (20; 40 in case D) with no pause,
and is done.
When every user is done, the run stops by itself.

N users keep up to N downloads going through the proxy at once. Cloudflare sits in front of the proxy and caches by
the whole URL; users never share a file and every open gets a fresh signed link, so every open reaches the proxy
(see "Caches: Cloudflare and nginx").

## Before the test

Follow [Run a test on the VM](../../README.md#run-a-test-on-the-vm) (sandbox free, token, start form, after the run).
For this test:
- **User class:** `StlProxyDownloadUser`.
- **Proxy setting:** for the capacity runs, the proxy has a fixed number of pods (see the plan: HPA min = max = 5),
  so scaling doesn't hide the CPU per download.
- **Data:** each run leaves one 15 MB file per user (`download-files`) in the sandbox bucket: 6, 10, 12 or 80 files;
  see "After the test".

## Caches: Cloudflare and nginx

A download passes two caches: Cloudflare (in front of `proxy-sandbox-dynamic.rata.id`), then nginx's own cache on
the s3-proxy (`proxy_cache`, 10 minutes, archives not cached; SRE). Both use the **whole URL, signature included**,
as the key (nginx since 2026-12-07; sandbox measurements 2026-12-06/07):
- the same signed URL twice: the second answer came from a cache, without reaching Linode (the same
  `x-amz-request-id`, or a Cloudflare `HIT` with an `Age`);
- two different signed URLs for the same file: both reached Linode (different `x-amz-request-id`).

A signed link has no random part: the backend signs it from the file, the current second and the expiry. So two
requests for the same file's link in the same second get the **same URL**, and the second download comes from a
cache. Users starting together on one shared file would collide like that all the time. Hence:
- **one file per user** (`download-files` 0, or at least the number of users; Start refuses fewer), so users never
  share a link;
- a user asks for its next link at least 1 second after the previous one was answered. A 15 MB download takes
  longer anyway; this only waits after a fast one (a small rehearsal file).

The test asks for a fresh signed link on every open (`asset(id) { url }`, as Stackboard does) and never reuses one,
so no open should come from a cache: every one reaches the proxy and Linode. Upload (`PUT`, row `0.2`) is not
cached.

To check that, row 2 is split by both caches' answers, as sent: `(cf <cf-cache-status>, nginx <X-Cache-Status>)`,
e.g. `2 GET proxy 15 MB (cf DYNAMIC, nginx MISS)`. `none` means the header was missing (also when there was no
answer); `unexpected` a value that isn't one word (look at the header by hand).

| Cache | Answer | Meaning | Valid for sizing? |
|---|---|---|---|
| nginx (`X-Cache-Status`) | `MISS`, `EXPIRED`, `BYPASS` | the proxy fetched the file from Linode | yes |
| nginx | `HIT` (also `STALE`, `UPDATING`, `REVALIDATED`) | the proxy answered from its cache disk: **Linode never saw it** | **no** for Linode; the proxy still sent the file |
| Cloudflare (`cf-cache-status`) | `DYNAMIC`, `MISS`, `EXPIRED`, `BYPASS`, `none` | Cloudflare passed the request on to the proxy | yes |
| Cloudflare | `HIT` (also `STALE`, `UPDATING`, `REVALIDATED`) | Cloudflare answered from its cache: **the proxy never saw it** | **no** |

Expect only `(cf DYNAMIC, nginx MISS)` rows. Case A on sandbox (2026-12-07, before nginx sent `X-Cache-Status`)
gave only `DYNAMIC` or no Cloudflare header. Write down the rows of every run.

**Any HIT means something changed** (a cache rule, or a link was reused): those opens didn't reach Linode (nginx
HIT) or the proxy (Cloudflare HIT), so the run is not valid for sizing. Note it, find out why (SRE), and run again.
The Downloads tab's summary counts both (`… nginx HIT · … Cloudflare HIT`).

## Start a case in the Locust dashboard

- **`stldl-case`:** choose the case (`A 6 at once`, `B 10 at once`, `C 12 at once`, `D 80 at once`). It fills in Number of users,
  Ramp up, the `download-*` fields, `upload-file-mb`, and under Advanced options Run time and Profile
  (`stldl-caseB-<today>`). Host is never filled. Start refuses if you change one of them afterwards; to run other
  values, choose `custom` and type them yourself.
- **Custom parameters:** besides the shared `rata-token` and `run-by`, this test reads the `download-*` fields
  (help text starts with "Download tests"; shared with other download tests, see `common/download.py`), and of
  the upload fields only `upload-file-mb` and `upload-proxy-endpoint` (for the file it uploads at Start).

| Parameter | Value | Meaning |
|---|---|---|
| `download-files` | 0 = one per user | Files uploaded once at Start, one per user: each user opens only its own. At least the number of users, at most 80 (see "Caches: Cloudflare and nginx"). The cases set it to their user count |
| `download-opens-per-user` | 20 (40 in case D) | Files each user opens, one after another; then it is done. 0 = repeat until stopped |
| `download-pause-seconds` | 0 | Pause between two opens of one user. 0 keeps N downloads going at once |
| `upload-file-mb` | 0 = 15 MB | Size of the file to open, at most 100 (the proxy takes 30 MB per upload) |
| `upload-proxy-endpoint` | `https://proxy-sandbox-dynamic.rata.id` | Where the test file is uploaded. Leave as is |

Start refuses `download-files` below the number of users (users sharing a file can collide on one signed link)
or over 80 (with 0, more than 80 users), and a negative opens or pause value, and says so on the form.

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
| D 80 at once | 80 | 80 | 80/s | 40 | 15 MB | 60m | 3,200 opens, about 47 GB | 80 files, about 1.2 GB |

`download-files` is the user count in every case (6, 10, 12, 80). The files are uploaded one after another before the
downloads start (rows `0.x`, about half a minute for 12, a few minutes for 80): leave that time out when reading
Grafana.

**D** is 80 people downloading at once, with no uploads next to them: twice the download half of `stl-proxy-mix`
case E (40 at once, which ran without a failed download on 2026-12-09). 80 is the most the test allows
(`download-files` at most 80). Each user opens its file 40 times instead of 20, so the downloads last well over
5 minutes and Grafana's 5-minute panels show the full load. Its upload twin is `stl-presign-upload` case
`F 240 at once` (80 uploading users). It is not measured yet: mix case E moved about 90 MB/s in total, at which D
takes about 9 minutes. With 80 downloads from one VM, check the VM's own CPU and network before reading slow
downloads as the proxy's.

Run time is a cap with room to spare: A to C usually end by themselves within a few minutes. The cases are in
`_config.py` (`CASES`); change them there and in this table together.

Run them in order (A, B, C, D), with at least 10 minutes between runs so each run's graphs are apart and the proxy is
back to rest. Write down the start and end time (WIB) of every run.

Upload and view together (plan run M1) will be a separate test, `stl-proxy-mix` (to be written).

## What to read in Locust

| Row | Meaning | Good |
|---|---|---|
| `0.1 generatePresignedUploadUrl`, `0.2 PUT proxy (… MB)`, `0.3 createAssetFromKey` | The one-time upload of the file to open (once per run) | 1 each, no failures |
| `1 asset url` | Backend call that gives the signed link (light: signing happens in `base`, no call to Linode) | Fast, no failures |
| `2 GET proxy … MB (cf DYNAMIC, nginx MISS)`, ... | One whole download, split by both caches' answers: the time a person waits for the STL to show | No failures; time steady as users increase. A row with a `HIT` makes the run invalid (see "Caches: Cloudflare and nginx") |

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
| Status, X-Cache-Status (nginx), cf-cache-status, Age | the answer: HTTP status, the proxy's cache status, Cloudflare's cache status and `Age` (only on an answer from Cloudflare's cache) |
| cf-ray | Cloudflare's id of the request: give it to SRE to find it in Cloudflare's logs |
| x-amz-request-id | Linode's id of the request; missing on a Cloudflare `HIT`, and repeated (the stored one) on an nginx `HIT` |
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
backend signs links to the second; see "Caches: Cloudflare and nginx"). Expect 3 downloads in rows
`2 GET proxy 1 MB (cf …, nginx MISS)` and no HIT. Don't run the real cases from a laptop: the downloads would
measure your internet, not the proxy.

## After the test

The test never deletes anything. Each run leaves the files it uploaded at Start (one per user: 6, 10, 12 or 80 files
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

| Case | Downloads at once | Start–end (WIB) | Opens | Cache rows (e.g. `cf DYNAMIC, nginx MISS 120`) | From cache (nginx HIT / Cloudflare HIT) | Failed | Download time p50 / p95 | s3-proxy CPU total (peak) | Throttling | Proxy memory | Replicas / restarts | gateway / base | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 6 | | | | | | | | | | | | | |
| B (G1) | 10 | | | | | | | | | | | | | |
| C | 12 | | | | | | | | | | | | | |
| D | 80 | | | | | | | | | | | | | |
