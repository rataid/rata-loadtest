# Load test context: STL view/download through the s3-proxy

Filled in from the interview on 2026-12-06 and the plan `ignore/laporan-loadtest/rencana-loadtest-ulang.md`
(run G1). The script and README in this folder are written from it.

## 1. Goal

- **Question this test answers:** How much CPU (and memory, network) does the s3-proxy use when 6, 10 or 12 people
  open STL files at the same time, each one file after another? Used to size the s3-proxy for prod (replicas, CPU
  per pod, HPA threshold).
- **Why now:** STL files are now served through the Linode assets proxy (s3-proxy); the earlier test results
  (1–4 Dec 2026) were measured with the wrong setting and are not used. This is run G1 of the new plan; run M1
  (upload + view together) will be a separate test, `stl-proxy-mix` (to be written).
- **Ticket / PR:** none (sizing). Plan: `rencana-loadtest-ulang.md`.

## 2. Flow under test

- **Code to test (repo + branch, or PR):** stackboard `dev`, rata-dynamic `dev`
- **Already deployed to the test environment?** Yes: the read path (`getSignedUrlByPath` → proxy host) is on `dev`.
  The upload path the test uses for its files (`generatePresignedUploadUrl`, `createAssetFromKey`) is on `dev`
  too; the proxy host rewrite for the *upload* link (`_toProxyUrl`) is only on `feat/stl-presign-upload-dev`, and
  `common/upload.py` already sends the PUT to the proxy itself, like the frontend.
- **User action:** a user opens a page with STL files and clicks the preview of one file (the label is only an
  icon); the STL loads in the 3D viewer. One file per click, one after another. "Download file" uses the same URL.
- **Where in the frontend (stackboard):** `src/components/preview/preview.tsx` (`Preview`, `PhotoView`),
  `src/components/preview/preview-file.tsx` (`.stl` → `PreviewStl`; download button `axios.get(asset.url)`),
  `src/components/preview/stl.tsx` (`react-stl-viewer` GETs `url`, no headers)
- **Where in the backend (rata-dynamic):** `apps/base/src/asset/asset.resolver.ts` (field `url` →
  `AssetService.getSignedUrl`), `apps/base/src/asset/asset.service.ts` (a path without `http` →
  `getSignedUrlByPath`), `apps/base/src/upload/upload.service.ts` (`getSignedUrlByPath`: S3 GET link valid 1 h,
  host replaced by `LINODE_ASSETS_PROXY_ENDPOINT`), `apps/base/src/upload/upload.resolver.ts` (`createAssetFromKey`
  stores the key as `url`)
- **Requests, in order:**

Once per run (setup, before any user downloads):

| Step | Method | Host / endpoint | Operation / path | Auth | Notes |
|---|---|---|---|---|---|
| 0 | POST / PUT / POST | gateway, proxy | presign upload of one STL (15 MB) per user, `common/upload.py` | Bearer token for gateway only | resource key `loadtest_download\|file_asset_id` |

Per user, 20 times one after another:

| Step | Method | Host / endpoint | Operation / path | Auth | Notes |
|---|---|---|---|---|---|
| 1 | POST | gateway `/graphql` | `asset(id) { id name ext size url }` | Bearer token | `url` is a fresh signed link on `proxy-sandbox-dynamic.rata.id` |
| 2 | GET | proxy (host from `url`) | path + signed query | none (the link is the permission) | full body (~15 MB), read in pieces and thrown away; byte count checked against `size` |

- **Anything the frontend changes before sending:** nothing; the backend already returns the proxy host.
  Difference from the browser: on the real page `url` comes inside the page's own query (with other assets), not
  from `asset(id)` per click. Signing happens in `base` without calling Linode, so step 1 is light either way.
- **Kind of test:** other (own flow), using `common/auth.py`, `common/http.py`, and `common/upload.py` for the
  setup files. The download step goes in `common/download.py`, to be shared with `stl-proxy-mix` (to be written).
