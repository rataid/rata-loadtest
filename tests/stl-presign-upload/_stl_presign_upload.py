"""
Settings, requests and helpers for the STL presigned upload test.
The flow itself (what one designer does) is in locustfile.py.

This file starts with "_" so Locust doesn't load it as a test, and is named after the test folder so it can't clash
with another test's helper file (Python imports a module name only once).
"""

import os
import time
import uuid
from urllib.parse import urlsplit

from locust import events

STL_MIME_TYPE = "model/stl"
# Everything is uploaded under this resource key: files land in the bucket under "loadtest-presign/file/...", and
# the asset rows have this key. Nothing is deleted automatically.
RESOURCE_KEY = "loadtest_presign|file_asset_id"

# (connect, no progress) in seconds. Without these a hung request waits forever and is never counted as a failure.
GRAPHQL_TIMEOUT = (10, 60)
UPLOAD_TIMEOUT = (10, 120)
IDLE_SECONDS = 5

PRESIGN_MUTATION = """
mutation GeneratePresignedUploadUrl($input: GeneratePresignedUploadUrlInput!) {
  generatePresignedUploadUrl(input: $input) { uploadUrl key expiresIn }
}
"""

CREATE_ASSET_MUTATION = """
mutation CreateAsset($input: CreateAssetFromKeyInput!) {
  createAssetFromKey(input: $input) { id name size }
}
"""


@events.init_command_line_parser.add_listener
def _settings(parser):
    # The token field (--rata-token) comes from common/.
    # Number defaults are written as floats on purpose: the dashboard converts
    # what you type with the type of the default, so 16 would refuse "0.5".
    parser.add_argument("--file-mb", type=float, default=16.0,
                        help="Size of each uploaded file in MB")
    parser.add_argument("--files-per-batch", type=int, default=60,
                        help="Files in one batch (one Design Export drop)")
    parser.add_argument("--batches-per-user", type=int, default=1,
                        help="Batches each user uploads, then it stays idle (0 = repeat until stopped)")
    parser.add_argument("--parallel", type=int, default=3,
                        help="Files uploaded at the same time per user (Stackboard uses 3)")
    parser.add_argument("--wait-seconds", type=float, default=10.0,
                        help="Pause between two batches of the same user")
    parser.add_argument("--proxy-endpoint", type=str, default="https://proxy-sandbox-dynamic.rata.id",
                        help="Linode assets proxy. A *.linodeobjects.com upload link is sent here, like the frontend does")


def stl_file_name(index, total):
    """A Design Export style name, starting with "loadtest-" so test files are easy to find."""
    return f"loadtest-{uuid.uuid4().hex[:8]}-stage_{index:02d}_of_{total - 1:02d}_upper.stl"


# One random buffer per size, shared by all users (keeps memory low).
_payloads = {}


def payload(size_mb):
    size = max(0, int(size_mb * 1024 * 1024))
    if size not in _payloads:
        _payloads[size] = os.urandom(size)
    return _payloads[size]


def upload_target(upload_url, proxy_endpoint):
    """Where the file is PUT, and a label for the results row.

    Same rule as the frontend: a *.linodeobjects.com link goes to the proxy,
    with the same path and signed query.
    """
    parts = urlsplit(upload_url)
    is_linode = (parts.hostname or "").endswith(".linodeobjects.com")
    proxy = (proxy_endpoint or "").strip().rstrip("/")
    if is_linode and proxy:
        query = f"?{parts.query}" if parts.query else ""
        return f"{proxy}{parts.path}{query}", "proxy"
    if is_linode:
        return upload_url, "direct to Linode"
    return upload_url, "proxy"


def report_batch(environment, total, failed, started):
    """One results row per batch: the time a designer waits for one drop.

    In the real app a batch with any failed file is not handed to Design Export at all, so it counts as failed.
    """
    environment.events.request.fire(
        request_type="BATCH",
        name=f"batch of {total} files",
        response_time=(time.time() - started) * 1000,
        response_length=0,
        exception=RuntimeError(f"{failed} of {total} files failed") if failed else None,
        context={},
    )
