# Load test context: STL presigned upload

Filled-in example of `tests/_template/CONTEXT.md`. The script and README in this folder were written from it.

## 1. Goal

- **Question this test answers:** Can designers upload Design Export STL batches (about 25, up to 160 files of 15 MB, up to 6 at once) at the same time
  through presigned URLs and the Linode assets proxy, without failures, and without load on `base`?
- **Why now:** batches of 60 × 16 MB through the API (`base`) returned 502. STL uploads were moved to presigned URLs.
- **Ticket / PR:** stackboard #770 (frontend), rata-dynamic #965 (backend)

## 2. Flow under test

- **Code to test (repo + branch, or PR):** stackboard `feat/stl-presign-upload-dev` (#770), rata-dynamic
  `feat/stl-presign-upload-dev` (#965), base `dev`
- **Already deployed to the test environment?** Not yet when the test was written: sandbox still returned the raw
  Linode upload link (backend PR not merged), so the test sends `*.linodeobjects.com` links to the proxy itself,
  like the frontend does.
- **User action:** Aligner → Design → Rt. Export → drop 60 STL files on Design Export. Files upload 3 at a time.
  When all succeed, the files are attached to the design export.
- **Where in the frontend (stackboard):** `src/components/presign-url-upload/presign-upload.ts` (`presignUpload`,
  `presignUploadQueue`), `src/components/presign-url-upload/upload-presigned-url.ts` (the PUT),
  `src/components/upload-v2/components/queue.tsx` (Design Export queue)
- **Where in the backend (rata-dynamic):** `apps/base/src/upload/upload.resolver.ts`
  (`generatePresignedUploadUrl`, `createAssetFromKey`), `apps/base/src/upload/upload.service.ts`
- **Requests, in order (per file):**

| Step | Method | Host / endpoint | Operation / path | Auth | Notes |
|---|---|---|---|---|---|
| 1 | POST | gateway `/graphql` | `generatePresignedUploadUrl` (resourceKey, fileName, mimeType `model/stl`) | Bearer token | returns `uploadUrl`, `key`, `expiresIn` (300 s) |
| 2 | PUT | proxy (`proxy-sandbox-dynamic.rata.id`) | path + signed query from `uploadUrl` | none (the link is the permission) | body = file, `Content-Type: model/stl` |
| 3 | POST | gateway `/graphql` | `createAssetFromKey` (key, resourceKey) | Bearer token | returns the asset |

- **Anything the frontend changes before sending:** if `uploadUrl` is a `*.linodeobjects.com` address, the frontend
  swaps the host for the proxy (`VITE_LINODE_ASSETS_PROXY_ENDPOINT`), keeping path and query. Content-Type is always
  `model/stl` for STL.

## 3. Load model

| Item | Value | Source |
|---|---|---|
| Users at the same time (peak) | 1–2 people doing Rt. Export, each with up to 3 patients uploading at once: 3–6 Locust users (1 user = 1 patient's drop) | End users, Nov 2026 (Mbak Elita, Mbak Helvira) |
| Actions per user | 1 batch of about 25 files (average); new aligners usually 11–42, refinements 6–8, retainers 1–2; up to 160 | Mbak Elita's sheet "Monitor Number of Set (Not Include OC)", files uploaded per upload |
| Parallel requests per user | 3 | Stackboard code (`PRESIGN_CONCURRENCY`) |
| Payload size | 15 MB per file | Mbak Elita |
| Think time between actions | 10 s between batches (only matters with more than 1 batch) | Kin |
| Repeat per user | once | Real use: one drop per patient |
| Per day | about 50 patients per person (about 30–35 Dynamic, 15–20 manufacture); same upload for both | Mbak Helvira; Stackboard code (one resource key) |

- **Cases to run:** A: 3 users × 25 files (normal). B: 6 users × 60 files (busy). C: 6 users × 160 files (worst).
  All 15 MB. Earlier estimate (20 users, 60 × 16 MB) replaced by the end users' numbers above.

## 4. Environment and limits

- **Environment:** sandbox
- **Base host (Locust "Host"):** `https://gateway-sandbox-dynamic.rata.id`
- **Other hosts the test calls:** `https://proxy-sandbox-dynamic.rata.id` (Linode assets proxy → bucket
  `assets-dynamic-dev`, region `sg-sin-1`)
- **Known limits:** proxy body size 30 MB per request (`413` above); Cloudflare rejects requests over 100 MB;
  upload links expire after 300 s (checked when the upload starts).
- **Auth:** sandbox Stackboard → DevTools → `localStorage.getItem('rata.token')`. It expires; get a fresh one per run.

## 5. Test data and cleanup

- **Label / prefix for created data:** resource key `loadtest_presign|file_asset_id`; file names start with
  `loadtest-`
- **What the test creates:** one bucket object and one asset row per file. A: about 1.1 GB, B: about 5.3 GB,
  C: about 14 GB.
- **How to clean up:** bucket folder `load-test/` in `assets-dynamic-dev` (the `upload-destination` field; earlier
  runs `loadtest-presign/file/`); asset rows with resource key `loadtest_presign|file_asset_id`. Listed on the
  dashboard's Test data tab and CSV for a person to delete.

## 6. Pass / fail

- **Pass when:** 0 failed uploads and 0 failed batches in every case; time per batch steady as users increase;
  no `base` restarts.
- **What to watch in Grafana:** proxy (CPU, memory, network in, 5xx/413), `base` (CPU, memory, restarts),
  `gateway` (latency), database (connections).

## 7. People

- **Runs the Locust VM:** SRE
- **Time slot agreed with:** Kin (Irsyad)
- **Reviewer of the generated script:** <to fill>
