# Writing a load test

Rules for new tests in this repo. They come from mistakes found while reviewing the first test
(`tests/stl-presign-upload`), which is the reference to copy from.

New tests start from a filled-in `tests/<name>/CONTEXT.md` (form: `tests/_template/CONTEXT.md`) and are generated
with the `/new-loadtest` command (`.claude/skills/new-loadtest/SKILL.md`).

## Before writing

Collect these facts (the context form asks for them); most can't be read from the code:
- **Which flow, and how the app really does it.** Read the frontend (stackboard) and backend (rata-dynamic) code for
  the exact requests, headers and order. The test must take the same path as a browser, including any proxy or
  host rewrite the frontend does. The first draft of the reference test skipped the proxy because the frontend's
  rewrite was missing.
- **Realistic numbers:** how many users at once, how many requests or files each, file sizes. Ask the PM (user
  counts) and the team; don't guess.
- **Limits** that cap the test, e.g. proxy body size, Cloudflare (100 MB per request), upload link expiry.
- **Environment:** sandbox unless agreed otherwise.

## Script rules

1. **One folder per test** under `tests/<test-name>/` with `locustfile.py`, `README.md` and `results/`.
   - `locustfile.py` holds **only the flow**: the user class, its tasks and steps, in the order a user does them,
     so a reviewer reads what the test does without scrolling past plumbing.
   - What makes the test this test goes in `_config.py` next to it: its query, filters or tabs, file type,
     resource key, defaults, `FORM_FIELDS`, any fields of its own (`init_command_line_parser`) and small helpers
     only it uses. The locustfile loads it with `config = load_config(__file__)` (`common/config.py`) and uses
     `config.<NAME>`. Don't write `import _config`: every test has a `_config.py`, Locust loads all tests into one
     process, and Python would give every test the first one it loaded; `load_config` keeps them apart.
   - Code more than one test needs goes in `common/` instead (rule 14).
2. **No `host` on the user class.** The target is typed into the Host field of the start form, so one field decides
   where every test goes (a class host only shows up as a confusing second Host in the ⚙ settings). Put the
   value to type in the test's README (e.g. `https://gateway-sandbox-dynamic.rata.id`).
3. **Token in the form only.** Use the shared `--rata-token` field from `common/` (`from common import
   auth_headers, token, report_missing_token`); don't add a token field of your own. It is `is_secret`, has no
   default, and is never set through an env var or the Docker command. On the dashboard, Start refuses an empty or
   expired token (`common/auth.py`); still call `report_missing_token` when `token()` is empty, for runs without
   the dashboard (a dry run).
