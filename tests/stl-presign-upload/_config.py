"""
What makes the STL presigned upload test STL: file type, resource key, file names and default sizes.
The flow itself (what one designer does) is in locustfile.py; the upload steps and the upload-* form fields are
shared with the other upload tests in common/upload.py.

This file starts with "_" so Locust doesn't load it as a test. The locustfile loads it with load_config(__file__)
(common/config.py), so every test can have its own _config.py.
"""

import uuid

# A real binary STL (a mesh that opens in a 3D viewer), built in memory at Start (common/files.py).
FILE_KIND = "stl"
STL_MIME_TYPE = "model/stl"
# The asset rows get this resource key, so they can be found in the database. The files go to the bucket folder in
# the upload-destination field (default "load-test/..."); with that field empty, the backend uses this key's folder,
# "loadtest-presign/file/...". Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_presign|file_asset_id"

# The custom parameters this test reads. With StlPresignUploadUser ticked, the dashboard shows only these (and
# rata-token); a prefix covers every field starting with it (see common/dashboard.py).
FORM_FIELDS = ["upload-"]  # every upload-* field; single fields also work: "upload-file-mb" or "uploadFileMb"

# Used when upload-file-mb / upload-files-per-batch are left at 0: a normal Design Export drop, 25 files of 15 MB
# (end users, Nov 2026: about 25 files per upload on average, up to 160; about 15 MB per file). See the README cases.
DEFAULT_FILE_MB = 15.0
DEFAULT_FILES_PER_BATCH = 25

IDLE_SECONDS = 5


def stl_file_name(index, total):
    """A Design Export style name, starting with "loadtest-" so test files are easy to find."""
    return f"loadtest-{uuid.uuid4().hex[:8]}-stage_{index:02d}_of_{total - 1:02d}_upper.stl"
