"""
Shared by the tests that upload files through presigned URLs (Stackboard's presign upload, any file type).

Import it from an upload test (`from common.upload import ...`). Importing it adds the upload fields
to the form once, however many upload tests import it. common/__init__.py doesn't import it, so the fields only
appear when an upload test is loaded.

  --upload-file-mb            size of each file in MB              0 = the test's default
  --upload-files-per-batch    files in one drop                    0 = the test's default
  --upload-batches-per-user   drops per user, then idle            0 = repeat until stopped
  --upload-parallel           files at the same time per user
  --upload-wait-seconds       pause between two drops of one user
  --upload-proxy-endpoint     Linode assets proxy
  --upload-destination        bucket folder for the files            empty = the backend's folder from the resource key

Each test passes its own file kind (stl, pdf, png: real files built by common/files.py), MIME type, resource key
and defaults; this module does the three steps for one file:
  1. generatePresignedUploadUrl  (GraphQL, gateway)
  2. PUT the file                (Linode assets proxy -> bucket)
  3. createAssetFromKey          (GraphQL, gateway)
"""

import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from locust import events

from common import files, test_data
from common.http import failure_reason, gql_post

# (connect, no progress) in seconds. Without these a hung request waits forever and is never counted as a failure.
GRAPHQL_TIMEOUT = (10, 60)
UPLOAD_TIMEOUT = (10, 120)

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
                        help="Upload tests, optional: size of each file in MB (0 = the test's default, see its README)")
    parser.add_argument("--upload-files-per-batch", type=int, default=0,
                        help="Upload tests, optional: files in one drop (0 = the test's default, see its README)")
    parser.add_argument("--upload-batches-per-user", type=int, default=1,
                        help="Upload tests, optional: drops each user uploads, then it stays idle (0 = repeat until stopped)")
    parser.add_argument("--upload-parallel", type=int, default=3,
                        help="Upload tests, optional: files uploaded at the same time per user (Stackboard uses 3)")
    parser.add_argument("--upload-wait-seconds", type=float, default=10.0,
                        help="Upload tests, optional: pause between two drops of the same user, in seconds")
    parser.add_argument("--upload-proxy-endpoint", type=str, default="https://proxy-sandbox-dynamic.rata.id",
                        help="Upload tests, optional: Linode assets proxy; a *.linodeobjects.com upload link is sent "
                             "here, like the frontend does")
    parser.add_argument("--upload-destination", type=str, default="load-test",
                        help="Upload tests, optional: bucket folder for the test files "
                             "(<folder>/<random>/<uuid>/<file name>); empty = the folder the backend makes from the "
                             "test's resource key")


def upload_settings(opts, default_file_mb, default_files_per_batch):
    """The upload fields for one test, with 0 replaced by that test's defaults."""
    return SimpleNamespace(
        file_mb=opts.upload_file_mb if opts.upload_file_mb > 0 else default_file_mb,
        files_per_batch=opts.upload_files_per_batch if opts.upload_files_per_batch > 0 else default_files_per_batch,
        batches_per_user=opts.upload_batches_per_user,
        parallel=max(1, opts.upload_parallel),
        wait_seconds=opts.upload_wait_seconds,
        proxy_endpoint=opts.upload_proxy_endpoint,
        destination=(getattr(opts, "upload_destination", "") or "").strip().strip("/"),
    )


def upload_file(client, auth, file_name, file_kind, mime_type, resource_key, size_mb, proxy_endpoint, test="",
                destination=""):
    """Upload one file the way Stackboard does (3 steps). Returns True when its asset was created.

    The file is a valid file of `file_kind` ("stl", "pdf", "png", "bin"; see common/files.py) of `size_mb`, with a
    unique id stamped in. Every file that reaches storage is listed on the dashboard's "Test data" tab
    (common/test_data.py), with its asset id, so someone can delete it later; `test` names the test there.

    `destination` (the upload-destination field) is the bucket folder: the backend puts the file at
    <destination>/<random>/<uuid>/<file name>, so test files stay apart from real ones. Stackboard doesn't send it;
    it only changes the path, not the work. Empty: not sent, and the backend uses the folder from the resource key.

    Every step is a row in the results; a failed step is recorded there and stops this file.
    """
    # 1. Ask the backend for an upload link (in the destination folder, when one is set).
    upload_input = {"resourceKey": resource_key, "fileName": file_name, "mimeType": mime_type}
    if destination:
        upload_input["destination"] = destination
    presigned = gql_post(
        client, "1 generatePresignedUploadUrl", PRESIGN_MUTATION,
        {"input": upload_input},
        "generatePresignedUploadUrl", auth, GRAPHQL_TIMEOUT,
    )
    if not presigned:
        return False

    # 2. PUT the file to that link, through the proxy like the frontend.
    #    Absolute URL, and no Authorization header: the link itself is the permission.
    url, route = upload_target(presigned["uploadUrl"], proxy_endpoint)
    with client.put(
        url,
        data=(body := files.file_bytes(file_kind, size_mb)),
        headers={"Content-Type": mime_type},
        name=f"2 PUT {route} ({size_mb:g} MB)",
        timeout=UPLOAD_TIMEOUT,
        catch_response=True,
    ) as res:
        if res.status_code != 200:
            res.failure(failure_reason(res))
            return False
        res.success()

    # 3. Tell the backend the file is there, so it records the asset.
    asset = gql_post(
        client, "3 createAssetFromKey", CREATE_ASSET_MUTATION,
        {"input": {"key": presigned["key"], "resourceKey": resource_key}},
        "createAssetFromKey", auth, GRAPHQL_TIMEOUT,
    )
    # The file is in storage now, with or without its asset row: list it for cleanup.
    test_data.record_upload(test, resource_key, presigned["key"], len(body), (asset or {}).get("id"))
    return bool(asset)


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
