"""
Loaded next to the tests by vm/supervisor.py (not a test: it has no user class).

It tells the supervisor what Locust is doing, through two small files:
  - the runner state and user count (STATE_FILE), so the supervisor can tell whether a load test is running
    before it restarts Locust with new tests. Written the moment a test starts or ends, and every few seconds;
  - when a test ends, the time (STATE_FILE + ".last-stop"), so the supervisor can leave the dashboard alone
    for a while after it: the results live in Locust's memory until someone downloads them.
It reads the state inside Locust, so it works even when the dashboard needs a login.
"""
import os
import time

import gevent
from locust import events
from locust.runners import WorkerRunner

STATE_FILE = os.environ.get("LOCUST_STATE_FILE", "/tmp/locust-state")
LAST_STOP_FILE = STATE_FILE + ".last-stop"

_test = {"started": False}  # between Start and the end of the test


def _write_state(runner):
    state = runner.state
    if _test["started"] and state in ("ready", "stopped"):
        # Start was pressed, but Locust hasn't begun spawning yet: for the supervisor a test is running already.
        state = "spawning"
    try:
        with open(STATE_FILE + ".tmp", "w") as f:
            f.write(f"{state} {runner.user_count}\n")
        os.replace(STATE_FILE + ".tmp", STATE_FILE)
    except OSError:
        pass


def _is_local(runner):
    return runner is not None and not isinstance(runner, WorkerRunner)


@events.init.add_listener
def write_state(environment, **_kwargs):
    runner = environment.runner
    if not _is_local(runner):
        return

    def loop():
        while True:
            _write_state(runner)
            gevent.sleep(5)

    gevent.spawn(loop)


@events.test_start.add_listener
def note_start(environment, **_kwargs):
    # Right away, not at the next 5-second round: a restart for new tests must not hit a test that just started.
    _test["started"] = True
    if _is_local(environment.runner):
        _write_state(environment.runner)


@events.test_stop.add_listener
def note_stop(environment, **_kwargs):
    _test["started"] = False
    try:
        with open(LAST_STOP_FILE, "w") as f:
            f.write(f"{time.time()}\n")
    except OSError:
        pass
    if _is_local(environment.runner):
        _write_state(environment.runner)
