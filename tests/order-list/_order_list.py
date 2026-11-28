"""
What makes the order list test the order list: its query, sort order, status tabs and default search texts.
The flow itself (what one staff member does) is in locustfile.py; the paging, pauses and the table-* form fields
are shared with the other table tests in common/table.py.

This file starts with "_" so Locust doesn't load it as a test, and is named after the test folder so it can't clash
with another test's helper file (Python imports a module name only once).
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

# Used when table-search-terms is left empty. Replace with real customer names or order refs from sandbox.
DEFAULT_SEARCH_TERMS = ["a", "an", "ri", "08"]


def status_where(status):
    """The `where` of one status tab (/order/<status>)."""
    return {"status": {"equals": status}}