- **Writes data?** Yes, a little: one STL file (15 MB) and its asset row per user, per run. Downloads write nothing (not to
  disk either).

## 3. Load model

| Item | Value | Source |
|---|---|---|
| People opening STL at the same time (peak) | 6, 10, 12 | Plan `rencana-loadtest-ulang.md` (G1 = 10); 6 and 10–12 from the requester. Real-use count: unknown (end users / PM) |
| Actions per person at once | 1 (one file per click, one after another) | Stackboard code (`Preview` / `PreviewStl`) |
| Size of one action | 1 file | Stackboard code |
| Files per user | 20, one after another | Plan G1 |
| Parallel requests per action | 1 | Stackboard code |
| Payload size | 15 MB per file | Same as the upload test (end users, Nov 2026) |
| How often per day | unknown (not needed: the test measures load at once) | |
| Think time between actions | 0 s (default; settable) so N users keep N downloads going at once | Agreed in the interview: the test measures proxy CPU per number of downloads at once |
| Repeat per user | once (20 files), then idle | Plan G1 |

- **One Locust user is:** one person opening STL previews one after another. N users = up to N downloads at once
  through the proxy.
- **Cases to run:** A: 6 users × 20 files (about 1.8 GB downloaded). B (= G1): 10 users × 20 (about 3 GB).
  C: 12 users × 20 (about 3.6 GB). All 15 MB, pause 0 s. Ramp up = users (all start together).

## 4. Environment and limits

- **Environment:** sandbox
- **Base host (Locust "Host"):** `https://gateway-sandbox-dynamic.rata.id`
- **Other hosts the test calls:** `https://proxy-sandbox-dynamic.rata.id` (s3-proxy, nginx → Linode bucket
  `assets-dynamic-dev`)
- **Known limits:** download links expire after 1 h (a fresh one per click); proxy body limit 30 MB applies to the
  setup upload only; Cloudflare 100 MB per request.
- **Cache:** Cloudflare caches the proxy's answers (cache rule for this host), keyed on the whole URL including the
  signature (measured 2026-12-06/07: the same signed URL twice → `cf-cache-status: HIT`; two different signed URLs
  for the same file → both reached Linode, different `x-amz-request-id`). A signed link has no random part (file,
  second, expiry: `getSignedUrlByPath`, AWS SDK v3), so two link requests for the same file in the same second get
  the same URL and the second is a HIT. Hence one file per user (`download-files` = user count; Start refuses fewer)
  and a user's link requests at least 1 s apart. Row 2 is split by both caches' answers as sent,
  `(cf <cf-cache-status>, nginx <X-Cache-Status>)` (nginx sends `X-Cache-Status` since 2026-12-09, SRE), as a
  safeguard: any HIT makes the run invalid. PUT is not cached.
- **Auth:** sandbox Stackboard → DevTools → `localStorage.getItem('rata.token')`; works for 1 day.

## 5. Test data and cleanup

- **Label / prefix for created data:** resource key `loadtest_download|file_asset_id` (bucket folder
  `loadtest-download/file/`); file names start with `loadtest-`
- **What the test creates:** one file (15 MB) and asset row per user, per run (`download-files` 0 = one per
  user): A 6 files (about 90 MB), B 10 (about 150 MB), C 12 (about 180 MB).
- **How to clean up:** listed on the dashboard's Test data tab and CSV; a person deletes the bucket objects under
  `loadtest-download/file/` and the asset rows with that resource key. The test never deletes them.

## 6. Pass / fail

- **Pass when:** no pass/fail threshold: the result is which resources rise, and how much, per case. Failures and
  download times are recorded as data.
- **What to watch in Grafana (rate 1 minute):** s3-proxy CPU per pod and total, CPU throttling, replicas, restarts,
  memory; gateway and base CPU/memory; node network.

## 7. People

- **Runs the Locust VM:** SRE
- **Reviewer of the generated script:** unknown (to fill)
