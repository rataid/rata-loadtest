"""common/failure_log.py: the Failed requests tab, which must show the answer and never a secret."""

import pytest
from locust import events

from common import failure_log, record_list
from common.record_list import RecordList

SIGNED = ("https://proxy-sandbox-dynamic.rata.id/loadtest-mix/file/a/b/f.stl"
          "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=KEY%2F20261209&X-Amz-Signature=deadbeef")
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.c2lnbmF0dXJl"
SECRETS = ("deadbeef", "KEY%2F", "X-Amz-Credential=KEY", JWT, "c2lnbmF0dXJl", "session=abc", "AKIDSECRET",
           "PUT\n/loadtest")

CLOUDFLARE_PAGE = """<!DOCTYPE html><html><head><title>rata.id | 502: Bad gateway</title>
<style>body{color:red}</style><script>window.x = 1;</script></head><body>
<h1>Bad gateway <span>Error code 502</span></h1>
<div>Visit <a href="https://www.cloudflare.com/5xx-error-landing?utm_source=errorcode_502">cloudflare.com</a></div>
<div>You Browser Working</div><div>Singapore Cloudflare Working</div>
<div>proxy-sandbox-dynamic.rata.id Host Error</div>
<p>Cloudflare Ray ID: <strong>8f3a1b2c4d5e6f70</strong></p></body></html>"""

S3_ERROR = f"""<?xml version="1.0" encoding="UTF-8"?><Error><Code>SignatureDoesNotMatch</Code>
<AWSAccessKeyId>AKIDSECRET</AWSAccessKeyId><StringToSign>AWS4-HMAC-SHA256 20261209 deadbeef</StringToSign>
<SignatureProvided>deadbeef</SignatureProvided><CanonicalRequest>PUT
/loadtest-mix/f.stl</CanonicalRequest><Resource>/loadtest-mix/f.stl</Resource></Error>"""


class FakeResponse:
    """What the tab reads from Locust's answer. `body` False: the body was never read (a cut-off stream)."""

    def __init__(self, status=502, headers=None, body=b"", url=SIGNED):
        self.status_code, self.headers, self._content, self.url = status, headers or {}, body, url


@pytest.fixture
def failures(monkeypatch):
    monkeypatch.setattr(record_list, "_lists", list(record_list._lists))
    rows = RecordList("failed-requests", "Failed requests", failure_log.COLUMNS, summary=failure_log.summarize)
    monkeypatch.setattr(failure_log, "LIST", rows)
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    monkeypatch.setitem(failure_log._run, "test", "StlProxyMixUser")
    return rows


def no_secret(row):
    return not any(secret in str(value) for value in row.values() for secret in SECRETS)


def test_a_cloudflare_502_shows_its_ray_headers_and_page_text(failures):
    headers = {"Server": "cloudflare", "CF-RAY": "8f3a1b2c4d5e6f70-SIN", "Content-Type": "text/html",
               "Set-Cookie": "session=abc"}
    row = failure_log.record_failure(
        "PUT", "U2 PUT proxy (15 MB)", 61234.5, FakeResponse(502, headers, CLOUDFLARE_PAGE.encode()),
        RuntimeError("status 502: rata.id | 502: Bad gateway"), url=SIGNED, start_time=1_765_000_000,
        test="StlProxyMixUser")
    assert (row["step"], row["method"], row["status"], row["seconds"]) == ("U2 PUT proxy (15 MB)", "PUT", 502, 61.23)
    assert row["url"] == "https://proxy-sandbox-dynamic.rata.id/loadtest-mix/file/a/b/f.stl"
    assert (row["ray"], row["test"]) == ("8f3a1b2c4d5e6f70-SIN", "StlProxyMixUser") and "server" not in row
    assert "Server: cloudflare" in row["headers"]
    assert "CF-RAY: 8f3a1b2c4d5e6f70-SIN" in row["headers"] and "Set-Cookie" not in row["headers"]
    assert row["body"].startswith("rata.id | 502: Bad gateway Bad gateway Error code 502")
    assert "proxy-sandbox-dynamic.rata.id Host Error" in row["body"]
    assert "window.x" not in row["body"] and "color:red" not in row["body"] and "<" not in row["body"]
    assert "utm_source" not in row["body"]  # the link's query is blanked too (it isn't shown as text anyway)
    assert row["reason"] == "status 502: rata.id | 502: Bad gateway"
    assert no_secret(row) and "deadbeef" not in failures.csv_text()


def test_an_s3_signature_error_keeps_its_code_but_not_the_signing_details(failures):
    row = failure_log.record_failure("PUT", "U2 PUT proxy (15 MB)", 300, FakeResponse(403, {}, S3_ERROR.encode()),
                                     RuntimeError("status 403: SignatureDoesNotMatch"), url=SIGNED)
    assert "SignatureDoesNotMatch" in row["body"] and "/loadtest-mix/f.stl" in row["body"]
    assert no_secret(row)


