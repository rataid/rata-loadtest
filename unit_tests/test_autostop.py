"""common/autostop.py: when every user counts as done."""

import types

from common.autostop import all_done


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
