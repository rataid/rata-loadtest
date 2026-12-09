"""common/download_log.py: the Downloads tab, which must never show a signature."""

import hashlib

import pytest

from common import download_log, record_list
from common.record_list import RecordList

SIGNED = ("https://proxy-sandbox-dynamic.rata.id/loadtest-download/file/a/b/f.stl"
          "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=KEY%2F20261207&X-Amz-Signature=deadbeef")


@pytest.fixture
def downloads(monkeypatch):
    monkeypatch.setattr(record_list, "_lists", list(record_list._lists))
    rows = RecordList("downloads", "Downloads", download_log.COLUMNS, summary=download_log.summarize)
    monkeypatch.setattr(download_log, "LIST", rows)
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    return rows


@pytest.mark.parametrize("url, shown", [
    (SIGNED, "https://proxy-sandbox-dynamic.rata.id/loadtest-download/file/a/b/f.stl"),
    ("https://user:pw@proxy.test/f.stl?sig=1#part", "https://proxy.test/f.stl"),
    ("not a url", ""), ("", ""), (None, ""),
])
def test_url_without_query(url, shown):
    assert download_log.url_without_query(url) == shown


def test_fingerprint_is_short_and_tells_urls_apart():
    assert len(download_log.fingerprint(SIGNED)) == 8
    assert download_log.fingerprint(SIGNED) == download_log.fingerprint(SIGNED)
    assert download_log.fingerprint(SIGNED) != download_log.fingerprint(SIGNED + "0")
    assert download_log.fingerprint(SIGNED) == hashlib.sha256(SIGNED.encode()).hexdigest()[:8]


def test_a_download_row_has_its_headers_and_never_the_signature(downloads):
    headers = {"CF-Cache-Status": "MISS", "Age": "13", "CF-RAY": "8f1c2a3b4c5d6e7f-SIN",
               "x-amz-request-id": "tx000001", "Content-Length": "15728640"}
    row = download_log.record_download(SIGNED, headers, 200, "MISS", 15 * 1024 * 1024, 3.2149, "ok",
                                       proxy_cache="HIT", test="stl-proxy-download", user=3, asset="asset1")
    assert row["url"] == "https://proxy-sandbox-dynamic.rata.id/loadtest-download/file/a/b/f.stl"
    assert (row["age"], row["ray"], row["amz"], row["cache"], row["proxy_cache"]) == (
        "13", "8f1c2a3b4c5d6e7f-SIN", "tx000001", "MISS", "HIT")
    assert (row["status"], row["mb"], row["seconds"], row["result"]) == (200, 15.0, 3.21, "ok")
    assert (row["test"], row["user"], row["asset"]) == ("stl-proxy-download", 3, "asset1")
    assert row["fingerprint"] == download_log.fingerprint(SIGNED)
    assert not any(secret in str(value) for value in row.values() for secret in ("deadbeef", "X-Amz", "KEY%2F"))
    assert "deadbeef" not in downloads.csv_text()


def test_no_answer_leaves_the_headers_empty(downloads):
    row = download_log.record_download(SIGNED, None, 0, "none", 0, 10.0, "no response: ConnectionError")
    assert (row["status"], row["age"], row["ray"], row["amz"]) == (0, "", "", "")


def test_the_summary_counts_downloads_request_ids_reused_urls_and_hits(downloads, monkeypatch):
    def add(url, amz, cache, proxy_cache="MISS"):
        download_log.record_download(url, {"x-amz-request-id": amz} if amz else {}, 200, cache, 1, 1.0, "ok",
                                     proxy_cache=proxy_cache)

    monkeypatch.setitem(record_list._run_started, "at", "run 0")
    add(SIGNED + "&old=1", "tx0", "HIT", "HIT")    # an earlier run: not counted
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    add(SIGNED + "&a=1", "tx1", "MISS")
    add(SIGNED + "&a=2", "tx2", "DYNAMIC")
    add(SIGNED + "&a=2", "", "HIT")                # the same URL again: Cloudflare answered, no request id
    add(SIGNED + "&a=2", "", "HIT")
    add(SIGNED + "&a=3", "tx2", "none", "HIT")     # nginx answered from its cache: the stored request id again
    summary = downloads.tab_rows()[0]
    assert summary["time"] == "Latest run" and summary["run"] == "run 1"
    assert summary["url"] == ("5 downloads · 2 distinct request ids · 2 reused URL fingerprints · 1 nginx HIT · "
                              "2 Cloudflare HIT")
