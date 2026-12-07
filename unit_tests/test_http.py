"""common/http.py: failure reasons that group well, and what gql_post counts as a failure."""

import types

import pytest
from helpers import Answer

from common.http import failure_reason, gql_post, short_body


@pytest.mark.parametrize("body, summary", [
    (None, ""), ("", ""),
    ("<Error><Code>AccessDenied</Code><RequestId>tx123</RequestId></Error>", "AccessDenied"),   # no request id
    ("<html><head><title>413 Request Entity Too Large</title></head></html>", "413 Request Entity Too Large"),
    ("<html><head><TITLE> 502 Bad Gateway </TITLE></head></html>", "502 Bad Gateway"),
    ("plain\n  text   body", "plain text body"),
    ("x" * 200, "x" * 80),
])
def test_short_body(body, summary):
    assert short_body(body) == summary


def test_failure_reason_names_the_error_and_its_cause():
    class Outer(Exception):
        pass

    class Inner(Exception):
        pass

    def no_response(error):
        return failure_reason(types.SimpleNamespace(status_code=0, error=error, text=""))

    assert no_response(Outer(Inner("deep"))) == "no response: Outer (Inner)"   # the cause as an argument
    with_reason = Outer("x")
    with_reason.reason = Inner("y")                                           # the cause as .reason (urllib3)
    assert no_response(with_reason) == "no response: Outer (Inner)"
    assert no_response(Outer("plain")) == "no response: Outer"
    # The URL can hold a signature: it never shows in the reason.
    assert "X-Amz" not in no_response(Outer("https://host/path?X-Amz-Signature=secret"))


def test_failure_reason_for_an_answer():
    def answered(status, text):
        return failure_reason(types.SimpleNamespace(status_code=status, text=text))

    assert answered(413, "<title>413 Too Large</title>") == "status 413: 413 Too Large"
    assert answered(403, "<Error><Code>AccessDenied</Code></Error>") == "status 403: AccessDenied"
    assert failure_reason(types.SimpleNamespace(status_code=0, error=None, text="")) == "status 0: "


def ask(answer):
    """gql_post's result for this answer, and what it recorded: False for success, or the failure reason."""
    client = types.SimpleNamespace(post=lambda *_args, **_kwargs: answer)
    return gql_post(client, "name", "query", {}, "items", {}, 1), answer.failed


@pytest.mark.parametrize("data", [{"a": 1}, [], False, 0, ""])
def test_gql_post_returns_the_answer_also_when_it_is_empty(data):
    assert ask(Answer(body={"data": {"items": data}})) == (data, False)


@pytest.mark.parametrize("body", [{"data": {"items": None}}, {"data": None}, {"data": {}}, {}, {"data": "text"}])
def test_gql_post_fails_on_a_missing_or_null_result(body):
    assert ask(Answer(body=body)) == (None, "no items in the answer")


@pytest.mark.parametrize("errors, reason", [
    ([{"message": "Unauthorized"}], "Unauthorized"),
    ([{"message": "x" * 500}], "x" * 200),
    ([{}], "errors in the answer"),            # an error without a message
    (["boom"], "boom"), ("boom", "boom"),      # not GraphQL's shape (a proxy's own answer): still a failure
    ({"message": "boom"}, "boom"),
])
def test_gql_post_fails_on_errors(errors, reason):
    assert ask(Answer(body={"errors": errors, "data": {"items": [1]}})) == (None, reason)


def test_gql_post_fails_on_an_answer_that_is_not_graphql():
    assert ask(Answer(status=502, text="<title>502 Bad Gateway</title>")) == (None, "status 502: 502 Bad Gateway")
    # A 200 that isn't JSON, e.g. a Cloudflare challenge page.
    assert ask(Answer(is_json=False, text="<html><title>Just a moment...</title></html>")) == (
        None, "status 200, not JSON: Just a moment...")
    assert ask(Answer(body=[1, 2])) == (None, "status 200, unexpected answer")


def ask_requiring(answer, require):
    client = types.SimpleNamespace(post=lambda *_args, **_kwargs: answer)
    return gql_post(client, "name", "query", {}, "asset", {}, 1, require=require), answer.failed


def test_gql_post_with_required_fields():
    full = {"id": "a1", "url": "https://proxy.test/x"}
    assert ask_requiring(Answer(body={"data": {"asset": full}}), ("url",)) == (full, False)
    # The asset came back, but without what the test needs: a failure, named after the missing field.
    assert ask_requiring(Answer(body={"data": {"asset": {"id": "a1", "url": None}}}), ("url",)) == (
        None, "no asset.url in the answer")
    assert ask_requiring(Answer(body={"data": {"asset": {"id": "a1"}}}), ("url",)) == (
        None, "no asset.url in the answer")
    assert ask_requiring(Answer(body={"data": {"asset": [1]}}), ("url",)) == (None, "no asset.url in the answer")
    # Without `require` a null field is fine, as before.
    assert ask_requiring(Answer(body={"data": {"asset": {"url": None}}}), ()) == ({"url": None}, False)


def test_error_kinds_names_the_cause_without_the_message():
    from common.http import error_kinds

    class ReadTimeoutError(Exception):
        pass

    inner = ReadTimeoutError("https://proxy.test/x?X-Amz-Signature=secret: read timed out")
    assert error_kinds(ConnectionError(inner)) == "ConnectionError (ReadTimeoutError)"
    assert error_kinds(ValueError("plain")) == "ValueError"
