"""
Checks that run when Start is pressed on the dashboard, before Locust starts the run.

Locust's start form only checks its own fields. A check here can refuse a Start with a reason, and the form shows
it like Locust's own start errors:

    from common.start_checks import start_check

    @start_check
    def _need_run_by(start):
        if not start.text("run_by"):
            return "Fill in run-by (your name), so others can see whose test is running."

A check gets the Start that was pressed (class Start below) and returns the reason to refuse it, or None.
  - Checks run in the order they were added (the order the modules are imported); the first reason wins.
  - Only a new run is checked. "Edit running load test" posts to the same address and is let through.
  - A check that raises is logged and skipped, so a broken check can't block every Start.
  - Headless runs (no dashboard, e.g. a dry run) aren't checked.

Today's checks: every number field holds a number and Host is a web address (below; they run first, so the other
checks can count on that), exactly one user class (common/dashboard.py), run-by filled in (common/run_status.py), a token that is filled in and
not expired (common/auth.py), upload sizes within their limits (common/upload.py), download settings that can work
(common/download.py).
"""

import logging
import math

from flask import g, jsonify, request
from locust import events
from locust.argument_parser import ui_extra_args_dict
from locust.runners import STATE_RUNNING, STATE_SPAWNING
from locust.util.timespan import parse_timespan

logger = logging.getLogger(__name__)
_checks = []


def start_check(check):
    """Decorator: add `check(start) -> reason or None` to the checks run when Start is pressed."""
    _checks.append(check)
    return check


def is_running(environment):
    """True while a test is ramping up or running."""
    runner = environment.runner
    return runner is not None and runner.state in (STATE_SPAWNING, STATE_RUNNING)


class Start:
    """The Start that was pressed: the form as the dashboard sent it.

    Field names are in Python spelling ("upload_file_mb" for upload-file-mb), values are text.
    """

    def __init__(self, environment, web_ui, form):
        self.environment = environment
        self.web_ui = web_ui
        self.form = form

    def text(self, name):
        return (self.form.get(name) or "").strip()

    def number(self, name):
        """The field as a number, or None when it is empty, missing or not a number."""
        try:
            return float(self.text(name))
        except ValueError:
            return None

    @property
    def run_time(self):
        """Run time in seconds, or None when it is empty (or not a time: Locust itself reports that)."""
        try:
            return parse_timespan(self.text("run_time")) if self.text("run_time") else None
        except ValueError:
            return None

    @property
    def picker_is_on(self):
        return bool(self.web_ui.userclass_picker_is_active)

    @property
    def ticked(self):
        """Names of the ticked user classes ([] when the class picker is off)."""
        return self.form.getlist("user_classes")

    @property
    def user_classes(self):
        """The user classes this Start would run."""
        available = self.environment.available_user_classes
        if self.picker_is_on and available:
            ticked = self.ticked
            return [cls for name, cls in available.items() if not ticked or name in ticked]
        return list(self.environment.user_classes)


def number_problem(name, kind, text):
    """Why `text` can't be the value of the number field `name` (kind: int or float), or None when it can."""
    shown = name.replace("_", "-")
    if not text.strip():
        return f"{shown} is empty: it needs a number."
    try:
        value = kind(text)
    except ValueError:
        if kind is int:
            return f'{shown} is "{text}": it must be a whole number.'
        return f'{shown} is "{text}": it must be a number, with a dot for decimals (e.g. 1.5).'
    if not math.isfinite(value):
        return f'{shown} is "{text}": it must be a number.'
    return None


def number_fields(environment):
    """The custom parameters that hold a number, as {field name: int or float}."""
    try:
        names = list(ui_extra_args_dict())
    except Exception:  # noqa: BLE001  (a parser problem must not block every Start)
        return {}
    options = vars(environment.parsed_options) if environment.parsed_options else {}
    return {name: type(options[name]) for name in names if type(options.get(name)) in (int, float)}


@start_check
def _numbers_are_numbers(start):
    """Locust turns what was typed into the field's type, and when it can't (1,5 with a comma, a field left
    empty) it answers with a bare server error: the form then only says "An unknown error occurred"."""
    for name, kind in number_fields(start.environment).items():
        if name in start.form:
            problem = number_problem(name, kind, start.form[name])
            if problem:
                return problem
    return None


SANDBOX_GATEWAY = "https://gateway-sandbox-dynamic.rata.id"


@start_check
def _need_host(start):
    """Locust accepts a Start without Host: every user then fails at once and the run stops, with no reason shown.
    The tests have no host of their own (CLAUDE.md rule 2), so Host on the form is where every request goes."""
    if all(getattr(cls, "host", None) for cls in start.user_classes):
        return None
    host = start.text("host")
    if not host:
        return f"Fill in Host: where the test sends its requests (sandbox: {SANDBOX_GATEWAY})."
    if not host.lower().startswith(("http://", "https://")):
        return f'Host is "{host}": it must start with https:// (sandbox: {SANDBOX_GATEWAY}).'
    return None


def accepted(response):
    """In an after_request: "start" when this request started a new run, "edit" when it edited a running one.

    None for any other request, and for a Start or edit that was refused (by a check here or by Locust).
    """
    if request.endpoint != "locust.swarm" or g.get("rata_new_run") is None:
        return None
    answer = response.get_json(silent=True)
    if not isinstance(answer, dict) or not answer.get("success"):
        return None
    return "start" if g.rata_new_run else "edit"


@events.init.add_listener
def _add_checks(environment, web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    @web_ui.app.before_request
    def _check_start():
        if request.endpoint != "locust.swarm":
            return None
        g.rata_new_run = not is_running(environment)
        if not g.rata_new_run:
            return None  # "Edit running load test"
        start = Start(environment, web_ui, request.form)
        for check in _checks:
            try:
                reason = check(start)
            except Exception:  # noqa: BLE001  (a broken check must not block every Start)
                logger.exception("Start check %s failed and was skipped", getattr(check, "__name__", check))
                continue
            if reason:
                g.rata_new_run = None  # refused: neither a start nor an edit
                return jsonify({"success": False, "host": environment.host, "message": reason})
        return None
