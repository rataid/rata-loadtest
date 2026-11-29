"""
What makes the order list test the order list: its query, sort order, status tabs and default search texts.
The flow itself (what one staff member does) is in locustfile.py; the paging, pauses and the table-* form fields
are shared with the other table tests in common/table.py.

This file starts with "_" so Locust doesn't load it as a test. The locustfile loads it with load_config(__file__)
(common/config.py), so every test can have its own _config.py.
"""

import os

# Copied from stackboard src/models/order/gql/filtered-orders.query.gql.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "filtered_orders.graphql"), encoding="utf-8") as f:
    FILTERED_ORDERS_QUERY = f.read()

# Same values as stackboard: orderBy from src/features/order/pages/list.route.tsx, statuses from the OrderStatus enum.
ORDER_BY = [{"orderDate": "desc"}, {"createdAt": "desc"}]
STATUSES = ["DRAFT", "WF_PAYMENT", "NEW", "COMPLETED", "CANCELED", "PAYMENT_TROUBLED"]
# The "all" tab asks for every status the user may list; the backend still applies the user's permissions.
ALL_TAB = {"status": {"in": STATUSES}}

# The custom parameters this test reads. With OrderListUser ticked, the dashboard shows only these (plus rata-token
# and run-by); a prefix covers every field starting with it (see common/dashboard.py).
FORM_FIELDS = ["table-"]  # every table-* field; single fields also work: "table-rows" or "tableRows"

# Used when table-search-terms is left empty. Replace with real customer names or order refs from sandbox.
DEFAULT_SEARCH_TERMS = ["a", "an", "ri", "08"]


def status_where(status):
    """The `where` of one status tab (/order/<status>)."""
    return {"status": {"equals": status}}