4. **Settings as custom parameters** (`include_in_web_ui` is the default for parser arguments added in
   `init_command_line_parser`). Write number defaults with the right type: a float setting needs a float default
   (`16.0`), otherwise the dashboard refuses decimals.
   The VM shows every test's fields on one form (Locust can't tie a field to a user class), so label them:
   - name: a short prefix from the test folder (e.g. `order-list` → `--order-…`), so one test's fields sit
     together on the form;
   - help text: starts with the test name and whether it must be filled in, e.g.
     `help="Order list, optional: rows per page ..."`. The dashboard shows it next to the field name. Give every
     field a working default so only Host, `rata-token` and `run-by` are required; say `required` only when there is none.
   - **Shared fields for one kind of test.** Tests that do the same kind of work share one set of fields and the
     code behind them in `common/`, instead of each adding its own copy. Today: every presigned file upload test
     uses `common/upload.py` (`upload-file-mb`, `upload-files-per-batch`, …, and `upload_file()` for the 3 steps).
     It passes its own file type, resource key and defaults; `0` in a size or count field means "this test's
     default" (`upload_settings(opts, DEFAULT_FILE_MB, DEFAULT_FILES_PER_BATCH)`). The files are real files of the
     test's `FILE_KIND` (`stl`, `pdf`, `png`, or `bin` for random bytes; `common/files.py`), built in memory once at
     Start and stamped with a unique id per upload; nothing is written to disk. Its user class sets `file_kind`,
     `default_file_mb` and `default_files_per_batch` so they're built before users start. Every test of a Stackboard list
     page (cursor paging, search box) subclasses `TableUser` from `common/table.py` (`table-rows`,
     `table-max-pages`, `table-search-terms`, …, and `show()` / `show_next_page()` / `show_search()`); it sets its
     query, result field, `orderBy` and default search texts, and writes its tasks (tabs, filters). Every test that
     opens (views or downloads) files through the proxy uses `common/download.py` (`download-files`,
     `download-opens-per-user`, `download-pause-seconds`, `open_file()` for the 2 steps, and `TestFiles` for the
     files uploaded once per run, one per user so users never share a signed link); its user class sets
     `opens_files = True`, and a test where only part of the users download (`tests/stl-proxy-mix`) also
     `download_share` (0.5 = half), so the limits count only those. Every download is listed on the dashboard's **Downloads** tab (`common/download_log.py`:
     URL without its signature, nginx's and Cloudflare's cache status, request ids, a fingerprint of the full URL). A new tab with its own
     rows, CSV and file uses `RecordList` (`common/record_list.py`), like the Test data, Downloads and Failed requests tabs. Every failed request of every test is
     listed on the **Failed requests** tab by itself (`common/failure_log.py`, from Locust's request event: time,
     seconds, URL without its query, status, `cf-ray`, response headers and body start, scrubbed of signatures and
     tokens); a test adds nothing for it. Share a field
     only when it means the same thing for every test that reads it.
   - **List the fields a test reads** in its config file (`FORM_FIELDS = ["table-"]` in `_config.py`), and set
     `form_fields = FORM_FIELDS` on its user class. Each entry is a field name or the start of one, in any spelling
     (`table-`, `table-rows`, `tableRows` as in the page's HTML). The dashboard then shows only those
     fields, plus `rata-token` and `run-by` on top, when the class is ticked (`common/dashboard.py`), in the order of
     the list (`["stl-case", "upload-proxy-endpoint", "upload-"]`: the case, the proxy, then the other upload fields).
     A field no test lists always shows.
   - **Cases in a dropdown.** When the README has a table of cases, list them in `_config.py` (`CASES`: users,
     ramp up, the test's fields, Run time) and add a `<prefix>-case` dropdown with `add_case_field`
     (`common/cases.py`); the user class sets `form_cases`. Choosing a case fills in the start form, and Start
     refuses a form changed afterwards. See `tests/stl-presign-upload`.
   - **Refuse a Start that can't work.** When a value can't work or would do harm (over a limit, a missing
     choice), refuse the Start with a reason instead of failing during the run: add a check with `@start_check`
     (`common/start_checks.py`) in the shared module the field belongs to, or in the test's `_config.py` for a
     field of its own. The form shows the reason. Don't add a `before_request` of your own. Today: Host filled in, exactly one
     user class, `run-by`, the token, `upload-file-mb` at most 100, `upload-parallel` at most 10, `download-files` at least the number of users that download and at most 40 (0 = one per user), `mix-start-gap-seconds` not negative, and Host and `upload-proxy-endpoint` both on a fake
     server on this machine or both not. Number fields
     are checked before yours: Start refuses text that isn't a number (`1,5` with a comma, an empty field), so a
     check can read them with `start.number()`.
5. **Bounded work per user.** Each user does a fixed amount (e.g. one batch), then sets `self.work_done = True`
   and stays idle (`TableUser` does that in `has_work()`). When every user is done, the run stops by itself
   (`common/autostop.py`). Don't end a finished user (`StopUser`): while ramping up and on every edit, Locust
   starts users until as many are alive as were asked for, so a replacement would do the work again. Never loop
   forever by default: a 10-minute run with an endless loop created many times the planned data in the reference
   test. Make repeating an explicit option.
6. **Timeouts on every request** (connect and read). A hung request must become a failure, not wait forever.
7. **Failure reasons that group well:** status code plus a short stable summary (error code or page title).
   Never include the URL (presigned URLs contain signatures) or per-request ids (they split the Failures table).
   For "no response" errors, report the error type and its cause.
8. **Mark failures correctly:** use `catch_response=True`; a GraphQL `200` with `errors`, or with a missing/null
   result, is a failure.
9. **Show setup problems on the results page**, e.g. a missing token, via a failed `SETUP` request event, not only
   in the log.
10. **Stop means stop:** kill work the user started (e.g. a gevent pool) in `on_stop`.
11. **Name rows by step** (`1 …`, `2 …`) so the results read in order. Add one summary row per user action
    (e.g. a batch) if that's what the user experiences; don't add a row per request that doubles the totals.
12. **Test data is labelled** with its own resource key / name prefix so it can be found and deleted. Tests never
    delete it themselves: they list it for a person to review and delete. Uploads are listed automatically
    (`common/upload.py` → `common/test_data.py`: the dashboard's **Test data** tab and CSV, with each file's asset id
    and storage key). A test that creates other data adds its own rows the same way. List a thing from the moment
    it exists on the target, also when the run is stopped right after (a `finally` around the next step, as
    `upload_file` does).
13. **Send credentials only where needed:** the token goes to the gateway, never to storage or a proxy.
14. **Works next to the other tests.** The VM loads every test at once (`locust -f tests/ --class-picker`, see
    `vm/README.md`), so:
    - only `locustfile.py` may be a plain name: any other `.py` file under `tests/` starts with `_`
      (`_dryrun_test.py`, `_config.py`), or Locust imports it as a test;
    - every test's config file is `_config.py`, loaded with `load_config(__file__)` (rule 1), never imported by
      name;
    - the user class is named after the test folder in PascalCase plus `User` (`stl-presign-upload` →
      `StlPresignUploadUser`): it is the name shown in the dashboard picker, and it stays unique;
    - custom parameter names don't clash with another test's: the test's prefix (rule 4) keeps them apart, and
      fields every test needs go in `common/` instead (Python imports it once, so it is added once). Locust fails
      at startup on a duplicate, and the VM then keeps the old version;
    - shared code lives in `common/` at the repo root (Locust docs, "How to structure your test code"). Locust is
      always started from the repo root (run-local, the dry run, the debugger and the VM), so `from common import
      ...` works; a dry run adds the repo root to `sys.path` itself;
    - what you add to `common/` (or `vm/`) comes with unit tests in `unit_tests/test_<module>.py` (pytest): the
      normal case, plus the cases a run can't reach cheaply (odd input, edge values, a file that can't be
      written). Unit tests are for shared code only: a test's own flow is checked by its dry run. They don't go
      under `tests/`, where Locust would load them as load tests;
    - no code at module level that does work (requests, file writes): importing the file must be harmless.

## README for each test

Copy the structure of `tests/stl-presign-upload/README.md`:
- what the test does and which requests it sends;
- before the test: a link to the root README's "Run a test on the VM" (sandbox free, token, start form, after the
  run; don't repeat those steps), then only what is specific to this test (its user class, a token from a
  particular account, data it leaves);
