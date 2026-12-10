"""
Shared by the tests that open (view or download) files through the Linode assets proxy, the way Stackboard's
preview does: ask the gateway for the asset's `url` (a fresh signed link on the proxy), then GET the whole file.

Import it from such a test (`from common.download import ...`). Importing it adds the download fields to the form
once, however many tests import it. common/__init__.py doesn't import it, so the fields only appear when such a test
is loaded.

  --download-files            files uploaded once per run, one per user               0 = one per user; at most MAX_FILES
  --download-opens-per-user   files each user opens, one after another; then done     0 = repeat until stopped
  --download-pause-seconds    pause between two opens of one user

Per open (`open_file`):
  1. asset(id) { url size }      (GraphQL, gateway, with the token)
  2. GET url                     (proxy -> bucket, no token: the link is the permission)
The body is read in pieces and thrown away: nothing is kept in memory or written to disk. Its byte count is checked
against the asset's size, so a cut-off download is a failure.

The files to open are uploaded once per run, by the first user that asks (`TestFiles`); the other users wait for it.
Each user then gets a file of its own (`TestFiles.assign`) and opens only that one.

Cache: on sandbox the proxy (nginx) keeps a cache of the files it sent (proxy_cache, GET 200 only; SRE,
2026-12-07). Its key is the whole URL, signature included (it was the path only until 2026-12-07, which served any
signature from the cache: changed after this test found it). A signed link has no random part: it depends on the
file, the second it was signed in and its expiry (getSignedUrlByPath, AWS SDK v3). So two requests for the same
file's link in the same second get the same URL, and the second download comes from the cache, not from Linode.
Hence:
  - one file per user (download-files 0, or at least the number of users that download; Start refuses fewer), so
    users never share a link;
  - a user asks for its next link at least LINK_SPACING_SECONDS after the previous one was answered (`LinkClock`);
    a 15 MB download takes longer anyway, this only waits after a fast one (a small rehearsal file).
Step 2's row is split by both caches' answers: "(cf DYNAMIC, nginx MISS)", ... (`row_label`):
  - nginx, the proxy's own cache: `X-Cache-Status` ($upstream_cache_status, on since 2026-12-09). MISS (also
    EXPIRED, BYPASS, ...) means the file came from Linode; HIT means the proxy answered from its cache disk and
    Linode never saw the request.
  - Cloudflare, in front of the proxy: `cf-cache-status`. Almost always DYNAMIC (not cached). A HIT (or STALE,
    UPDATING, REVALIDATED) means the proxy didn't send that file, so the run's proxy CPU is not valid.
"none" means the header is missing (or there was no answer). A download from nginx's cache also repeats the stored
x-amz-request-id: the Downloads tab counts distinct request ids, which must equal the downloads
(common/download_log.py).
"""

import math
import re
import time
from types import SimpleNamespace

import gevent
from gevent.event import Event
from locust import events

from common import download_log
from common.http import error_kinds, failure_reason, gql_post
from common.start_checks import start_check

GRAPHQL_TIMEOUT = (10, 60)
# (connect, no progress) in seconds: the read timeout counts from the last piece received, so a slow but moving
# download is fine and a stalled one fails.
DOWNLOAD_TIMEOUT = (10, 60)
CHUNK_BYTES = 1024 * 1024
# Each one is a 15 MB file left in the bucket per run (80 = about 1.2 GB), so also the most users of a download run.
# 80 since the download test's case D (80 at once, 2026-12-10); it was 40.
MAX_FILES = 80
CACHE_HEADER = "cf-cache-status"  # Cloudflare's cache
PROXY_CACHE_HEADER = "x-cache-status"  # nginx's cache on the proxy ($upstream_cache_status)
# The backend signs links to the second: two links for the same file at least this far apart always differ.
LINK_SPACING_SECONDS = 1.0

ASSET_QUERY = """
query Asset($id: Cuid!) {
  asset(id: $id) { id name ext size url }
}
"""


@events.init_command_line_parser.add_listener
def _download_fields(parser):
    parser.add_argument("--download-files", type=int, default=0,
                        help="Download tests, optional: files uploaded once at Start, one per user (0 = as many as "
                             f"users; at most {MAX_FILES}, never fewer than users: two users on one file can get the "
                             "same signed link in the same second, which the proxy's cache then answers)")
    parser.add_argument("--download-opens-per-user", type=int, default=20,
                        help="Download tests, optional: files each user opens, one after another; then it is done "
                             "(0 = repeat until stopped)")
    # Float default: the dashboard converts what you type with the type of the default, so 0 would refuse "0.5".
    parser.add_argument("--download-pause-seconds", type=float, default=0.0,
                        help="Download tests, optional: pause between two opens of the same user, in seconds")


def opens_files(user_classes):
    """True when one of these user classes is a download test (it sets `opens_files = True`)."""
    return any(getattr(user_class, "opens_files", False) for user_class in user_classes)


