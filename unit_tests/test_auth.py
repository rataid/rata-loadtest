"""common/auth.py: cleaning a pasted token, reading its expiry, and the Start check on it."""

import base64
import time

import pytest
from helpers import fake_token, pressed_start

from common import auth


@pytest.mark.parametrize("pasted, token", [
    (None, ""), ("", ""), ("  abc  ", "abc"),
    ("'abc'", "abc"), ('"abc"', "abc"),                      # the quotes the browser console prints around it
    ("Bearer abc", "abc"), ("bearer   abc", "abc"), (" 'Bearer abc' ", "abc"), ("Bearer ", ""),
    ("Bearerabc", "Bearerabc"),                              # a token may start with these letters
])
def test_clean_token(pasted, token):
    assert auth.clean_token(pasted) == token


@pytest.mark.parametrize("token, expiry", [
    (fake_token({"exp": 1900000000}), 1900000000.0),
    (fake_token({"exp": 1900000000.5}), 1900000000.5),
    ("'" + fake_token({"exp": 5}) + "'", 5.0),               # pasted with quotes
    (fake_token({"exp": "1900000000"}), None),               # not a number
    (fake_token({"exp": True}), None),
    (fake_token({"sub": 1}), None),                          # no expiry in it
    (fake_token([1, 2]), None),                              # not an object
    ("not-a-jwt", None), ("a.b", None), ("a.b.c.d", None), ("", None), (None, None),
    ("x.!!!.z", None), ("x.abcde.z", None), ("é.é.é", None),  # not base64
    ("x." + base64.urlsafe_b64encode(b"not json").decode() + ".z", None),
])
def test_token_expiry(token, expiry):
    assert auth.token_expiry(token) == expiry


@pytest.mark.parametrize("seconds, text", [
    (-5, "0 s"), (0, "0 s"), (59, "59 s"), (60, "1 min"), (3599, "59 min"), (3600, "1 h"), (3660, "1 h 1 min"),
    (47 * 3600 + 59 * 60, "47 h 59 min"), (48 * 3600, "2 days"), (10 * 86400 + 5, "10 days"),
])
def test_duration(seconds, text):
    assert auth.duration(seconds) == text


def test_start_needs_a_token():
    check = auth._need_token
    assert "Paste your token into rata-token" in check(pressed_start())
    assert "Paste your token into rata-token" in check(pressed_start([("rata_token", " '' ")]))
    # A token that doesn't say when it expires is let through: only the backend can judge it.
    assert check(pressed_start([("rata_token", "opaque-token")])) is None


def test_start_refuses_a_token_that_cannot_last():
    check = auth._need_token
    expired = fake_token({"exp": time.time() - 3600 - 5})
    assert "expired 1 h ago" in check(pressed_start([("rata_token", expired)]))

    five_minutes_left = fake_token({"exp": time.time() + 300})
    assert check(pressed_start([("rata_token", five_minutes_left)])) is None
    assert check(pressed_start([("rata_token", five_minutes_left), ("run_time", "2m")])) is None
    reason = check(pressed_start([("rata_token", five_minutes_left), ("run_time", "10m")]))
    assert "expires in" in reason and "before the Run time (10m) is over" in reason
    # A Run time that isn't a time is Locust's to report.
    assert check(pressed_start([("rata_token", five_minutes_left), ("run_time", "soon")])) is None