- dashboard settings table and the cases (users, ramp up, values, expected data volume);
- how to read each row, and a table of failures and their causes;
- what to watch in Grafana;
- local rehearsal;
- cleanup of test data;
- report template.

## Check before anyone runs it

1. **Dry run against a fake local server** (no real traffic), sized to the risk:
   - **Required** when the test writes anything (creates or changes records, uploads files) or sends large
     payloads: a mistake there leaves data behind or overloads a service. Add a `_dryrun_test.py` (copy the
     reference's `--serve` pattern) covering success, each failure type, timeouts, a missing token, Stop, and that
     the per-user limit holds.
   - **Optional** for read-only tests (only GET or read queries): steps 2 to 4 below are enough.

   Run it with `.\tools\dryrun.ps1 -Test <name>` (Windows) or `./tools/dryrun.sh <name>` (macOS/Linux): it runs
   inside the Locust image with networking off.
2. **Run every check** with `.\tools\check.ps1` (Windows) or `./tools/check.sh` (macOS/Linux), before every
   push: `master` goes live on the VM by itself. It runs the unit tests (`unit_tests/`, a few seconds; `check
   unit` runs only those), checks that all tests load together as on the VM, runs every dry run, and checks what
   `common/` adds to the dashboard (`tools/check_dashboard.py`) and the VM's supervisor (`tools/check_vm.py`),
   all with networking off. A change in `common/` or `vm/` comes with a unit test (rule 14), and with a case in
   those two checks when it changes what the dashboard or the supervisor does.
3. **Open the start form** (`.\run-local.ps1 -Test <name>` on Windows, `TEST=<name> ./run-local.sh` on
   macOS/Linux; both use the VM's Locust version) and check every setting appears.
4. **Rehearse locally** against sandbox with 1 user and small values.
5. **Review:** someone other than the author checks how much data the test creates and how hard it hits each
   service.