@start_check
def _download_limits(start):
    """Start refuses download settings that can't work: fewer files than users, too many, negative values."""
    if not opens_files(start.user_classes):
        return None  # hidden fields are still sent, but nothing reads them
    files, all_users = start.number("download_files"), start.number("user_count")
    users = download_users(start.user_classes, all_users)
    who = "" if users is None else (
        f"{users:g} users" if users == all_users else f"{users:g} users that download (of {all_users:g})")
    if files is not None and files < 0:
        return f"download-files is {files:g}: use 0 (one file per user) or more."
    if files is not None and files > MAX_FILES:
        return (f"download-files is {files:g}: the most is {MAX_FILES}. Every file stays in the bucket after the "
                "run.")
    if files == 0 and users is not None and users > MAX_FILES:
        return (f"download-files 0 means one file per user, and {who} is more than {MAX_FILES} files. "
                f"Use at most {MAX_FILES} users that download.")
    if files and users is not None and files < users:
        return (f"download-files is {files:g}, fewer than the {who}: users sharing a file can get the "
                "same signed link in the same second, and the proxy's cache answers the second one (Linode never "
                "sees it). Use 0 (one file per user) or at least the number of users that download.")
    opens = start.number("download_opens_per_user")
    if opens is not None and opens < 0:
        return f"download-opens-per-user is {opens:g}: use 0 (repeat until stopped) or more."
    pause = start.number("download_pause_seconds")
    if pause is not None and pause < 0:
        return f"download-pause-seconds is {pause:g}: it can't be below 0."
    return None


def download_users(user_classes, users):
    """How many of `users` download: all of them, or the share a mixed test's class gives (`download_share`, e.g.
    0.5 = every second user), rounded down. None when the user count isn't known."""
    if users is None:
        return None
    share = min((getattr(c, "download_share", 1.0) for c in user_classes if getattr(c, "opens_files", False)),
                default=1.0)
    return float(math.floor(users * share)) if share < 1 else users


def download_settings(opts):
    """The download fields, kept within their limits also for runs Start doesn't check (headless, edited)."""
    return SimpleNamespace(
        files=max(0, min(opts.download_files, MAX_FILES)),  # 0 = one per user (files_to_upload)
        opens_per_user=max(0, opts.download_opens_per_user),
        pause_seconds=max(0.0, opts.download_pause_seconds),
    )


def files_to_upload(files, user_count):
    """How many files to upload: `files` (download-files), or one per user when it is 0; 1 to MAX_FILES."""
    return max(1, min(files or (user_count or 1), MAX_FILES))


class LinkClock:
    """Keeps one user's link requests apart: `wait()` before asking for a link, `mark()` once it is answered.

    The backend signs to the second, so a request sent LINK_SPACING_SECONDS after the previous answer is signed in
    a later second, and its link differs from the previous one even for the same file.
    """

    def __init__(self):
        self.answered_at = None

    def wait(self):
        if self.answered_at is not None:
            left = self.answered_at + LINK_SPACING_SECONDS - time.monotonic()
            if left > 0:
                gevent.sleep(left)

    def mark(self):
        self.answered_at = time.monotonic()


def size_label(size_kb):
    """The asset's size (KB, as the backend stores it) as a short MB label for a row name: 15360 -> "15"."""
    mb = (size_kb or 0) / 1024
    return f"{round(mb, 1):g}"


def same_size(received, size_kb):
    """True when `received` bytes match the asset's size, which the backend stores in whole KB, rounded up."""
    if size_kb is None:
        return True  # nothing to compare with
    return math.ceil(received / 1024) == size_kb


def cache_status(headers, header=CACHE_HEADER):
    """A cache's answer, for a row name: the value of `header` as sent ("HIT", "MISS", "DYNAMIC", "EXPIRED",
    "BYPASS", ...), "none" without the header (or without an answer at all). `header` is Cloudflare's by default;
    PROXY_CACHE_HEADER for nginx's.

    Both caches answer with a small, fixed set of words, so the rows still group well. A value that isn't one word of
    letters is "unexpected", so an odd header can't split the table. Only the status: never the Age or anything else
    that changes per request.
    """
    value = ""
    for key, text in (headers or {}).items():
        if key.lower() == header:
            value = (text or "").strip().upper()
            break
    if not value:
        return "none"
    return value if re.fullmatch(r"[A-Z]{1,20}", value) else "unexpected"


def row_label(cloudflare, nginx):
    """What step 2's row name ends with: both caches' answers, Cloudflare's first, as the request passes them."""
    return f"(cf {cloudflare}, nginx {nginx})"


