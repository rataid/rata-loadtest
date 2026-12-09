# Load test context: stl-proxy-mix

Filled in from the meeting of 2026-12-07 and the results of the upload and download tests.

## 1. Goal

- **Question this test answers:** How much CPU does the s3-proxy need, and does it fail, when STL uploads and
  downloads go through it at the same time (the way production will use it after the move from AWS to Linode)?
- **Why now:** cost reduction: files move from AWS S3 to Linode, so every upload and download goes through the
  s3-proxy. The meeting of 2026-12-07 asked for the proxy's size from real traffic, and for a mixed upload +
  download test. Until now upload and download were only tested separately.
- **Ticket / PR:** sprint 156, load test proxy capacity.

## 2. Flow under test

- **Code to test (repo + branch, or PR):** stackboard `dev`, rata-dynamic `dev` (what sandbox runs). Same flows as
  `tests/stl-presign-upload` and `tests/stl-proxy-download`; nothing new in the app.
- **Already deployed to the test environment?** yes.
- **User action:** two kinds of people at the same time:
  - a designer drops a batch of STL files on Design Export (Stackboard uploads 3 at a time);
  - a person clicks STL previews, one file after another.
- **Where in the frontend (stackboard):** `src/components/presign-url-upload/presign-upload.ts` (upload),
  `src/components/preview` (open).
- **Where in the backend (rata-dynamic):** `apps/base/src/upload/upload.service.ts` (`generatePresignedUploadUrl`,
  `createAssetFromKey`, `getSignedUrlByPath`), `asset.resolver.ts` (`asset { url }`).
- **Requests, in order:**
  - uploading user, per file: `generatePresignedUploadUrl` → `PUT` through the proxy → `createAssetFromKey`;
  - downloading user, per open: `asset(id) { url }` → `GET` the signed link through the proxy.
- **Anything the frontend changes before sending:** a `*.linodeobjects.com` upload link is sent to the proxy host
  (same path and query). Downloads: none, the backend already returns the proxy host.
- **Kind of test:** both: presigned file upload (`common/upload.py`) and opening files (`common/download.py`).
- **Writes data?** yes: STL files in the bucket and asset rows.

## 3. Load model

- **Split:** half the users upload, half download (asked for 2026-12-08: 50/50). Users 1, 3, 5, ... upload; 2, 4,
  6, ... download.
- **One Locust user is:** an uploading user is one patient's drop (3 files at once, like the upload test); a
  downloading user is one person opening files one after another (like the download test).
- **Real traffic (Umami, busiest hour on 19 Nov 2026; Yoanes, "Estimasi penggunaan Proxy Sandbox"):** visitors per
  hour on the pages that upload or show files: `/process/patient-photo` 42, `/process/rontgen` 29,
  `/process/before-after-photo` 6, aligner imprint 3, Rt. Export confirm 2–3, customer files 2–4: about 86 in
  that hour. These are visitors per hour, not at the same moment. Most of them are photo and x-ray pages (images),
  not STL.
- **Cases to run** (uploads at once = uploading users × 3):

  | Case | Users | Uploads at once | Downloads at once | Why |
  |---|---|---|---|---|
  | A | 12 | 18 | 6 | what each test passed alone (upload 18, download 12) |
  | B | 20 | 30 | 10 | the plan's M1 (`rencana-loadtest-ulang.md`) |
  | C | 24 | 36 | 12 | upload half = upload case E, which failed alone |
  | D | 40 | 60 | 20 | about 80 files at once: the busiest hour's 86 visitors as if all at once (upper bound) |
  | E | 80 | 120 | 40 | twice D: headroom (30 files per uploading user) |

  Each uploading user uploads one batch of 60 files of 15 MB (E: 30); the downloading users open files until every
  uploading user is done. Before both halves start, the files to open are uploaded 3 at a time, then every user
  waits 5 minutes (`mix-start-gap-seconds`), so Grafana's 5-minute average shows the setup apart from the main load.
  Case D on 2026-12-09 ran before this wait: the files to open went up one by one (about 4 minutes) while the
  uploads already ran, so the downloads only overlapped their last ~20 s.

## 4. Environment and limits

- **Environment:** sandbox.
- **Base host (Locust "Host"):** https://gateway-sandbox-dynamic.rata.id
- **Other hosts the test calls:** `https://proxy-sandbox-dynamic.rata.id` (Cloudflare → s3-proxy → Linode bucket
  `assets-dynamic-dev`).
- **Known limits:** proxy upload body size (30 MB measured; SRE changed a setting to "310 MB" on 2026-12-07, which
  one is still to confirm), Cloudflare 100 MB per request, upload link 5 minutes, download link 1 hour. nginx
  `proxy_cache` on GET 200: key with the signature, 10 minutes, `max_size` 2 GB; a full cache disk made
  downloads fail on 2026-12-07.
- **Auth:** sandbox Stackboard → DevTools → `localStorage.getItem('rata.token')`; works for 1 day.

## 5. Test data and cleanup

- **Label / prefix for created data:** resource key `loadtest_mix|file_asset_id`, bucket prefix `loadtest-mix/`,
  file names start with `loadtest-`.
- **What the test creates:** per case, uploading users × 60 files (E: 30) + one file per downloading user, 15 MB each:
  A 366 files (about 5.4 GB), B 610 (about 8.9 GB), C 732 (about 10.7 GB), D 1,220 (about 17.9 GB), E 1,240 (about 18.2 GB).
- **How to clean up:** by a person, from the Test data tab / CSV (`deleteAssets` with the asset ids). The test never
  deletes anything.

## 6. Pass / fail

- **Pass when:** failures ≤ 0.1%, no s3-proxy restart, downloads: distinct request ids = downloads (none from the
  cache), CPU throttling only briefly.
- **What to watch in Grafana:** s3-proxy CPU per pod and in total (1-minute rate), CPU throttling, replicas and
  restarts, memory, cache disk usage; `base` and `gateway` CPU.

## 7. People

- **Runs the Locust VM:** the tester deploys the branch to the VM (`dev` as of 2026-12-08).
- **Reviewer of the generated script:** to be named.
