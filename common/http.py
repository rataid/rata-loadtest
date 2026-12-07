"""Request helpers: GraphQL calls and failure reasons that group well in the Failures tab."""

import re


def short_body(text):
    """Stable summary of an error body: the storage error code or the page title."""
    text = text or ""
    code = re.search(r"<Code>([^<]*)</Code>", text)
    if code:
        return code.group(1)
    title = re.search(r"<title>([^<]*)</title>", text, re.IGNORECASE)
    if title:
        return title.group(1).strip()
    return re.sub(r"\s+", " ", text).strip()[:80]


def error_kinds(error):
    """An error's type and its underlying cause's, without its message (that can hold the URL):
    "ConnectionError (ReadTimeoutError)"."""
    cause = error
    for _ in range(5):
        inner = getattr(cause, "reason", None)
        if not isinstance(inner, BaseException):
            inner = next((a for a in getattr(cause, "args", ()) if isinstance(a, BaseException)), None)
        if inner is None:
            break
        cause = inner
    kinds = type(error).__name__
    if cause is not error:
        kinds += f" ({type(cause).__name__})"
    return kinds


def failure_reason(res):
    """Why a request failed, without its URL (URLs can hold signatures)."""
    error = getattr(res, "error", None)
    if res.status_code == 0 and error is not None:
        # No answer at all: name the error and its underlying cause.
        return f"no response: {error_kinds(error)}"
    return f"status {res.status_code}: {short_body(res.text)}"


def gql_post(client, name, query, variables, field, headers, timeout, require=()):
    """POST a GraphQL operation to /graphql. Returns data[field], or None after recording the failure.

    A 200 with `errors`, or with a missing/null result, counts as a failure. An empty result that isn't null (an
    empty list, false, 0) is an answer and is returned as it is. `require` names fields of the result that must not
    be missing or null either (e.g. ("url",)): without them the answer is of no use, so it is a failure too.
    """
    with client.post(
        "/graphql",
        json={"query": query, "variables": variables},
        headers=headers,
        name=name,
        timeout=timeout,
        catch_response=True,
    ) as res:
        if res.status_code != 200:
            res.failure(failure_reason(res))
            return None
        try:
            body = res.json()
        except ValueError:
            res.failure(f"status 200, not JSON: {short_body(res.text)}")
            return None
        if not isinstance(body, dict):
            res.failure("status 200, unexpected answer")
            return None
        errors = body.get("errors")
        if errors:
            # GraphQL sends a list of {"message": ...}. Anything else under "errors" (a proxy's own answer) is
            # still a failure with a reason, not an exception.
            first = errors[0] if isinstance(errors, list) else errors
            message = first.get("message") if isinstance(first, dict) else first
            res.failure(str(message or "errors in the answer")[:200])
            return None
        data = body.get("data")
        value = data.get(field) if isinstance(data, dict) else None
        if value is None:
            res.failure(f"no {field} in the answer")
            return None
        missing = [key for key in require if not isinstance(value, dict) or value.get(key) is None]
        if missing:
            res.failure(f"no {field}.{missing[0]} in the answer")
            return None
        res.success()
        return value
