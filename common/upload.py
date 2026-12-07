"""
Shared by the tests that upload files through presigned URLs (Stackboard's presign upload, any file type).

Import it from an upload test (`from common.upload import ...`). Importing it adds the upload fields
to the form once, however many upload tests import it. common/__init__.py doesn't import it, so the fields only
appear when an upload test is loaded.

  --upload-file-mb            size of each file in MB              0 = the test's default; at most 100
  --upload-files-per-batch    files in one drop                    0 = the test's default
  --upload-batches-per-user   drops per user, then it is done      0 = repeat until stopped
  --upload-parallel           files at the same time per user      at most 10
  --upload-wait-seconds       pause between two drops of one user
  --upload-proxy-endpoint     Linode assets proxy

Each test passes its own file kind (stl, pdf, png: real files built by common/files.py), MIME type, resource key
and defaults; this module does the three steps for one file:
  1. generatePresignedUploadUrl  (GraphQL, gateway)
  2. PUT the file                (Linode assets proxy -> bucket)
  3. createAssetFromKey          (GraphQL, gateway)
"""

import ipaddress
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from locust import events

from common import files, test_data
from common.http import failure_reason, gql_post
from common.start_checks import start_check

# (connect, no progress) in seconds. Without these a hung request waits forever and is never counted as a failure.
GRAPHQL_TIMEOUT = (10, 60)
UPLOAD_TIMEOUT = (10, 120)

# The most the size fields take. The file is built in memory at Start (about 5 times its size for a moment; the
# uploads then share it), so a typo like 1500 for 15 could use up the VM's memory and take the shared dashboard down. A bigger file couldn't pass anyway: Cloudflare rejects requests over 100 MB.
MAX_FILE_MB = 100
MAX_PARALLEL = 10
SANDBOX_PROXY = "https://proxy-sandbox-dynamic.rata.id"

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
def _upload_fields(parser):
    # Number defaults are written as floats where decimals make sense: the dashboard converts what you type with the
    # type of the default, so 0 would refuse "0.5".
    parser.add_argument("--upload-file-mb", type=float, default=0.0,
                        help="Upload tests, optional: size of each file in MB (0 = the test's default, see its README; at most "
                             f"{MAX_FILE_MB})")
    parser.add_argument("--upload-files-per-batch", type=int, default=0,
                        help="Upload tests, optional: files in one drop (0 = the test's default, see its README)")
    parser.add_argument("--upload-batches-per-user", type=int, default=1,
                        help="Upload tests, optional: drops each user uploads; then it is done (0 = repeat until stopped)")
    parser.add_argument("--upload-parallel", type=int, default=3,
                        help="Upload tests, optional: files uploaded at the same time per user (Stackboard uses 3; at most "
                             f"{MAX_PARALLEL})")
    parser.add_argument("--upload-wait-seconds", type=float, default=10.0,
                        help="Upload tests, optional: pause between two drops of the same user, in seconds")
    parser.add_argument("--upload-proxy-endpoint", type=str, default=SANDBOX_PROXY,
                        help="Upload tests, optional: Linode assets proxy; a *.linodeobjects.com upload link is sent "
                             "here, like the frontend does")


@start_check
def _upload_limits(start):
    """Start refuses an upload test whose file size or parallel uploads are over the limits above."""
    if not any(getattr(user_class, "file_kind", None) for user_class in start.user_classes):
        return None  # no upload test in this run (its hidden fields are still sent, but nothing reads them)
    size, parallel = start.number("upload_file_mb"), start.number("upload_parallel")
    if size is not None and size > MAX_FILE_MB:
        return (f"upload-file-mb is {size:g}: the most is {MAX_FILE_MB}. Cloudflare rejects bigger requests (the "
                "sandbox proxy already refuses over 30 MB), and files that big could use up the Locust VM's memory.")
    if parallel is not None and parallel > MAX_PARALLEL:
        return (f"upload-parallel is {parallel:g}: the most is {MAX_PARALLEL} (Stackboard uploads 3 at a time). "
                "More at once would measure the Locust VM's own network and CPU rather than the server.")
    return None


LOCAL_NAMES = {"localhost", "::1", "0.0.0.0", "host.docker.internal"}


