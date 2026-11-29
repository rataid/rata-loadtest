"""vm/supervisor.py and vm/locust_state_hook.py: how the supervisor reads what Locust is doing.

The supervisor's loop itself (new commits, restarts) is checked with real processes in tools/check_vm.py.
"""

import os
import types

import pytest
from helpers import load_file


@pytest.fixture
def supervisor(tmp_path, monkeypatch):
    """(the supervisor module, the state file it reads), with a 100 s wait after a test."""
    monkeypatch.setenv("LOCUST_STATE_FILE", str(tmp_path / "state"))
    monkeypatch.setenv("RESTART_GRACE_SECONDS", "100")
    return load_file("vm/supervisor.py", "supervisor_under_test"), tmp_path / "state"


@pytest.mark.parametrize("state, running", [
    ("ready 0", False), ("stopped 0", False), ("stopped 4", False),
    ("spawning 0", True),                     # Start was pressed, no user yet
    ("running 3", True), ("cleanup 2", True), ("stopping 1", True),
    ("running 0", False),
])
def test_is_a_test_running(supervisor, state, running):
    module, state_file = supervisor
    state_file.write_text(state + "\n")
    assert module.test_running() is running


@pytest.mark.parametrize("state", [None, "", "garbage", "a b c", "running x", "cleanup ?", "running 1.5"])
def test_a_state_it_cannot_read_counts_as_running(supervisor, state):
    # The safe side: a restart must never cut a test off because the state was unclear.
    module, state_file = supervisor
    if state is not None:
        state_file.write_text(state + "\n")
    assert module.test_running() is True


def test_results_are_kept_for_a_while_after_a_test(supervisor):
    module, state_file = supervisor
    assert module.results_kept_until() == 0                    # no test ended since Locust started
    last_stop = state_file.parent / "state.last-stop"
    last_stop.write_text("ended")
    assert module.results_kept_until() == pytest.approx(os.path.getmtime(last_stop) + 100)


def test_the_hook_reports_a_test_from_the_moment_start_is_pressed(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCUST_STATE_FILE", str(tmp_path / "state"))
    hook = load_file("vm/locust_state_hook.py", "state_hook_under_test")
    runner = types.SimpleNamespace(state="ready", user_count=0)

    hook._write_state(runner)
    assert (tmp_path / "state").read_text() == "ready 0\n"

    hook._test["started"] = True           # Start pressed: Locust still says "ready" until the first user spawns
    hook._write_state(runner)
    assert (tmp_path / "state").read_text() == "spawning 0\n"

    runner.state, runner.user_count = "running", 3
    hook._write_state(runner)
    assert (tmp_path / "state").read_text() == "running 3\n"

    hook._test["started"] = False          # the test ended
    runner.state, runner.user_count = "stopped", 0
    hook._write_state(runner)
    assert (tmp_path / "state").read_text() == "stopped 0\n"


def test_the_supervisor_understands_what_the_hook_writes(supervisor, tmp_path, monkeypatch):
    module, state_file = supervisor
    hook = load_file("vm/locust_state_hook.py", "state_hook_for_supervisor")
    runner = types.SimpleNamespace(state="ready", user_count=0)

    hook._write_state(runner)
    assert module.test_running() is False
    hook._test["started"] = True
    hook._write_state(runner)
    assert module.test_running() is True