@pytest.mark.parametrize("text, kept, gone", [
    (f"see {SIGNED} now", "https://proxy-sandbox-dynamic.rata.id/loadtest-mix/file/a/b/f.stl?…", "deadbeef"),
    ("X-Amz-Signature=deadbeef&X-Amz-Credential=KEY%2F1", "X-Amz-Signature=…", "deadbeef"),
    ("Authorization: Bearer abc.def-123", "Bearer …", "abc.def-123"),
    (f"token {JWT} expired", "…jwt…", JWT),
    ("?token=s3cret&x=1", "token=…", "s3cret"),
    ("", "", None), (None, "", None),
])
def test_scrub(text, kept, gone):
    scrubbed = failure_log.scrub(text)
    assert kept in scrubbed
    if gone:
        assert gone not in scrubbed


def test_headers_leave_cookies_out_and_are_cut_short():
    text = failure_log.header_text({"Set-Cookie": "a=1", "cookie": "b=2", "Location": SIGNED, "X-Long": "y" * 5000})
    assert "a=1" not in text and "b=2" not in text and "deadbeef" not in text
    assert text.startswith("Location: https://proxy-sandbox-dynamic.rata.id/") and len(text) == 1000
    assert failure_log.header_text(None) == ""


def test_a_body_is_only_read_if_it_was_read_already():
    assert failure_log.read_body(FakeResponse(body=False)) == ""      # requests before the body is read
    assert failure_log.read_body(FakeResponse(body=None)) == ""
    assert failure_log.read_body(FakeResponse(body=b"x")) == b"x"
    assert failure_log.read_body(object()) == ""


def test_a_body_that_isnt_html_or_utf8_is_still_text():
    assert failure_log.body_text(b'{"errors":[{"message":"a < b"}]}') == '{"errors":[{"message":"a < b"}]}'
    assert failure_log.body_text(b"\xff\xfe bad bytes") == "�� bad bytes"
    assert len(failure_log.body_text("x " * 1000)) == failure_log.BODY_CHARS


def test_no_answer_at_all_leaves_status_headers_and_body_empty(failures):
    response = FakeResponse(0, None, None, url=None)
    row = failure_log.record_failure("GET", "D2 GET proxy 15 MB", 30000, response,
                                     RuntimeError("no response: ConnectionError (ReadTimeoutError)"), url=SIGNED)
    assert (row["status"], row["ray"], row["headers"], row["body"], row["seconds"]) == (0, "", "", "", 30.0)
    assert row["url"].endswith("/f.stl")


def test_the_request_event_lists_failed_answers_only(failures):
    fire = events.request.fire
    fire(request_type="POST", name="U1 generatePresignedUploadUrl", response_time=5500, response_length=0,
         response=FakeResponse(502, {"cf-ray": "1-SIN"}, b"<title>x</title>"), context={},
         exception=RuntimeError("status 502: x"), url="https://gateway.test/graphql", start_time=1_765_000_000)
    fire(request_type="POST", name="U3 createAssetFromKey", response_time=10, response_length=0,
         response=FakeResponse(200), context={}, exception=None, url="https://gateway.test/graphql")
    fire(request_type="BATCH", name="batch of 30 files", response_time=1, response_length=0, context={},
         exception=RuntimeError("1 of 30 files failed"))
    assert [row["step"] for row in failures.records] == ["U1 generatePresignedUploadUrl"]
    assert failures.records[0]["test"] == "StlProxyMixUser"


def test_a_broken_answer_never_breaks_the_run(failures):
    class Broken:
        status_code = 502

        @property
        def headers(self):
            raise RuntimeError("boom")

    events.request.fire(request_type="PUT", name="U2", response_time=1, response_length=0, response=Broken(),
                        context={}, exception=RuntimeError("x"))
    assert failures.records == []


def test_the_summary_counts_by_status_and_step(failures, monkeypatch):
    def add(status, step):
        failure_log.record_failure("PUT", step, 1, FakeResponse(status), RuntimeError("x"))

    monkeypatch.setitem(record_list._run_started, "at", "run 0")
    add(500, "old")                                      # an earlier run: not counted
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    for _ in range(10):
        add(502, "U2 PUT proxy (15 MB)")
    add(502, "U1 generatePresignedUploadUrl")
    add(0, "D2 GET proxy 15 MB")
    summary = failures.tab_rows()[0]
    assert summary["time"] == "Latest run" and summary["run"] == "run 1"
    assert summary["reason"] == ("12 failed requests · by status 502: 11, 0: 1 · by step U2 PUT proxy (15 MB): 10, "
                                 "U1 generatePresignedUploadUrl: 1, D2 GET proxy 15 MB: 1")
