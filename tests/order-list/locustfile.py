"""
Load test: the Order list (sandbox). Read-only.

Each Locust user acts like one staff member on the Order page. It opens the list, then keeps doing what the page
allows, with a pause between actions:
  1 open list     the "all" tab, first page (what /order loads)
  2 status tab    one status tab, first page (/order/<status>)
  3 next page     the next page of the current view (cursor from the last answer)
  4 search        a search text on the current view (sent like the search box, after typing stops)
Every action is the same GraphQL query the frontend sends, `filteredOrders`, with the same selection.

After "table-actions-per-user" actions (default 20) the user is done and stays idle; when every user is done, the
run stops by itself (common/autostop.py). Nothing is created or changed.

This file is only the flow. The order list specifics are in _config.py; paging, pauses and the table-* form
fields are shared with other table tests in common/table.py; the token field is in common/.
"""

import random

from locust import task

from common.table import TableUser
from common.config import load_config

config = load_config(__file__)  # this folder's _config.py: what makes this test this test


class OrderListUser(TableUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).
    query = config.FILTERED_ORDERS_QUERY
    field = "filteredOrders"
    order_by = config.ORDER_BY
    default_search_terms = config.DEFAULT_SEARCH_TERMS
    form_fields = config.FORM_FIELDS

    def on_start(self):
        super().on_start()
        if self.ready:
            # Like the page: the list loads as soon as the user arrives.
            self.open_list()

    @task(3)
    def open_list(self):
        """1. Open /order: the 'all' tab, first page."""
        if not self.has_work():
            return self.idle()
        self.show("1 open list (all)", config.ALL_TAB, log_total=True)

    @task(3)
    def status_tab(self):
        """2. Click a status tab: its first page."""
        if not self.has_work():
            return self.idle()
        status = random.choice(config.STATUSES)
        self.show(f"2 status tab ({status})", config.status_where(status))

    @task(2)
    def next_page(self):
        """3. Next page of the current view. At the end (or deep enough), back to the first page."""
        if not self.has_work():
            return self.idle()
        if not self.show_next_page("3 next page"):
            self.open_list()

    @task(2)
    def search(self):
        """4. Type a search text on the current view."""
        if not self.has_work():
            return self.idle()
        if not self.show_search("4 search"):
            self.open_list()
