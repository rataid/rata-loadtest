"""
What makes the STL presigned upload test STL: file type, resource key, file names and default sizes.
The flow itself (what one designer does) is in locustfile.py; the upload steps and the upload-* form fields are
shared with the other upload tests in common/upload.py.

This file starts with "_" so Locust doesn't load it as a test. The locustfile loads it with load_config(__file__)
(common/config.py), so every test can have its own _config.py.
"""

import uuid

from locust import events

from common.cases import add_case_field

# A real binary STL (a mesh that opens in a 3D viewer), built in memory at Start (common/files.py).
FILE_KIND = "stl"
STL_MIME_TYPE = "model/stl"
# Everything is uploaded under this resource key: files land in the bucket under "loadtest-presign/file/...", and
# the asset rows have this key. Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_presign|file_asset_id"

# The custom parameters this test reads, in the order the form shows them. With StlPresignUploadUser ticked, the
# dashboard shows only these (after rata-token and run-by); a prefix covers every field starting with it, a field
# listed earlier goes first (see common/dashboard.py).
FORM_FIELDS = ["stl-case", "upload-proxy-endpoint", "upload-"]

# Used when upload-file-mb / upload-files-per-batch are left at 0: a normal Design Export drop, 25 files of 15 MB
# (end users, Nov 2026: about 25 files per upload on average, up to 160; about 15 MB per file). See the README cases.
DEFAULT_FILE_MB = 15.0
DEFAULT_FILES_PER_BATCH = 25

IDLE_SECONDS = 5

# The README's cases. Choosing one in the stl-case dropdown fills these fields on the start form, and Start checks
# they still hold these values (common/cases.py). Run time is a cap with room to spare (about 11 MB/s in total was
# measured in case A on 2026-11-30: B takes about 8 minutes, C about 22).
_CASE = {"upload-file-mb": 15.0, "upload-batches-per-user": 1, "upload-parallel": 3}
CASES = {
    "A normal": {"user_count": 3, "spawn_rate": 3, "upload-files-per-batch": 25, **_CASE, "run_time": "15m",
                 "profile": "stl-caseA-{date}"},
    "B busy": {"user_count": 6, "spawn_rate": 6, "upload-files-per-batch": 60, **_CASE, "run_time": "20m",
               "profile": "stl-caseB-{date}"},
    "C worst": {"user_count": 6, "spawn_rate": 6, "upload-files-per-batch": 160, **_CASE, "run_time": "40m",
                "profile": "stl-caseC-{date}"},
    # Capacity runs (Dec 2026): more uploads at the same time than B, to measure the proxy's CPU per upload at once.
    # E is about the worst case of the Aligner imprint form (8 people in the busiest hour, up to 4 STL each).
    "D 30 at once": {"user_count": 10, "spawn_rate": 10, "upload-files-per-batch": 60, **_CASE, "run_time": "30m",
                     "profile": "stl-caseD-{date}"},
    "E 36 at once": {"user_count": 12, "spawn_rate": 12, "upload-files-per-batch": 60, **_CASE, "run_time": "30m",
                     "profile": "stl-caseE-{date}"},
    # 80 uploading users (240 uploads at once): twice the upload half of the mixed test's case E (40 users, 120 at
    # once), with no downloads next to it. 30 files per user as there, so the run leaves 2,400 files, about 35 GB.
    "F 240 at once": {"user_count": 80, "spawn_rate": 80, "upload-files-per-batch": 30, **_CASE, "run_time": "60m",
                      "profile": "stl-caseF-{date}"},
}


@events.init_command_line_parser.add_listener
def _case_field(parser):
    add_case_field(parser, "stl-case", CASES,
                   "STL upload, optional: a case from the README; fills in users, ramp up, the upload fields, Run "
                   "time and Profile (custom = type them yourself)")


def stl_file_name(index, total):
    """A Design Export style name, starting with "loadtest-" so test files are easy to find."""
    return f"loadtest-{uuid.uuid4().hex[:8]}-stage_{index:02d}_of_{total - 1:02d}_upper.stl"
