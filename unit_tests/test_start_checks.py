"""common/start_checks.py and the checks of dashboard.py and run_status.py: what Start refuses, and why."""

import pytest
from helpers import pressed_start

from common import start_checks
from common.dashboard import _form_fields, _one_class_per_run, _snake
from common.run_status import _need_run_by


def test_the_pressed_start_reads_the_form():
    start = pressed_start([("user_classes", "A"), ("user_classes", "B"), ("size", " 1.5 "), ("run_time", "1h20m")],
                          available={"A": "class A", "B": "class B", "C": "class C"})
    assert (start.text("size"), start.number("size")) == ("1.5", 1.5)
    assert (start.text("missing"), start.number("missing")) == ("", None)
    assert start.run_time == 4800
    assert start.ticked == ["A", "B"] and start.user_classes == ["class A", "class B"]


def test_the_classes_a_start_would_run():
    # Nothing ticked: Locust runs every class.
    assert pressed_start(available={"A": 1, "B": 2}).user_classes == [1, 2]
    # No class picker (one locustfile loaded): the loaded classes.
    assert pressed_start(picker=False, loaded=[7]).user_classes == [7]
    assert pressed_start([("run_time", "soon")]).run_time is None


@pytest.mark.parametrize("kind, text, problem", [
    (float, "1.5", None), (float, " 15 ", None), (float, "0", None), (float, "1e3", None), (int, "25", None),
    (float, "1,5", 'upload-file-mb is "1,5": it must be a number, with a dot for decimals'),   # a comma decimal
    (float, "15 MB", 'upload-file-mb is "15 MB": it must be a number'),
    (float, "nan", 'upload-file-mb is "nan": it must be a number'),
    (float, "inf", 'upload-file-mb is "inf": it must be a number'),
    (float, "", "upload-file-mb is empty: it needs a number"),
    (float, "   ", "upload-file-mb is empty: it needs a number"),
    (int, "3.5", 'upload-file-mb is "3.5": it must be a whole number'),
    (int, "abc", 'upload-file-mb is "abc": it must be a whole number'),
])
def test_number_problem(kind, text, problem):
    answer = start_checks.number_problem("upload_file_mb", kind, text)
    assert answer is None if problem is None else problem in answer


def test_start_refuses_a_number_field_without_a_number(monkeypatch):
    monkeypatch.setattr(start_checks, "ui_extra_args_dict",
                        lambda: {"rata_token": 1, "upload_file_mb": 1, "upload_parallel": 1, "not_sent": 1})
    options = {"rata_token": "", "upload_file_mb": 0.0, "upload_parallel": 3, "not_sent": 1.0, "flag": True}
    check = start_checks._numbers_are_numbers

    def start(*fields):
        return pressed_start(fields, options=options)

    assert check(start(("upload_file_mb", "1.5"), ("upload_parallel", "3"), ("rata_token", "abc"))) is None
    assert 'upload-file-mb is "1,5"' in check(start(("upload_file_mb", "1,5")))
    assert 'upload-parallel is "3.5": it must be a whole number' in check(start(("upload_parallel", "3.5")))
    # Only the fields that hold a number are looked at (text fields take any text), and only when they were sent.
    assert start_checks.number_fields(start().environment) == {"upload_file_mb": float, "upload_parallel": int,
                                                               "not_sent": float}
    assert check(start()) is None


def test_start_needs_exactly_one_class():
    assert _one_class_per_run(pressed_start([("user_classes", "A")])) is None
    assert "Tick exactly one user class" in _one_class_per_run(pressed_start())
    assert "(ticked: A, B)" in _one_class_per_run(pressed_start([("user_classes", "A"), ("user_classes", "B")]))
    # One locustfile loaded (run-local): there is nothing to tick.
    assert _one_class_per_run(pressed_start(picker=False)) is None


def test_start_needs_run_by():
    assert "Fill in run-by" in _need_run_by(pressed_start())
    assert "Fill in run-by" in _need_run_by(pressed_start([("run_by", "   ")]))
    assert _need_run_by(pressed_start([("run_by", "Okke")])) is None


@pytest.mark.parametrize("spelling, name", [
    ("upload-file-mb", "upload_file_mb"), ("uploadFileMb", "upload_file_mb"), ("upload_file_mb", "upload_file_mb"),
    ("upload-", "upload_"), ("table-", "table_"), ("tableRows", "table_rows"), ("rataToken", "rata_token"),
])
def test_a_form_field_in_any_spelling(spelling, name):
    assert _snake(spelling) == name


def test_the_fields_each_class_reads():
    import types
    classes = {"UploadUser": type("UploadUser", (), {"form_fields": ["upload-"]}),
               "ListUser": type("ListUser", (), {"form_fields": ["tableRows", "table-max-pages"]}),
               "PlainUser": type("PlainUser", (), {})}
    environment = types.SimpleNamespace(available_user_classes=classes, user_classes=[])
    assert _form_fields(environment) == {"UploadUser": ["upload_"], "ListUser": ["table_rows", "table_max_pages"],
                                         "PlainUser": []}


class NoHost:
    host = None


class WithHost:
    host = "https://example.test"


@pytest.mark.parametrize("host, expected", [
    ("", "Fill in Host: where the test sends its requests (sandbox: https://gateway-sandbox-dynamic.rata.id)."),
    ("   ", "Fill in Host"),
    ("gateway-sandbox-dynamic.rata.id", 'Host is "gateway-sandbox-dynamic.rata.id": it must start with https://'),
    ("https://gateway-sandbox-dynamic.rata.id", None),
    ("http://127.0.0.1:8300", None),
    ("HTTPS://Gateway.example", None),
])
def test_host(host, expected):
    from common.start_checks import _need_host
    reason = _need_host(pressed_start([("user_classes", "NoHost"), ("host", host)], available={"NoHost": NoHost}))
    assert reason == expected if expected is None else reason.startswith(expected)


def test_a_class_with_its_own_host_needs_no_host_on_the_form():
    from common.start_checks import _need_host
    assert _need_host(pressed_start([("user_classes", "WithHost"), ("host", "")], available={"WithHost": WithHost})) is None
