"""
Stops a run by itself once every user has finished its work.

Each test gives a user a fixed amount of work (CLAUDE.md rule 5). When it is done, the user sets
`self.work_done = True` and stays idle. Locust would keep such a run "running" until someone presses Stop: the
dashboard's "Load test running" bar stays up, and the VM waits with loading new tests. So this module watches the
users: once the ramp-up is complete and every user has `work_done`, it stops the run, like pressing Stop.

Why a finished user stays idle instead of ending (Locust's StopUser): while ramping up, and on every "Edit running
load test", Locust starts users until as many are alive as were asked for. A user that ended would be replaced, and
the replacement would do the work again (an upload test would upload its files again).

A run that repeats until stopped (upload-batches-per-user 0, table-actions-per-user 0) never finishes: Stop or Run
time ends it. A user class that never sets `work_done` is never stopped by this module either.

Locust's page has to notice such a stop too. It asks for the stats every 2 s, but only while the state it got last
is "spawning" or "running". A run that stops without the page's Stop button (here, or at its Run time) is in
"cleanup" for a moment on its way to "stopped". A page that asks in that moment gets "cleanup" and never asks
again: it shows CLEANUP with a Stop button until someone reloads it, though the run has ended (seen on the VM,
2026-11-30). It is likely, not rare: the moment is longest for the first stop after Locust starts (about 50 ms),
and the page asks in step with the check below (both every 2 s, counted from Start). So the page is given
"running" for that moment (`for_the_page`); it asks again and gets "stopped".
"""

import json
import logging

import gevent
from flask import request
from locust import events
from locust.runners import STATE_CLEANUP, STATE_RUNNING, STATE_SPAWNING, WorkerRunner

CHECK_SECONDS = 2
GIVE_UP_SECONDS = 300  # a Start that never got as far as starting users

logger = logging.getLogger(__name__)
_watcher = {"greenlet": None}


def all_done(runner):
    """True when there are users and every one of them has finished its work."""
    users = []
    for greenlet in runner.user_greenlets:
        try:
            users.append(greenlet.args[0])
        except IndexError:  # a user that has just ended
            continue
    return bool(users) and all(getattr(user, "work_done", False) for user in users)


@events.test_start.add_listener
def _watch(environment, **_kwargs):
    runner = environment.runner
    if runner is None or isinstance(runner, WorkerRunner):
        return
    if _watcher["greenlet"] is not None:
        _watcher["greenlet"].kill(block=False)  # the watcher of an earlier run

    def watch():
        waited, was_active = 0, False
        while True:
            gevent.sleep(CHECK_SECONDS)
            waited += CHECK_SECONDS
            state = runner.state
            if state in (STATE_SPAWNING, STATE_RUNNING):
                was_active = True
                # STATE_RUNNING: the ramp-up is complete, so no user is still to come.
                if state == STATE_RUNNING and all_done(runner):
                    logger.info("Every user has finished its work: stopping the run")
                    runner.stop()
                    return
            elif was_active or waited >= GIVE_UP_SECONDS:
                return  # the run ended some other way (Stop, Run time), or never started

    _watcher["greenlet"] = gevent.spawn(watch)


def for_the_page(stats):
    """Locust's stats answer (JSON text) as its page should get it; None when there is nothing to change."""
    if STATE_CLEANUP not in stats:
        return None
    try:
        report = json.loads(stats)
    except ValueError:
        return None
    if not isinstance(report, dict) or report.get("state") != STATE_CLEANUP:
        return None  # e.g. a request that is named "cleanup"
    report["state"] = STATE_RUNNING
    return json.dumps(report)


@events.init.add_listener
def _tell_the_page(web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    @web_ui.app.after_request
    def _after(response):
        try:
            if request.endpoint == "locust.request_stats" and not response.direct_passthrough:
                stats = for_the_page(response.get_data(as_text=True))
                if stats is not None:
                    response.set_data(stats)
        except Exception:  # noqa: BLE001  (the dashboard must keep working)
            pass
        return response