def is_local(url):
    """True when a URL points at this machine (a fake server), e.g. http://127.0.0.1:8300."""
    try:
        name = (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return False
    if name in LOCAL_NAMES or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback  # 127.x.x.x, ::1
    except ValueError:
        return False  # a name, not an address


@start_check
def _same_place(start):
    """Start refuses Host and upload-proxy-endpoint pointing at different places: one at this machine, one not.

    That happened: Host on sandbox, the proxy still on the dry run's fake server (http://127.0.0.1:8300, the debug
    session's startup value). Steps 1 and 3 went to sandbox, every file to the fake server, which answers 200 to
    anything; sandbox then found no file, and step 3 failed for all of them.
    """
    if not any(getattr(user_class, "file_kind", None) for user_class in start.user_classes):
        return None
    host, proxy = start.text("host"), start.text("upload_proxy_endpoint")
    if not host or not proxy or is_local(host) == is_local(proxy):
        return None  # an empty Host is refused by its own check; an empty proxy means "straight to Linode"
    if is_local(proxy):
        return (f'upload-proxy-endpoint is "{proxy}", a fake server on this machine, but Host is "{host}": the files '
                "would go to the fake server and never reach storage. Use the real proxy "
                f"({SANDBOX_PROXY}), or both on the fake server.")
    return (f'Host is "{host}", a fake server on this machine, but upload-proxy-endpoint is "{proxy}": the files '
            "would go to the real proxy. Put both on the fake server, or both on sandbox.")


def upload_settings(opts, default_file_mb, default_files_per_batch):
    """The upload fields for one test, with 0 replaced by that test's defaults.

    The size and parallel limits are applied here too, for the runs Start doesn't check (an edited run, a headless
    run).
    """
    return SimpleNamespace(
        file_mb=min(opts.upload_file_mb if opts.upload_file_mb > 0 else default_file_mb, MAX_FILE_MB),
        files_per_batch=opts.upload_files_per_batch if opts.upload_files_per_batch > 0 else default_files_per_batch,
        batches_per_user=opts.upload_batches_per_user,
        parallel=max(1, min(opts.upload_parallel, MAX_PARALLEL)),
        wait_seconds=opts.upload_wait_seconds,
        proxy_endpoint=opts.upload_proxy_endpoint,
    )


def upload_file(client, auth, file_name, file_kind, mime_type, resource_key, size_mb, proxy_endpoint, test="",
                step_prefix=""):
    """Upload one file the way Stackboard does (3 steps). Returns the created asset ({id, name, size}), or None.

    `step_prefix` goes before the row names ("0." gives "0.1 generatePresignedUploadUrl", ...), for a test where
    the upload is a setup step before its own steps 1, 2, ...

    The file is a valid file of `file_kind` ("stl", "pdf", "png", "bin"; see common/files.py) of `size_mb`, with a
    unique id stamped in. Every file that reaches storage is listed on the dashboard's "Test data" tab
    (common/test_data.py), with its asset id, so someone can delete it later; `test` names the test there.

    Every step is a row in the results; a failed step is recorded there and stops this file.
    """
    # 1. Ask the backend for an upload link.
    presigned = gql_post(
        client, f"{step_prefix}1 generatePresignedUploadUrl", PRESIGN_MUTATION,
        {"input": {"resourceKey": resource_key, "fileName": file_name, "mimeType": mime_type}},
        "generatePresignedUploadUrl", auth, GRAPHQL_TIMEOUT,
    )
    if not presigned:
        return None

    # 2. PUT the file to that link, through the proxy like the frontend.
    #    Absolute URL, and no Authorization header: the link itself is the permission.
    url, route = upload_target(presigned["uploadUrl"], proxy_endpoint)
    with client.put(
        url,
        data=(body := files.file_body(file_kind, size_mb)),  # read in pieces: no copy of the file per upload
        headers={"Content-Type": mime_type},
        name=f"{step_prefix}2 PUT {route} ({size_mb:g} MB)",
        timeout=UPLOAD_TIMEOUT,
        catch_response=True,
    ) as res:
        if res.status_code != 200:
            res.failure(failure_reason(res))
            return None
        res.success()

    # 3. Tell the backend the file is there, so it records the asset.
    #    The file is in storage from here on, with or without its asset row, so it is listed for cleanup whatever
    #    happens next: also when Stop cuts this step off (the `finally` runs then too, with answered = False).
    asset, answered = None, False
    try:
        asset = gql_post(
            client, f"{step_prefix}3 createAssetFromKey", CREATE_ASSET_MUTATION,
            {"input": {"key": presigned["key"], "resourceKey": resource_key}},
            "createAssetFromKey", auth, GRAPHQL_TIMEOUT,
        )
        answered = True
    finally:
        test_data.record_upload(test, resource_key, presigned["key"], len(body), (asset or {}).get("id"),
                                answered=answered)
    return asset or None


@events.test_start.add_listener
def _build_files(environment, **_kwargs):
    """Build each file the ticked upload tests need, once, before any user starts (see common/files.py).

    An upload test's user class names them with `file_kind`, `default_file_mb` and `default_files_per_batch`.
    """
    for user_class in environment.user_classes:
        kind = getattr(user_class, "file_kind", None)
        if kind:
            settings = upload_settings(environment.parsed_options, user_class.default_file_mb,
                                       getattr(user_class, "default_files_per_batch", 1))
            files.prepare(kind, settings.file_mb)


@events.test_stop.add_listener
def _drop_files(**_kwargs):
    files.clear()  # the next run may use another size


def upload_target(upload_url, proxy_endpoint):
    """Where the file is PUT, and a label for the results row.

    Same rule as the frontend: a *.linodeobjects.com link goes to the proxy, with the same path and signed query.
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
    """One results row per drop: the time a user waits for all its files.

    In the real app a drop with any failed file is not handed on (e.g. to Design Export), so it counts as failed.
    """
    environment.events.request.fire(
        request_type="BATCH",
        name=f"batch of {total} files",
        response_time=(time.time() - started) * 1000,
        response_length=0,
        exception=RuntimeError(f"{failed} of {total} files failed") if failed else None,
        context={},
    )
