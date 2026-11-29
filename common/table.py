"""
Shared by the tests that browse a Stackboard list page (a table with cursor paging and a search box).

Stackboard's list queries share one shape: `first` / `after` for paging, `pageInfo { hasNextPage endCursor }` and
`totalCount` in the answer, and many take a search text as `query`. This module has the form fields and the paging
code for all of them; a test adds its own query, filters (tabs) and default search texts.

Import it from a table test (`from common.table import TableUser`). Importing it adds the table fields to the form
once, however many table tests import it. common/__init__.py doesn't import it, so the fields only appear when a
table test is loaded.

  --table-rows              rows per page
  --table-actions-per-user  actions per user, then it is done    0 = repeat until stopped
  --table-think-min / -max  pause between two actions, seconds
  --table-max-pages         how deep a user pages before going back to page 1
  --table-search-terms      search texts                         empty = the test's own
"""

import logging
import random

import gevent
from locust import HttpUser, events

from common.auth import auth_headers, report_missing_token, token
from common.http import gql_post

# (connect, no progress) in seconds. The backend services time out at 60 s.
GRAPHQL_TIMEOUT = (10, 60)
IDLE_SECONDS = 5

logger = logging.getLogger(__name__)
_totals_logged = set()


@events.test_start.add_listener
def _new_run(**_kwargs):
    _totals_logged.clear()  # each run logs its tests' row counts again (another token may see other rows)


@events.init_command_line_parser.add_listener
def _table_fields(parser):
    # choices: the dashboard shows a dropdown with Stackboard's page sizes.
    parser.add_argument("--table-rows", type=int, default=10, choices=[5, 10, 20, 50, 100],
                        help="Table tests, optional: rows per page (Stackboard default 10)")
    parser.add_argument("--table-actions-per-user", type=int, default=20,
                        help="Table tests, optional: actions each user does; then it is done (0 = repeat until stopped)")
    # Float defaults on purpose: the dashboard converts what you type with the type of the default.
    parser.add_argument("--table-think-min", type=float, default=3.0,
                        help="Table tests, optional: shortest pause between two actions of one user, in seconds")
    parser.add_argument("--table-think-max", type=float, default=10.0,
                        help="Table tests, optional: longest pause between two actions of one user, in seconds")
    parser.add_argument("--table-max-pages", type=int, default=5,
                        help="Table tests, optional: how deep a user pages before going back to the first page")
    parser.add_argument("--table-search-terms", type=str, default="",
                        help="Table tests, optional: comma-separated search texts (empty = the test's own, see its README)")


def split_terms(text):
    return [t.strip() for t in (text or "").split(",") if t.strip()]


class TableUser(HttpUser):
    """A user on one list page. Subclasses set the class attributes below and write the tasks (the flow).

    In a task: `if not self.has_work(): return self.idle()`, then `self.show(...)`, `self.show_next_page(...)` or
    `self.show_search(...)`. Each sends one request (one action) and keeps the cursor for the next page.
    """

    abstract = True  # not a test by itself
    form_fields = ["table_"]  # fallback; each test sets its own from FORM_FIELDS in its config file

    query = ""              # the GraphQL query, copied from Stackboard
    field = ""              # its result field, e.g. "filteredOrders"
    order_by = []           # the page's orderBy
    default_search_terms = []

    def wait_time(self):
        if not self.has_work():
            return IDLE_SECONDS
        low = max(0.0, self.opts.table_think_min)
        high = max(low, self.opts.table_think_max)
        return random.uniform(low, high)

    def on_start(self):
        self.opts = self.environment.parsed_options
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        self.actions = 0
        self.view_where = None   # current tab / filter
        self.search_text = None  # current search
        self.page = 1
        self.end_cursor = None
        self.has_next = False
        if not self.ready:
            # Shown on the results page (Failures tab); the user then has nothing to do. On the dashboard Start
            # already refuses an empty token, so this is for runs without it.
            report_missing_token(self.environment)

    # ------------------------------------------------------------------ actions for the tasks

    def has_work(self):
        limit = self.opts.table_actions_per_user
        work = self.ready and (limit <= 0 or self.actions < limit)
        # Read by common/autostop.py: when every user is done, the run stops by itself.
        self.work_done = not work
        return work

    def idle(self):
        """Nothing (more) to do: stay idle. Don't end the user: Locust would start a replacement that does the
        work again (see common/autostop.py)."""
        gevent.sleep(IDLE_SECONDS)

    def show(self, name, where, log_total=False):
        """Open a view (a tab or filter): its first page, no search."""
        self.view_where, self.search_text, self.page = where, None, 1
        result = self.fetch(name)
        if log_total and result is not None:
            self.log_total_once(name, result)

    def show_next_page(self, name):
        """The next page of the current view. False when there is none or the user is deep enough (max pages)."""
        if not self.has_next or self.page >= max(1, self.opts.table_max_pages):
            return False
        self.page += 1
        self.fetch(name, after=self.end_cursor)
        return True

    def show_search(self, name):
        """A search text on the current view, first page. False when there are no search texts."""
        terms = split_terms(self.opts.table_search_terms) or list(self.default_search_terms)
        if not terms:
            return False
        self.search_text, self.page = random.choice(terms), 1
        self.fetch(name)
        return True

    # ------------------------------------------------------------------ plumbing

    def fetch(self, name, after=None):
        """One list request for the current view, as the page sends it. Keeps the cursor for the next page."""
        self.actions += 1
        variables = {"where": self.view_where, "orderBy": self.order_by, "first": max(1, self.opts.table_rows)}
        if self.search_text:
            variables["query"] = self.search_text
        if after:
            variables["after"] = after
        result = gql_post(self.client, name, self.query, variables, self.field, self.auth, GRAPHQL_TIMEOUT)
        if result is None:
            self.has_next = False
            return None
        page_info = result.get("pageInfo") or {}
        self.end_cursor = page_info.get("endCursor")
        self.has_next = bool(page_info.get("hasNextPage") and self.end_cursor)
        return result

    def log_total_once(self, name, result):
        """How many rows this token sees, once per test and run (dashboard: Logs tab): with only a few, the
        per-row cost doesn't show."""
        key = type(self).__name__
        if key not in _totals_logged:
            _totals_logged.add(key)
            logger.info("%s: '%s' has %s rows for this token (%s pages of %s)", key, name,
                        result.get("totalCount"), result.get("totalPages"), self.opts.table_rows)
