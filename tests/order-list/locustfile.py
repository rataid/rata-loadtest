"""
Load test: the Order list (sandbox). Read-only.

Each Locust user acts like one staff member on the Order page. It opens the list, then keeps doing what the page
allows, with a pause between actions:
  1 open list     the "all" tab, first page (what /order loads)
  2 status tab    one status tab, first page (/order/<status>)
  3 next page     the next page of the current view (cursor from the last answer)
  4 search        a search text on the current view (sent like the search box, after typing stops)
Every action is the same GraphQL query the frontend sends, `filteredOrders`, with the same selection.

After "orders-actions-per-user" actions (default 20) the user stays idle until the test is stopped.
Nothing is created or changed.

This file is only the flow. Settings, the query and helpers are in _order_list.py; the token field and request
helpers shared with the other tests are in common/ at the repo root.
"""

import random

import gevent
from locust import HttpUser, task

from common import auth_headers, gql_post, report_missing_token, token
from _order_list import (
    ALL_TAB, FILTERED_ORDERS_QUERY, GRAPHQL_TIMEOUT, IDLE_SECONDS, STATUSES,
    log_total_once, order_variables, search_terms, status_where, think_time,
)


class OrderListUser(HttpUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).

    def wait_time(self):
        return think_time(self.opts) if self.has_work() else IDLE_SECONDS

    def on_start(self):
        self.opts = self.environment.parsed_options
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        self.actions = 0
        self.view_where = ALL_TAB  # current tab
        self.search_text = None    # current search
        self.page = 1
        self.end_cursor = None
        self.has_next = False
        if not self.ready:
            # Shown on the results page (Failures tab). The user then stays idle.
            report_missing_token(self.environment)
            return
        # Like the page: the list loads as soon as the user arrives.
        self.open_list()

    # ------------------------------------------------------------------ what the user does

    @task(3)
    def open_list(self):
        """1. Open /order: the 'all' tab, first page."""
        if not self.has_work():
            return self.idle()
        self.view_where, self.search_text, self.page = ALL_TAB, None, 1
        self.fetch("1 open list (all)")

    @task(3)
    def status_tab(self):
        """2. Click a status tab: its first page."""
        if not self.has_work():
            return self.idle()
        status = random.choice(STATUSES)
        self.view_where, self.search_text, self.page = status_where(status), None, 1
        self.fetch(f"2 status tab ({status})")

    @task(2)
    def next_page(self):
        """3. Next page of the current view. At the end (or deep enough), back to the first page."""
        if not self.has_work():
            return self.idle()
        if not self.has_next or self.page >= max(1, self.opts.orders_max_pages):
            return self.open_list()
        self.page += 1
        self.fetch("3 next page", after=self.end_cursor)

    @task(2)
    def search(self):
        """4. Type a search text on the current view."""
        if not self.has_work():
            return self.idle()
        terms = search_terms(self.opts)
        if not terms:
            return self.open_list()
        self.search_text, self.page = random.choice(terms), 1
        self.fetch("4 search")

    # ------------------------------------------------------------------ plumbing

    def has_work(self):
        limit = self.opts.orders_actions_per_user
        return self.ready and (limit <= 0 or self.actions < limit)

    def idle(self):
        gevent.sleep(IDLE_SECONDS)

    def fetch(self, name, after=None):
        """One filteredOrders request for the current view. Keeps the cursor for the next page."""
        self.actions += 1
        variables = order_variables(self.view_where, self.opts.orders_rows, self.search_text, after)
        result = gql_post(self.client, name, FILTERED_ORDERS_QUERY, variables, "filteredOrders",
                          self.auth, GRAPHQL_TIMEOUT)
        if result is None:
            self.has_next = False
            return
        page_info = result.get("pageInfo") or {}
        self.end_cursor = page_info.get("endCursor")
        self.has_next = bool(page_info.get("hasNextPage") and self.end_cursor)
        if self.view_where is ALL_TAB and not self.search_text:
            log_total_once(result, self.opts.orders_rows)
