---
name: new-loadtest
description: Create a Locust load test in the rata-loadtest repo. Interviews the user about what to test (or reads a filled-in tests/<name>/CONTEXT.md), writes CONTEXT.md, then generates locustfile.py, _config.py, README.md and (for tests that write data) _dryrun_test.py, and checks them. Use when someone asks to create, generate or write a new load test.
---

# Create a load test

Two ways to start:
- `/new-loadtest` with no argument: **interview** the user, write `tests/<name>/CONTEXT.md` from the answers, then
  generate. This is the normal way.
- `/new-loadtest tests/<name>/CONTEXT.md`: the form is already filled in. Skip to step 3 (and still ask about
  anything missing).

## 0. Read first

Before writing anything, read:
- `CLAUDE.md`: the rules. Every generated file must follow them.
- `common/`: what is already shared, so the new test reuses it instead of copying it:
  - `auth.py` (the `rata-token` field, `auth_headers()`, `report_missing_token()`; Start refuses an empty or
    expired token), `http.py` (`gql_post()`, `failure_reason()`);
  - `config.py` (`load_config(__file__)` for the test's `_config.py`);
  - `upload.py` + `files.py` (presigned file uploads, the `upload-*` fields, real STL/PDF/PNG/bin files);
  - `table.py` (Stackboard list pages, `TableUser`, the `table-*` fields);
  - `download.py` (opening/downloading files through the proxy: `open_file()`, `TestFiles` uploaded once per run,
    the `download-*` fields; reference `tests/stl-proxy-download/`);
  - `test_data.py` (the dashboard's **Test data** tab: data the test created, listed for a person to delete);
  - `dashboard.py` (shows only the ticked class's fields; Start needs exactly one ticked class);
  - `run_status.py` (the required `run-by` field, the "Load test running" bar, a confirm before Stop);
  - `start_checks.py` (`@start_check`: refuse a Start with a reason, e.g. a value over its limit; number fields
    are already checked to hold numbers);
  - `autostop.py` (the run stops by itself once every user has set `work_done`).
- The reference test closest to the new one:
  - **writes data / uploads files:** `tests/stl-presign-upload/` (`CONTEXT.md`, `_config.py`, `locustfile.py`,
    `README.md`, `_dryrun_test.py`);
  - **reads a list page (read-only):** `tests/order-list/` (`CONTEXT.md`, `_config.py`, `locustfile.py`,
    `README.md`, the `.graphql` file).

## 1. Interview

Ask in short rounds, a few questions at a time, in the user's language. Use plain words; offer examples and a
suggested default where the team has one. Don't ask what you can find in the code yourself.

**Round 1: where the change is, what and why**
- Which repo(s) and branch(es) hold the code to test? A PR link also works. One per repo involved, e.g.
  `stackboard feat/stl-presign-upload-dev` and `rata-dynamic feat/stl-presign-upload-dev`. If there is no branch
  (testing existing behavior), use `dev`.
- In one sentence, which user action should be load tested? (A branch can touch several flows; this picks one.)
- What question should the test answer, and why now (incident, release, new feature)?

Then **find the flow in the code** before asking more. The repos are next to this one in the workspace
(`../stackboard`, `../rata-dynamic`); if one is missing, ask for its path.
- Read the branch **without switching the user's checkout** (they may have local work there):
  `git -C ../<repo> fetch origin <branch>`, then `git -C ../<repo> diff origin/<base>...origin/<branch>` to see what
  changed, and `git -C ../<repo> show origin/<branch>:<path>` to read files on that branch. The base is usually
  `dev` (ask if unsure). Never run checkout, switch, reset, stash or pull in those repos.
- If `git fetch` fails (no access), ask the user to fetch it themselves or to paste the relevant files.
- From the branch, locate the page/component of that user action and the requests it sends: order, operation names,
  inputs, the fields read from each answer, headers and content types, host rewrites or parallel limits in the
  frontend, which requests need the token, and any value that differs per case (e.g. a resource key, a tab).
- Note anything the branch changes that is not yet on the environment under test (e.g. a backend change not yet
  deployed to sandbox), because the test must work against what is actually deployed.
- Decide which **kind** of test it is, and say so:
  - a presigned file upload → `common/upload.py` (the test adds only its file kind, MIME type, resource key, file
    names and defaults);
  - a Stackboard list page with cursor paging / search → `TableUser` from `common/table.py` (the test adds its
    query, result field, `orderBy`, tabs or filters, and default search texts);
  - anything else → its own flow, still using `common/auth.py` and `common/http.py`. If it is a kind more tests will
    share, suggest adding it to `common/` (CLAUDE.md rule 4, "Shared fields").
- Show the user the request list you found and ask them to confirm it is the flow they mean.

**Round 2: load numbers**, each with a source
- Who really does this action? Prefer the people who do it (end users) or data (logs, a sheet, the database) over
  estimates. Ask the user to ask them if needed, and offer the questions to send.
- **How many at the same time at peak**, and is it truly at once or one after another? (E.g. "3 patients at once"
  can mean 3 tabs uploading together, or a queue.)
- **How much per action**: the average, the usual range and the maximum (files, rows, payload size). Check what a
  number counts: a sheet that sums per customer or per order is not the same as per action.
- How often per day, and does a user repeat it? Any pause between actions?
- Decide what **one Locust user** stands for (one person, one drop, one open page), and write it down: it turns the
  numbers above into user counts.
- Suggest cases from those numbers, small to large: **A. normal** (average size, usual concurrency), **B. busy**
  (peak concurrency, larger size), **C. worst** (peak concurrency, maximum size). Anything beyond real use (to find
  the breaking point) is an extra step the team agrees to. The cases go into `_config.py` as `CASES`, with a
  `<prefix>-case` dropdown on the start form (CLAUDE.md rule 4, "Cases in a dropdown").
If a number is unknown, write "unknown" and who could answer (the PM or the users). Don't make numbers up.

**Round 3: environment, data and pass/fail**
- Environment: sandbox, unless they explicitly want another (then confirm with them twice and note who agreed).
- Known limits: body size (the sandbox proxy takes 30 MB per request), Cloudflare (100 MB per request), rate
  limits, timeouts, link expiry.
- What data the test creates, and the label/prefix to use so it can be found (suggest one, e.g. a `loadtest_…`
  resource key or a `loadtest-` name prefix). Tests never delete it: it is listed on the dashboard's Test data tab
  for a person to delete (CLAUDE.md rule 12). Estimate the volume per case.
- What counts as a pass, and which services to watch in Grafana.
- Who reviews the script.

## 2. Write CONTEXT.md and confirm

- Pick a folder name (kebab-case, e.g. `customer-file-upload`) and confirm it. The user class will be its
  PascalCase name plus `User` (`customer-file-upload` → `CustomerFileUploadUser`); the field prefix is a short
  form of it (CLAUDE.md rules 4 and 14).
- Write `tests/<name>/CONTEXT.md` with the same sections as `tests/_template/CONTEXT.md`, filled from the answers
  and the code.
- Show a short summary: the requests per user action, what one Locust user is, the cases with their load and data
  volume, the test-data label, and anything still "unknown".
- Ask: "Generate the test from this?" Wait for a yes. If numbers are still unknown, the user may still go ahead;
  note them as assumptions.

## 3. Check the context against the code

If the context came as an argument, read it and the code as in step 1. Stop and ask when:
- a field is "unknown", empty, or still `<…>`;
- a number has no source;
- the context and the code disagree (the code wins, but confirm);
- the environment is not sandbox;
- the estimated data volume is large: state it per case and confirm.

## 4. Write the test

In `tests/<name>/`, following `CLAUDE.md` and the reference:

**`_config.py`**: what makes this test this test (CLAUDE.md rule 1):
- the queries (or a `.graphql` file it reads), filters, tabs, resource key, file kind and MIME type, file name
  pattern with the agreed prefix, the test's defaults, small helpers only it uses;
- `FORM_FIELDS`: the field names or prefixes the test reads (e.g. `["upload-"]`, `["table-"]`, `["custfile-"]`);
- fields of its own (`init_command_line_parser`), only if the shared ones don't cover it: named with the test
  prefix, help text starting with the test name and "optional"/"required", typed defaults (`16.0` for a float),
  every field with a working default; and a `@start_check` (`common/start_checks.py`) for a value of its own that
  can't work or would do harm, so Start refuses it with a reason;
- a docstring saying what is in it and that the locustfile loads it with `load_config(__file__)`.

**`locustfile.py`**: only the flow, readable top to bottom:
- `config = load_config(__file__)`; never `import _config`;
- one user class named after the folder, with `form_fields = config.FORM_FIELDS`, no `host`;
- for an upload test: `file_kind`, `default_file_mb`, `default_files_per_batch` on the class (the files are built at
  Start), `upload_settings()` in `on_start`, `upload_file(..., test="<name>")` per file, `report_batch()` per drop,
  a gevent pool killed in `on_stop`;
- for a list page: subclass `TableUser`, set `query`, `field`, `order_by`, `default_search_terms`, and write the
  tasks with `show()`, `show_next_page()`, `show_search()`; distinct task names, weights with `@task(n)`;
- otherwise: `gql_post()` with timeouts, `catch_response=True` and `failure_reason()` for other requests;
- the token from `common` (`token()`, `auth_headers()`); a missing token reported with `report_missing_token()`;
- bounded work per user: when it is done, the user sets `self.work_done = True` and stays idle (`TableUser` does
  this itself; never `StopUser`, see CLAUDE.md rule 5), so the run stops by itself when every user is done;
- rows named by step (`1 …`, `2 …`), no URLs or ids in failure reasons;
- data it creates other than uploads listed on the Test data tab (`common/test_data.py`; add a `record_…`
  function there in the same style as `record_upload` if needed). Never delete it.

**`README.md`**: same sections as the reference closest to it:
- what the test does and the requests (a table of rows);
- before the test: link to the root README's "Run a test on the VM" (sandbox free, token, `run-by`, start form,
  Run time / Profile, after the run) instead of repeating it, then only what is specific to this test (its user
  class, a token from a particular account, the data it leaves);
- start form: users and ramp up per case, a suitable **Run time** cap, and the settings table of the test's own
  fields with defaults (shared fields: say which ones the test reads);
- the cases, with where the numbers come from and the data volume per case;
- how to read each row, and a table of failures and their causes;
- what to watch in Grafana; local rehearsal; after the test (the Test data tab and CSV, how to delete each kind of
  row, how to find leftovers by label) or "nothing to clean up" for a read-only test; report template.

**`_dryrun_test.py`**: **only when the test writes data or sends large payloads** (CLAUDE.md, "Check before
anyone runs it"): a fake server for every host the test calls (same `--serve` pattern as the reference), and
scenarios for: success, each failure type of each step, a hang (timeout), connection refused, missing token, the
per-user limit, the run stopping by itself when every user is done, Stop, and that the created data is listed on
the Test data tab (also when Stop cuts in right after it was created). For an upload test also check the files
(kind, size, unique per upload). For a read-only test, skip it and say so in the report; offer to add one if
the user wants it.

**`CONTEXT.md`** (from step 2) and **`results/.gitkeep`**.

If the test needs something every test of its kind will need, put it in `common/` and update `CLAUDE.md` rule 4,
instead of keeping it in the test. What you add there comes with unit tests in `unit_tests/test_<module>.py`
(CLAUDE.md rule 14); the test's own flow doesn't get unit tests, its dry run checks it. Don't change shared code's
behavior for the other tests without saying so.

## 5. Check

Use the script version for the user's system: `.ps1` on Windows (PowerShell), `.sh` on macOS/Linux (bash). On
Windows Git Bash, prefix `docker` commands with `MSYS_NO_PATHCONV=1` so paths aren't rewritten.

1. If the test has a `_dryrun_test.py`: `.\tools\dryrun.ps1 -Test <name>` or `./tools/dryrun.sh <name>` (runs
   inside the Locust image with no network). Fix the test, not the checks, until all pass. If a check itself is
   wrong, say why before changing it. Also run the other tests' dry runs if you changed anything in `common/`.
2. **Everything together**: `.\tools\check.ps1` or `./tools/check.sh`. It runs the unit tests of the shared code
   (`unit_tests/`), checks that every test loads next to the others as on the VM (the new one included, no
   duplicate field error), runs every dry run, and checks the dashboard add-ons and the VM's supervisor. All of it
   must pass. If you changed anything in `common/`, add unit tests for it, and a case in
   `tools/check_dashboard.py` when it changes what the dashboard does.
3. **Start form**: start the dashboard as on the VM (`-f tests --class-picker`, e.g. `docker run -d --rm --name
   rata-locust-check -p 18089:8089 -v "<repo>:/r" -w /r locustio/locust:<VM version> -f tests --class-picker`),
   and confirm:
   - every setting of the test appears under Custom parameters;
   - with only the new class ticked, only its fields, `rata-token` and `run-by` show (open the page in a browser, or ask the
     user to);
   - a read-only test against a fake local server, if quick to set up: 0 failures with a few users.
   Then `docker stop rata-locust-check`. If Docker isn't running, ask the user to start it.
4. Never run the test against sandbox or any real host. The user rehearses with their own token.

## 6. Report

Tell the user:
- what the test does, per step, and which code it is based on (repo, branch, files);
- what one Locust user stands for, and each case with its load and data volume;
- assumptions made, and answers still missing (with who can answer);
- the check results (dry run, `tools/check`, start form);
- that a person must review the script before it goes to the Locust VM, and what to look at first (data volume,
  hosts it calls, the per-user limit);
- next steps: local rehearsal (`.\run-local.ps1 -Test <name>` or `TEST=<name> ./run-local.sh`; 1 user, small
  values, own token), then merge to `master`: the Locust VM picks it up by itself (`vm/README.md`).

Do not commit or push unless asked.
