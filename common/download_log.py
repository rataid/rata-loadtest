"""
The "Downloads" tab: one row per file a download test opened (common/download.py), to trace a download to
Cloudflare, the proxy and Linode, and to check that no signed link was used twice.

Each row: when, which test and user, the asset, the URL **without its query** (scheme, host, path: the signature
never leaves this module), the status, nginx's cache status (X-Cache-Status, the proxy's own cache), Cloudflare's
cache status, Age and Ray id, Linode's x-amz-request-id, a
fingerprint of the full URL (the first 8 hex characters of its SHA-256: equal fingerprints mean the same signed URL,
without showing it), MB, seconds and the result.

On top of the tab, a summary of the latest run: downloads, distinct request ids, reused URL fingerprints (opens
whose fingerprint an earlier open of the run already had), nginx HITs (answered from the proxy's cache: Linode never
saw them) and Cloudflare HITs (answered by Cloudflare: the proxy never saw them).

Kept and exported like the Test data tab (common/record_list.py): in memory, in RATA_DOWNLOADS_FILE when set, else
next to RATA_TEST_DATA_FILE as downloads.csv (on the VM: the same volume), and as "Download opened files CSV (latest
run)" / "(all runs)".
"""

import hashlib
import time
from urllib.parse import urlsplit, urlunsplit

from common.record_list import RecordList, file_next_to

COLUMNS = [
    ("time", "Time"),
    ("test", "Test"),
    ("user", "User"),
    ("asset", "Asset id"),
    ("url", "URL (without signature)"),
    ("status", "Status"),
    ("proxy_cache", "X-Cache-Status (nginx)"),
    ("cache", "cf-cache-status"),
    ("age", "Age"),
    ("ray", "cf-ray"),
    ("amz", "x-amz-request-id"),
    ("fingerprint", "URL fingerprint"),
    ("mb", "MB"),
    ("seconds", "Seconds"),
    ("result", "Result"),
]


def url_without_query(url):
    """The URL without its query and fragment: what can be shown. "https://proxy/k/f.stl?X-Amz-...=..." ->
    "https://proxy/k/f.stl". Anything that isn't a URL gives ""."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return ""
    if not parts.scheme or not parts.netloc:
        return ""
    # netloc without user:password, if a URL ever had one
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def fingerprint(url):
    """The first 8 hex characters of the full URL's SHA-256: the same signed URL gives the same fingerprint."""
    return hashlib.sha256((url or "").encode("utf-8")).hexdigest()[:8]


def header(headers, name):
    """A response header (any spelling of its name), trimmed and kept short; "" when missing."""
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return (value or "").strip()[:80]
    return ""


def summarize(rows):
    """The summary row for one run's rows (shown on top of the tab)."""
    downloads = len(rows)
    request_ids = {row["amz"] for row in rows if row.get("amz")}
    seen, reused = set(), 0
    for row in rows:
        mark = row.get("fingerprint")
        if mark:
            reused += mark in seen
            seen.add(mark)
    nginx_hits = sum(1 for row in rows if row.get("proxy_cache") == "HIT")
    cloudflare_hits = sum(1 for row in rows if row.get("cache") == "HIT")
    text = (f"{downloads} downloads · {len(request_ids)} distinct request ids · {reused} reused URL fingerprints · "
            f"{nginx_hits} nginx HIT · {cloudflare_hits} Cloudflare HIT")
    return {"run": rows[0]["run"] if rows else "", "time": "Latest run", "url": text}


LIST = RecordList("downloads", "Downloads", COLUMNS, file=file_next_to("RATA_DOWNLOADS_FILE", "downloads.csv"),
                  summary=summarize, csv_name="opened files")  # not "Download downloads CSV"


def record_download(url, headers, status, cache, received, seconds, result, proxy_cache="", test="", user="",
                    asset=""):
    """Add one download to the tab. `url` is the full signed URL: only its fingerprint and its part without the
    query are kept. `cache` is Cloudflare's cache status, `proxy_cache` nginx's (common/download.py)."""
    return LIST.add({
        "time": time.strftime("%H:%M:%S"),
        "test": test,
        "user": user,
        "asset": asset,
        "url": url_without_query(url),
        "status": status,
        "proxy_cache": proxy_cache,
        "cache": cache,
        "age": header(headers, "age"),
        "ray": header(headers, "cf-ray"),
        "amz": header(headers, "x-amz-request-id"),
        "fingerprint": fingerprint(url),
        "mb": round(received / (1024 * 1024), 2),
        "seconds": round(seconds, 2),
        "result": result,
    })
