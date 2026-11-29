# Load test context: <test name>

Fill this in before generating a test. Copy this folder to `tests/<test-name>/`, fill in every section, then run
`/new-loadtest tests/<test-name>/CONTEXT.md` in Claude Code.

Write "unknown" rather than guessing: the generator will ask, and unknown numbers must come from the team.
Filled-in examples: `tests/stl-presign-upload/CONTEXT.md` (an upload, writes data) and
`tests/order-list/CONTEXT.md` (a list page, read-only).

## 1. Goal

- **Question this test answers:** <e.g. "Can 6 patient drops of up to 160 STL files of 15 MB upload at the same time without failures?">
- **Why now:** <incident, release, new feature>
- **Ticket / PR:** <links>

## 2. Flow under test

- **Code to test (repo + branch, or PR):** <e.g. stackboard `feat/x-dev`, rata-dynamic `feat/x-dev`; or `dev`>
- **Already deployed to the test environment?** <yes / no: which part is not yet>
- **User action:** <what a real user does, step by step, in the app>
- **Where in the frontend (stackboard):** <page / component paths>
- **Where in the backend (rata-dynamic):** <resolvers / services>
- **Requests, in order:**

| Step | Method | Host / endpoint | Operation / path | Auth | Notes |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |

- **Anything the frontend changes before sending** (host rewrites, headers, file type): <…>
- **Kind of test:** <presigned file upload (`common/upload.py`) / Stackboard list page (`common/table.py`) / other>
- **Writes data?** <yes: what / no, read-only>

## 3. Load model

Source of each number: fill in the last column. Prefer the people who do the action, or data (logs, a sheet), over
estimates. Check what a number counts (per action, or summed per customer/order?).

| Item | Value | Source |
|---|---|---|
| People doing this at the same time (peak) | | |
| Actions per person at once (truly at once, or one after another?) | | |
| Size of one action: average / usual range / maximum (e.g. files per drop, rows, requests) | | |
| Parallel requests per action | | |
| Payload size (e.g. MB per file) | | |
| How often per day | | |
| Think time between actions | | |
| Repeat per user (once, or until stopped) | | |

- **One Locust user is:** <e.g. one patient's drop (a person with 3 drops at once = 3 users) / one person browsing>
- **Cases to run** (from the numbers above): <e.g. A. normal: 3 users × 25 files; B. busy: 6 users × 60 files;
  C. worst: 6 users × 160 files. Anything beyond real use only if the team agrees>

## 4. Environment and limits

- **Environment:** sandbox <change only if agreed>
- **Base host (Locust "Host"):** <e.g. https://gateway-sandbox-dynamic.rata.id>
- **Other hosts the test calls:** <e.g. proxy, storage>
- **Known limits:** <body size per request (sandbox proxy 30 MB), Cloudflare 100 MB, timeouts, rate limits, link
  expiry>
- **Auth:** <how to get a token, how long it lasts>

## 5. Test data and cleanup

- **Label / prefix for created data:** <resource key, name prefix>
- **What the test creates:** <rows, files, approx. volume per case>
- **How to clean up:** <who deletes it, and how: query / mutation / bucket prefix. Tests never delete their own
  data; it is listed on the dashboard's Test data tab and CSV for a person to delete>

## 6. Pass / fail

- **Pass when:** <e.g. 0 failed uploads, p95 per batch under X s, no pod restarts>
- **What to watch in Grafana:** <services and panels>

## 7. People

- **Runs the Locust VM:** SRE
- **Time slot agreed with:** <names>
- **Reviewer of the generated script:** <name>
