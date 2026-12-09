"""
The "Failed requests" tab: one row per request that failed, from every test, with what the Failures tab leaves out.

Locust's Failures tab groups failures by step and reason, and keeps nothing else of the answer. This tab keeps, per
failed request: when it was sent, how long it took (a timeout shows as a round number: 60 s, 100 s), the URL
**without its query**, the status, Cloudflare's Ray id (`cf-ray`, to find the request in Cloudflare's or Traefik's
logs), all response headers but cookies, and the start of the body as text. A Cloudflare error
page then shows, for instance, which side failed ("Host Error") and for which host.

Nothing secret is kept: the URL loses its query (the signature), and headers and body go through `scrub()`, which
blanks query strings, signature and credential parameters, S3's signing details, bearer tokens and JWTs. The request's
own headers (the token) are never read.

Only real HTTP answers are listed: the rows a test adds itself (BATCH, SETUP, WAIT) have no answer and are left out.
A body that wasn't read (a download cut off mid-body) is not read here either.

Kept and exported like the Test data tab (common/record_list.py): in memory, in RATA_FAILED_REQUESTS_FILE when set,
else next to RATA_TEST_DATA_FILE as failed-requests.csv (on the VM: the same volume), and as "Download failed
requests CSV (latest run)" / "(all runs)".
"""

import logging
import re
import time
from collections import Counter

from locust import events

from common.download_log import url_without_query
from common.record_list import RecordList, file_next_to

BODY_CHARS = 400
HEADERS_CHARS = 1000
LEFT_OUT_HEADERS = {"set-cookie", "cookie", "authorization"}

COLUMNS = [
    ("time", "Sent at"),
    ("test", "User class"),
    ("step", "Step"),
    ("method", "Method"),
    ("url", "URL (without query)"),
    ("status", "Status"),
    ("seconds", "Seconds"),
    ("reason", "Reason"),
    ("ray", "cf-ray"),
    ("headers", "Response headers"),
    ("body", "Body (start, as text)"),
]

_SECRETS = [
    # S3 error details that carry signing material
    (re.compile(r"<(StringToSign|StringToSignBytes|CanonicalRequest|CanonicalRequestBytes|SignatureProvided|"
                r"AWSAccessKeyId)>.*?</\1>", re.IGNORECASE | re.DOTALL), r"<\1>…</\1>"),
    # a URL's query: everything after "?" up to a space, quote or tag
    (re.compile(r"(https?://[^\s\"'<>?]*)\?[^\s\"'<>]*"), r"\1?…"),
    # signature / credential / token parameters outside a URL
    (re.compile(r"(?i)\b(x-amz-[a-z-]+|signature|credential|token|access_?token|sig)=[^&\s\"'<>;,]+"), r"\1=…"),
    (re.compile(r"(?i)\bbearer\s+[^\s\"'<>,;]+"), "Bearer …"),
    (re.compile(r"\beyJ[\w-]*\.[\w-]+\.[\w-]*"), "…jwt…"),
]


def scrub(text):
    """`text` with signatures, credentials and tokens blanked (see the module docstring)."""
    text = text or ""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def body_text(raw, limit=BODY_CHARS):
    """The start of a body as readable text: an HTML page without its scripts, styles and tags; spaces collapsed."""
    if isinstance(raw, bytes):
        raw = raw[:200_000].decode("utf-8", errors="replace")
    text = raw or ""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", text)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    if re.search(r"(?i)<(html|body|div|p|title|h1)\b", text):
        text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return scrub(text)[:limit]


def header_text(headers, limit=HEADERS_CHARS):
    """All response headers but cookies, as "name: value; name: value", scrubbed and cut to `limit`."""
    parts = [f"{key}: {value}" for key, value in (headers or {}).items() if key.lower() not in LEFT_OUT_HEADERS]
    return scrub("; ".join(parts))[:limit]


def read_body(response):
    """The body if it was already read, else "" (reading it here could wait on a stream that was cut off)."""
    content = getattr(response, "_content", None)  # requests: False until the body was read
    if isinstance(content, (bytes, str)):
        return content
    return ""


def summarize(rows):
    """The summary row for one run's rows: how many, by status and by step."""
    statuses = Counter(str(row.get("status")) for row in rows)
    steps = Counter(row.get("step") for row in rows)
    by_status = ", ".join(f"{status}: {count}" for status, count in statuses.most_common())
    by_step = ", ".join(f"{step}: {count}" for step, count in steps.most_common(5))
    return {"run": rows[0]["run"] if rows else "", "time": "Latest run",
            "reason": f"{len(rows)} failed requests · by status {by_status} · by step {by_step}"}


LIST = RecordList("failed-requests", "Failed requests", COLUMNS,
                  file=file_next_to("RATA_FAILED_REQUESTS_FILE", "failed-requests.csv"), summary=summarize)

_run = {"test": ""}
logger = logging.getLogger(__name__)


def record_failure(request_type, name, response_time, response, exception, url="", start_time=None, test=""):
    """Add one failed request to the tab. `response` is Locust's answer (status 0 when nothing came back)."""
    headers = getattr(response, "headers", None) or {}
    sent = time.localtime(start_time) if start_time else time.localtime()
    return LIST.add({
        "time": time.strftime("%H:%M:%S", sent),
        "test": test,
        "step": name,
        "method": request_type,
        "url": url_without_query(url or getattr(response, "url", "") or ""),
        "status": getattr(response, "status_code", ""),
        "seconds": round((response_time or 0) / 1000, 2),
        "reason": scrub(str(exception))[:300],
        "ray": scrub(_header(headers, "cf-ray")),
        "headers": header_text(headers),
        "body": body_text(read_body(response)),
    })


def _header(headers, name):
    for key, value in headers.items():
        if key.lower() == name:
            return (value or "").strip()[:80]
    return ""


@events.test_start.add_listener
def _remember_test(environment, **_kwargs):
    _run["test"] = ", ".join(cls.__name__ for cls in (environment.user_classes or []))


@events.request.add_listener
def _on_request(request_type, name, response_time, exception=None, response=None, url=None, start_time=None,
                **_kwargs):
    if exception is None or response is None:
        return  # a success, or a row a test added itself (BATCH, SETUP, WAIT): no answer to show
    try:
        record_failure(request_type, name, response_time, response, exception, url=url, start_time=start_time,
                       test=_run["test"])
    except Exception as error:  # noqa: BLE001  (the tab must never break a run)
        logger.warning("Failed requests tab: can't list a failure of %s (%s)", name, type(error).__name__)
