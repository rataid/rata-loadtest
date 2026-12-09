"""
What makes the mixed STL upload and download test this test: the half-and-half split of the users, the file both
halves use (type, resource key, names), its defaults and its cases. The flow itself (what an uploading and a
downloading user does) is in locustfile.py; the upload steps and upload-* fields are shared in common/upload.py,
the open steps and download-* fields in common/download.py.

This file starts with "_" so Locust doesn't load it as a test. The locustfile loads it with load_config(__file__)
(common/config.py), so every test can have its own _config.py.
"""

import uuid

from locust import events

from common.cases import add_case_field
from common.start_checks import start_check

TEST = "stl-proxy-mix"  # its name on the Test data and Downloads tabs
USER_CLASS = "StlProxyMixUser"

# Both halves use a real binary STL, built in memory at Start (common/files.py): the uploading users send it, and
# the files the downloading users open are uploaded once per run (rows D0.x).
FILE_KIND = "stl"
STL_MIME_TYPE = "model/stl"
# One resource key for everything this test leaves: files land in the bucket under "loadtest-mix/file/...", and the
# asset rows have this key. Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_mix|file_asset_id"
DEFAULT_FILE_MB = 15.0  # upload-file-mb 0 = this; a Design Export STL (end users, Nov 2026)
DEFAULT_FILES_PER_BATCH = 60  # upload-files-per-batch 0 = this; as in the upload test's capacity cases D and E

# Half the users upload, half download: users 1, 3, 5, ... upload and 2, 4, 6, ... download (an odd count has one
# more uploading user). common/download.py reads DOWNLOAD_SHARE to check download-files against the users that
# download.
DOWNLOAD_SHARE = 0.5

# The custom parameters this test reads, in the order the form shows them (common/dashboard.py).
FORM_FIELDS = ["mix-case", "mix-start-gap", "upload-proxy-endpoint", "upload-", "download-"]

IDLE_SECONDS = 5

# After the files to open are uploaded, every user waits this long before the main load (mix-start-gap-seconds), so
# the setup's bump on Grafana is over first: 5 minutes, as Grafana's CPU panels average over 5 minutes.
DEFAULT_START_GAP_SECONDS = 300.0
GAP_ROW = "D0.4 wait before the main load"

# The README's cases. Choosing one in the mix-case dropdown fills these fields on the start form, and Start checks
# they still hold these values (common/cases.py). Every user count is even: half upload (3 files at once each, as
# Stackboard), half download (one file at a time). The downloading users keep opening files until every uploading
# user is done (download-opens-per-user 0), so both kinds run together for the whole run.
# A is what each test passed alone (upload 18 at once, 2026-12-02; download 12 at once, 2026-12-07); B is the plan's
# M1 (rencana-loadtest-ulang.md); C has the upload test's failing case E as its upload half.
_CASE = {"upload-file-mb": 15.0, "upload-files-per-batch": 60, "upload-batches-per-user": 1, "upload-parallel": 3,
         "download-files": 0, "download-opens-per-user": 0, "download-pause-seconds": 0.0,
         "mix-start-gap-seconds": DEFAULT_START_GAP_SECONDS}
CASES = {
    "A 18 up + 6 down": {"user_count": 12, "spawn_rate": 12, **_CASE, "run_time": "30m",
                         "profile": "mix-caseA-{date}"},
    "B 30 up + 10 down": {"user_count": 20, "spawn_rate": 20, **_CASE, "run_time": "40m",
                          "profile": "mix-caseB-{date}"},
    "C 36 up + 12 down": {"user_count": 24, "spawn_rate": 24, **_CASE, "run_time": "40m",
                          "profile": "mix-caseC-{date}"},
    # About 80 files moving at once (the 86 visitors of the busiest hour, as if all at the same moment).
    "D 60 up + 20 down": {"user_count": 40, "spawn_rate": 40, **_CASE, "run_time": "60m",
                          "profile": "mix-caseD-{date}"},
    # Twice D, for the headroom above the busiest hour. 40 downloading users is the most download-files allows
    # (common/download.py, MAX_FILES). 30 files per uploading user instead of 60: the batch still lasts minutes
    # with 120 at once, and the run leaves half the data (1,240 files, about 18 GB).
    "E 120 up + 40 down": {"user_count": 80, "spawn_rate": 80, **{**_CASE, "upload-files-per-batch": 30},
                           "run_time": "60m", "profile": "mix-caseE-{date}"},
}


@events.init_command_line_parser.add_listener
def _case_field(parser):
    add_case_field(parser, "mix-case", CASES,
                   "STL upload + download, optional: a case from the README; fills in users, ramp up, the upload "
                   "and download fields, Run time and Profile (custom = type them yourself)")


@events.init_command_line_parser.add_listener
def _gap_field(parser):
    parser.add_argument("--mix-start-gap-seconds", type=float, default=DEFAULT_START_GAP_SECONDS,
                        help="STL upload + download, optional: seconds every user waits after the files to open are "
                             "uploaded, before the main load starts (row D0.4), so Grafana shows the setup apart; "
                             "0 = no wait")


def start_gap_seconds(opts):
    return max(0.0, float(getattr(opts, "mix_start_gap_seconds", DEFAULT_START_GAP_SECONDS) or 0.0))


@start_check
def _gap_not_negative(start):
    if USER_CLASS not in [c.__name__ for c in start.user_classes]:
        return None
    gap = start.number("mix_start_gap_seconds")
    if gap is not None and gap < 0:
        return f"mix-start-gap-seconds is {gap:g}: use 0 (no wait) or more."
    return None


@start_check
def _two_users_at_least(start):
    """With one user nobody downloads: the test would be the upload test."""
    if USER_CLASS not in [c.__name__ for c in start.user_classes]:
        return None
    users = start.number("user_count")
    if users is not None and users < 2:
        return (f"Number of users is {users:g}: this test needs at least 2 (half upload, half download). Use an "
                "even number.")
    return None


class Roles:
    """Gives each user its part in turn: the 1st, 3rd, ... "upload", the 2nd, 4th, ... "download". Also tracks how
    many uploading users are done, so the downloading ones know when to stop. A new run starts over (test_start)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.joined = 0
        self.uploads_done = 0

    def join(self):
        self.joined += 1
        return "upload" if self.joined % 2 == 1 else "download"

    def upload_finished(self):
        self.uploads_done += 1

    def uploads_over(self, user_count):
        """True once every uploading user of a run of `user_count` users is done."""
        uploading = (user_count or 0) - int((user_count or 0) * DOWNLOAD_SHARE)
        return self.uploads_done >= uploading


roles = Roles()


@events.test_start.add_listener
def _new_run(**_kwargs):
    roles.reset()


def stl_file_name(part, index, total=0):
    """A name starting with "loadtest-" so test files are easy to find; `part` is "upload" or "download"."""
    if part == "upload":
        return f"loadtest-{uuid.uuid4().hex[:8]}-mix_stage_{index:02d}_of_{max(total - 1, 0):02d}_upper.stl"
    return f"loadtest-{uuid.uuid4().hex[:8]}-mix_download_{index:02d}.stl"
