"""
Code shared by the tests under tests/ (the pattern from the Locust docs, "How to structure your test code").

Import it from a locustfile with `from common import ...`. It works because Locust is always started from the
repo root (run-local, the dry run, the debugger and the VM all do this), and Locust adds the current directory to
the import path. This folder is outside tests/, so Locust never loads it as a test by itself.

Importing it adds the shared form fields once, however many tests import it:
  --rata-token   sandbox Stackboard token, typed into the form for each run (common/auth.py)
  --run-by       your name, shown on the dashboard's "Load test running" banner (common/run_status.py)
and what every run gets:
  - checks when Start is pressed (common/start_checks.py): one user class, run-by, a token that hasn't expired;
  - the run stops by itself when every user has finished its work (common/autostop.py);
  - the "Test data" tab and CSV with what the run created, for cleanup (common/test_data.py, on
    common/record_list.py; download tests add a "Downloads" tab the same way, common/download_log.py);
  - the "Failed requests" tab and CSV: every failed request with its time, duration, cf-ray, response headers and
    the start of its body, without signatures or tokens (common/failure_log.py).

File upload tests also import common.upload (the upload-* fields and the presigned upload steps), and list page
tests common.table (the table-* fields, paging and search), and tests that open files through the proxy
common.download (the download-* fields and the two steps of an open). They aren't imported here, so their fields only
appear when such a test is loaded.
"""

from common import autostop  # noqa: F401  (stops the run when every user has finished its work)
from common import cases  # noqa: F401  (the case dropdown that fills in the start form, for tests that have cases)
from common import dashboard  # noqa: F401  (adds the custom parameter filter; Start needs exactly one user class)
from common import failure_log  # noqa: F401  (adds the "Failed requests" tab: every failed request, with its headers)
from common import run_status  # noqa: F401  (adds the run-by field, the "Load test running" banner, Stop check)
from common import test_data  # noqa: F401  (adds the "Test data" tab and CSV to the dashboard)
from common.auth import auth_headers, report_missing_token, token
from common.http import failure_reason, gql_post, short_body

__all__ = ["auth_headers", "failure_reason", "gql_post", "report_missing_token", "short_body", "token"]
