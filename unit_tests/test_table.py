"""common/table.py with the order list test: what each action sends, paging, and when a user is done.

No request leaves this process: the GraphQL call is replaced by a fake that answers pages and remembers the
variables it was asked with.
"""

import json

import pytest
from helpers import REPO, load_file
from locust.argument_parser import get_parser
from locust.env import Environment

from common import table


def test_split_terms():
    assert table.split_terms(" a, ,b ,, c d ") == ["a", "b", "c d"]
    assert table.split_terms("") == [] and table.split_terms(None) == []


class FakeBackend:
    """Answers the list query like the backend: `pages` pages, cursor "c1" after page 1, "c2" after page 2, ..."""

    def __init__(self):
        self.pages = 3
        self.asked = []      # (row name, variables) of every request
        self.fail = False

    def __call__(self, client, name, query, variables, field, headers, timeout):
        self.asked.append((name, json.loads(json.dumps(variables))))
        if self.fail:
            return None      # gql_post recorded a failure
        page = int((variables.get("after") or "c0")[1:]) + 1
        return {"totalCount": 25, "totalPages": self.pages,
                "pageInfo": {"hasNextPage": page < self.pages, "endCursor": f"c{page}"}}

    @property
    def last(self):
        return self.asked[-1][1]


@pytest.fixture
def order_list(monkeypatch):
    """(start a user with these command line settings, the fake backend, the test's _config)."""
    locustfile = f"{REPO}/tests/order-list/locustfile.py"
    module = load_file("tests/order-list/locustfile.py", "order_list_under_test")
    backend = FakeBackend()
    monkeypatch.setattr(table, "gql_post", backend)
    module.OrderListUser.host = "http://gateway.test"   # the runner sets this from the Host field at Start
    failures = []

    def user(*settings, token="token"):
        args = ["-f", locustfile, "--host", "http://gateway.test", "--rata-token", token, *settings]
        environment = Environment(host="http://gateway.test", parsed_options=get_parser().parse_args(args=args))
        environment.events.request.add_listener(
            lambda request_type, name, exception=None, **_: failures.append((request_type, name)) if exception else None)
        started = module.OrderListUser(environment)
        started.on_start()
        return started

    backend.failures = failures
    return user, backend, module.config


def test_arriving_opens_the_list_like_the_page(order_list):
    user, backend, config = order_list
    user("--table-rows", "20")
    assert backend.asked == [("1 open list (all)", {"where": config.ALL_TAB, "orderBy": config.ORDER_BY, "first": 20})]


def test_next_page_sends_the_cursor_of_the_last_answer(order_list):
    user, backend, config = order_list
    staff = user("--table-max-pages", "5")
    assert staff.show_next_page("3 next page") and backend.last["after"] == "c1"
    assert staff.show_next_page("3 next page") and backend.last["after"] == "c2"
    assert not staff.show_next_page("3 next page")       # page 3 of 3 was the last
    assert len(backend.asked) == 3 and staff.page == 3


def test_paging_stops_at_table_max_pages(order_list):
    user, backend, config = order_list
    backend.pages = 100
    staff = user("--table-max-pages", "2")
    assert staff.show_next_page("3 next page")
    assert not staff.show_next_page("3 next page")       # deep enough
    assert len(backend.asked) == 2


def test_a_new_view_starts_at_its_first_page(order_list):
    user, backend, config = order_list
    staff = user()
    staff.show_next_page("3 next page")
    staff.show("2 status tab (NEW)", config.status_where("NEW"))
    assert backend.last == {"where": {"status": {"equals": "NEW"}}, "orderBy": config.ORDER_BY, "first": 10}
    assert staff.page == 1


def test_search_keeps_the_view_and_restarts_paging(order_list):
    user, backend, config = order_list
    staff = user("--table-search-terms", "budi")
    staff.show("2 status tab (NEW)", config.status_where("NEW"))
    staff.show_next_page("3 next page")

    assert staff.show_search("4 search")
    assert backend.last == {"where": {"status": {"equals": "NEW"}}, "orderBy": config.ORDER_BY, "first": 10,
                            "query": "budi"}
    # The next page of a search result keeps the search text.
    assert staff.show_next_page("3 next page")
    assert (backend.last["query"], backend.last["after"]) == ("budi", "c1")
    # Opening a view clears the search.
    staff.show("1 open list (all)", config.ALL_TAB)
    assert "query" not in backend.last


def test_search_texts_typed_or_the_tests_own(order_list):
    user, backend, config = order_list
    staff = user("--table-search-terms", " ani , budi ")
    for _ in range(20):
        staff.show_search("4 search")
    assert {variables["query"] for name, variables in backend.asked if name == "4 search"} == {"ani", "budi"}

    staff = user()                                        # field left empty: the test's defaults
    staff.show_search("4 search")
    assert backend.last["query"] in config.DEFAULT_SEARCH_TERMS


def test_no_paging_after_a_failed_request(order_list):
    user, backend, config = order_list
    staff = user()
    backend.fail = True
    staff.show("2 status tab (NEW)", config.status_where("NEW"))
    assert not staff.show_next_page("3 next page")       # the old cursor belongs to another view


def test_a_user_is_done_after_its_actions(order_list):
    user, backend, config = order_list
    staff = user("--table-actions-per-user", "3")
    assert staff.has_work() and not staff.work_done      # arriving was action 1
    staff.status_tab()
    staff.open_list()
    assert staff.actions == 3 and not staff.has_work() and staff.work_done
    assert staff.wait_time() == table.IDLE_SECONDS

    forever = user("--table-actions-per-user", "0")      # 0: repeat until stopped
    for _ in range(50):
        forever.open_list()
    assert forever.has_work() and not forever.work_done


def test_tasks_fall_back_to_the_list(order_list):
    user, backend, config = order_list
    backend.pages = 1
    staff = user("--table-search-terms", " , ")
    staff.default_search_terms = []
    asked_before = len(backend.asked)
    staff.next_page()        # there is no next page
    staff.search()           # there are no search texts
    assert [name for name, _ in backend.asked[asked_before:]] == ["1 open list (all)", "1 open list (all)"]


def test_think_time_is_between_min_and_max(order_list):
    user, backend, config = order_list
    staff = user("--table-think-min", "2", "--table-think-max", "4")
    assert all(2 <= staff.wait_time() <= 4 for _ in range(50))
    swapped = user("--table-think-min", "5", "--table-think-max", "1")   # max below min: min is used
    assert swapped.wait_time() == 5


def test_without_a_token_nothing_is_sent(order_list):
    user, backend, config = order_list
    staff = user(token="")
    assert backend.asked == [] and backend.failures == [("SETUP", "token missing")]
    assert not staff.has_work() and staff.work_done
