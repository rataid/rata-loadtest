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
"""

import logging

import gevent
from locust import events
from locust.runners import STATE_RUNNING, STATE_SPAWNING, WorkerRunner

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
