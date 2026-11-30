"""common/autostop.py: when every user counts as done, and what Locust's page is told while a run stops."""

import json
import types

import pytest
from locust import User
from locust.env import Environment

from common import autostop
from common.autostop import all_done, for_the_page


def runner(*users):
    """A runner with these users; None stands for a user that has just ended (its greenlet has no user any more)."""
    greenlets = [types.SimpleNamespace(args=(user,) if user is not None else ()) for user in users]
    return types.SimpleNamespace(user_greenlets=greenlets)


DONE = types.SimpleNamespace(work_done=True)
BUSY = types.SimpleNamespace(work_done=False)
NEVER_SAYS = types.SimpleNamespace()   # a user class that doesn't set work_done


def test_all_done():
    assert all_done(runner(DONE, DONE)) is True
    assert all_done(runner(DONE, BUSY)) is False
    assert all_done(runner(DONE, NEVER_SAYS)) is False
    assert all_done(runner(DONE, None)) is True


def test_no_users_is_not_done():
    # Nothing to wait for is not the same as finished: a run without users is left alone.
    assert all_done(runner()) is False
    assert all_done(runner(None)) is False


def stats(state, **more):
    """Locust's stats answer, as text, with this state."""
    return json.dumps({"state": state, "user_count": 3, "stats": [], **more})


def test_cleanup_is_given_as_running():
    assert json.loads(for_the_page(stats("cleanup"))) == {"state": "running", "user_count": 3, "stats": []}


@pytest.mark.parametrize("state", ["ready", "spawning", "running", "stopped", "stopping", "missing"])
def test_other_states_are_left_alone(state):
    assert for_the_page(stats(state)) is None


def test_a_request_named_cleanup_is_not_the_state():
    assert for_the_page(stats("running", stats=[{"name": "cleanup", "state": "cleanup"}])) is None


@pytest.mark.parametrize("text", ["", "cleanup", '["cleanup"]', '{"state": "cleanup"', "<html>cleanup</html>"])
def test_text_that_is_not_a_stats_answer_is_left_alone(text):
    assert for_the_page(text) is None


class SomeUser(User):
    pass


@pytest.fixture
def dashboard(monkeypatch):
    """Locust's own page app with this module's addition: (runner, a client to ask it like the page does)."""
    monkeypatch.setattr("sys.argv", ["locust"])  # the page reads Locust's options from the command line, not pytest's
    environment = Environment(user_classes=[SomeUser])
    runner = environment.create_local_runner()
    web_ui = environment.create_web_ui("127.0.0.1", 0, delayed_start=True)  # no server: asked directly
    autostop._tell_the_page(web_ui=web_ui)
    yield runner, web_ui.app.test_client()
    runner.quit()


def test_the_page_is_never_given_cleanup(dashboard):
    runner, page = dashboard
    runner.update_state("cleanup")  # where a stopping run is for a moment
    answer = page.get("/stats/requests")
    assert answer.get_json()["state"] == "running"
    assert int(answer.headers["Content-Length"]) == len(answer.get_data())
    # Locust keeps its answer for 2 s and gives the same one again: still not "cleanup".
    assert page.get("/stats/requests").get_json()["state"] == "running"


@pytest.mark.parametrize("state", ["ready", "spawning", "running", "stopped"])
def test_the_page_is_given_every_other_state_as_it_is(dashboard, state):
    runner, page = dashboard
    runner.update_state(state)
    assert page.get("/stats/requests").get_json()["state"] == state


def test_only_the_stats_answer_is_changed(dashboard):
    runner, page = dashboard
    runner.update_state("cleanup")
    assert page.get("/stats/requests/csv").status_code == 200  # another answer of the page: not touched, not broken


def test_a_run_without_dashboard_needs_nothing():
    assert autostop._tell_the_page(web_ui=None) is None
