"""
What makes the STL presigned upload test STL: file type, resource key, file names and default sizes.
The flow itself (what one designer does) is in locustfile.py; the upload steps and the upload-* form fields are
shared with the other upload tests in common/upload.py.

This file starts with "_" so Locust doesn't load it as a test, and is named after the test folder so it can't clash
with another test's helper file (Python imports a module name only once).
"""

import uuid

STL_MIME_TYPE = "model/stl"
# Everything is uploaded under this resource key: files land in the bucket under "loadtest-presign/file/...", and
# the asset rows have this key. Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_presign|file_asset_id"

# Used when upload-file-mb / upload-files-per-batch are left at 0: one Design Export drop of 60 files of 16 MB.
DEFAULT_FILE_MB = 16.0
DEFAULT_FILES_PER_BATCH = 60

IDLE_SECONDS = 5


def stl_file_name(index, total):
    """A Design Export style name, starting with "loadtest-" so test files are easy to find."""
    return f"loadtest-{uuid.uuid4().hex[:8]}-stage_{index:02d}_of_{total - 1:02d}_upper.stl"