def download(client, url, name, size_kb=None, timeout=None, chunk_bytes=CHUNK_BYTES, log=None):
    """GET the whole file at `url` and throw it away. Returns the bytes received, or None after recording a failure.

    The row is `name` plus both caches' answers: "2 GET proxy 15 MB (cf DYNAMIC, nginx MISS)", ... Its time
    is until the last byte, not until the headers; its length is the bytes received. A failure names the status and
    a short summary, never the URL (it holds a signature).

    Every download, also a failed one or one Stop cut off, is listed on the Downloads tab (common/download_log.py),
    with `log` ({test, user, asset}) and without the URL's signature.
    """
    started = time.perf_counter()
    received = 0
    timeout = timeout or DOWNLOAD_TIMEOUT
    # "stopped" unless it ends
    outcome = {"status": 0, "headers": None, "cache": "none", "proxy_cache": "none", "result": "stopped"}

    def fail(res, reason):
        res.failure(reason)
        outcome["result"] = reason

    try:
        with client.get(url, name=name, timeout=timeout, stream=True, catch_response=True) as res:
            # The headers are here (or there was no answer at all: "none"); the row is reported when the block ends.
            headers = getattr(res, "headers", None)
            outcome.update(status=res.status_code, headers=headers, cache=cache_status(headers),
                           proxy_cache=cache_status(headers, PROXY_CACHE_HEADER))
            res.request_meta["name"] = f"{name} {row_label(outcome['cache'], outcome['proxy_cache'])}"
            try:
                if res.status_code != 200:
                    return fail(res, failure_reason(res))
                try:
                    for piece in res.iter_content(chunk_size=chunk_bytes):
                        received += len(piece)
                except Exception as error:  # noqa: BLE001  (cut off mid-body: timeout, reset, short body)
                    return fail(res, f"cut off after {received // (1024 * 1024)} MB: {error_kinds(error)}")
                finally:
                    res.request_meta["response_time"] = (time.perf_counter() - started) * 1000
                    res.request_meta["response_length"] = received
                expected = res.headers.get("Content-Length")
                if expected is not None and expected.isdigit() and int(expected) != received:
                    return fail(res, "incomplete download (fewer bytes than Content-Length)")
                if not same_size(received, size_kb):
                    return fail(res, "size differs from the asset's size")
                res.success()
                outcome["result"] = "ok"
                return received
            finally:
                if getattr(res, "raw", None) is not None:  # no raw when there was no answer at all
                    res.close()  # give the connection back; Stop may cut the read off
    finally:
        download_log.record_download(url, outcome["headers"], outcome["status"], outcome["cache"], received,
                                     time.perf_counter() - started, outcome["result"],
                                     proxy_cache=outcome["proxy_cache"], **(log or {}))


def open_file(client, auth, asset_id, clock, step=1, test="", user="", step_prefix=""):
    """Open one file like Stackboard's preview: its signed link (row `step`), then the file (row `step + 1`).

    `step_prefix` goes before the row names ("D" gives "D1 asset url", "D2 GET proxy ..."), for a test that also
    has rows of another kind (a mixed upload and download test).

    `clock` is the user's LinkClock: it keeps two of its link requests a second apart. `test` and `user` name the
    download on the Downloads tab. True when the whole file arrived.
    """
    # The backend answers url null when it can't sign the link (asset.resolver.ts): then there is nothing to open,
    # so step 1 counts as failed.
    clock.wait()
    try:
        asset = gql_post(client, f"{step_prefix}{step} asset url", ASSET_QUERY, {"id": asset_id}, "asset", auth,
                         GRAPHQL_TIMEOUT, require=("url",))
    finally:
        clock.mark()
    if not asset:
        return False
    return download(client, asset["url"], f"{step_prefix}{step + 1} GET proxy {size_label(asset.get('size'))} MB",
                    size_kb=asset.get("size"), log={"test": test, "user": user, "asset": asset_id}) is not None


class TestFiles:
    """The files a download test opens: uploaded once per run, by the first user that asks.

    `get(upload)` returns the asset ids. The first caller runs `upload()` (a function returning a list of asset
    ids); the others wait until it has finished, also when it failed or was stopped (they then get what it got,
    maybe nothing). `assign()` then gives a user its own file: call it once per user and keep the answer (the
    files go round in turn, so users get different files while there are enough). A new run starts over
    (test_start).
    """

    __test__ = False  # not a pytest test class

    def __init__(self):
        self.reset()
        _all.append(self)

    def reset(self):
        self.ready = None  # Event once a user started the upload
        self.ids = []
        self.turn = 0
        self.reported = False

    def get(self, upload):
        if self.ready is None:
            # gevent switches only on I/O, so no other user can get between this check and the next line.
            self.ready = ready = Event()
            ids = []
            try:
                ids = list(upload() or [])
            finally:
                if self.ready is ready:  # not reset by a new run meanwhile
                    self.ids = ids
                ready.set()
            return list(ids)
        self.ready.wait()
        return list(self.ids)

    def assign(self):
        """A file for a user to keep (its asset id): the next one in turn; None when there are none.
        `self.turn` is then the user's number in this run (1, 2, ...), for the Downloads tab."""
        if not self.ids:
            return None
        asset_id = self.ids[self.turn % len(self.ids)]
        self.turn += 1
        return asset_id

    def report_none(self, environment):
        """Once per run: say on the results page that there is nothing to open (the upload rows say why)."""
        if self.reported:
            return
        self.reported = True
        environment.events.request.fire(
            request_type="SETUP", name="no file to open", response_time=0, response_length=0,
            exception=RuntimeError("the test file upload failed (see rows 0.x): nothing to open"), context={})


_all = []


@events.test_start.add_listener
def _new_run(**_kwargs):
    for files in _all:
        files.reset()
