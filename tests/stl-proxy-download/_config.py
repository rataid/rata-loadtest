"""
What makes the STL proxy download test this test: the file it uploads to open (type, resource key, name), its
defaults and its cases. The flow itself (what one person does) is in locustfile.py; the open steps and the
download-* fields are shared in common/download.py, the one-time upload and the upload-file-mb /
upload-proxy-endpoint fields in common/upload.py.

This file starts with "_" so Locust doesn't load it as a test. The locustfile loads it with load_config(__file__)
(common/config.py), so every test can have its own _config.py.
"""

import uuid

from locust import events

from common.cases import add_case_field

TEST = "stl-proxy-download"  # its name on the Test data tab

# The file the users open: a real binary STL, built in memory at Start (common/files.py), uploaded once per run.
FILE_KIND = "stl"
STL_MIME_TYPE = "model/stl"
# Its own resource key, so its files are told apart from the upload test's: they land in the bucket under
# "loadtest-download/file/...", and the asset rows have this key. Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_download|file_asset_id"
DEFAULT_FILE_MB = 15.0  # upload-file-mb 0 = this; the size of a Design Export STL (end users, Nov 2026)

# The custom parameters this test reads, in the order the form shows them (common/dashboard.py). Of the upload
# fields only the size and the proxy: the others are about drops, which this test doesn't do.
FORM_FIELDS = ["stldl-case", "download-", "upload-file-mb", "upload-proxy-endpoint"]

IDLE_SECONDS = 5

# The README's cases (plan "rencana-loadtest-ulang.md", run G1 = B). Choosing one in the stldl-case dropdown fills
# these fields on the start form, and Start checks they still hold these values (common/cases.py). Run time is a
# cap with room to spare: C moves about 3.6 GB through the proxy.
# download-files is the user count: one file per user, so users never share a signed link (README, "Cloudflare
# cache").
_CASE = {"download-opens-per-user": 20, "download-pause-seconds": 0.0, "upload-file-mb": 15.0}
CASES = {
    "A 6 at once": {"user_count": 6, "spawn_rate": 6, "download-files": 6, **_CASE, "run_time": "15m",
                    "profile": "stldl-caseA-{date}"},
    "B 10 at once": {"user_count": 10, "spawn_rate": 10, "download-files": 10, **_CASE, "run_time": "20m",
                     "profile": "stldl-caseB-{date}"},
    "C 12 at once": {"user_count": 12, "spawn_rate": 12, "download-files": 12, **_CASE, "run_time": "20m",
                     "profile": "stldl-caseC-{date}"},
    # The download half of the mixed test's case E (40 at once) doubled, with no uploads next to it: 80 users is
    # also the most download-files allows (common/download.py, MAX_FILES). 40 opens per user instead of 20, so the
    # downloads last well over 5 minutes (Grafana's CPU panels average over 5): 3,200 opens, about 47 GB through the
    # proxy; 80 files (about 1.2 GB) stay in the bucket.
    "D 80 at once": {"user_count": 80, "spawn_rate": 80, "download-files": 80,
                     **{**_CASE, "download-opens-per-user": 40}, "run_time": "60m",
                     "profile": "stldl-caseD-{date}"},
}


@events.init_command_line_parser.add_listener
def _case_field(parser):
    add_case_field(parser, "stldl-case", CASES,
                   "STL download, optional: a case from the README; fills in users, ramp up, the download fields, "
                   "Run time and Profile (custom = type them yourself)")


def stl_file_name(index):
    """A name starting with "loadtest-" so test files are easy to find."""
    return f"loadtest-{uuid.uuid4().hex[:8]}-download_{index:02d}.stl"
