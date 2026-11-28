"""
Settings, the query and helpers for the order list test.
The flow itself (what one staff member does) is in locustfile.py.

This file starts with "_" so Locust doesn't load it as a test, and is named after the test folder so it can't clash
with another test's helper file (Python imports a module name only once).
"""

import logging
import os
import random

from locust import events

# (connect, no progress) in seconds. The backend services time out at 60 s.
GRAPHQL_TIMEOUT = (10, 60)
IDLE_SECONDS = 5

# Copied from stackboard src/models/order/gql/filtered-orders.query.gql.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "filtered_orders.graphql"), encoding="utf-8") as f:
    FILTERED_ORDERS_QUERY = f.read()

# Same values as stackboard: orderBy from src/features/order/pages/list.route.tsx, statuses from the OrderStatus enum.
ORDER_BY = [{"orderDate": "desc"}, {"createdAt": "desc"}]
STATUSES = ["DRAFT", "WF_PAYMENT", "NEW", "COMPLETED", "CANCELED", "PAYMENT_TROUBLED"]
# The "all" tab asks for every status the user may list; the backend still applies the user's permissions.
ALL_TAB = {"status": {"in": STATUSES}}

logger = logging.getLogger(__name__)
_total_logged = False


@events.init_command_line_parser.add_listener
def _settings(parser):
    # The token field (--rata-token) comes from common/.
    parser.add_argument("--orders-rows", type=int, default=10,
                        help="Rows per page: 5, 10, 20, 50 or 100 (Stackboard default 10)")
    parser.add_argument("--orders-actions-per-user", type=int, default=20,
                        help="Actions each user does, then it stays idle (0 = repeat until stopped)")
    # Float defaults on purpose: the dashboard converts what you type with the type of the default.
    parser.add_argument("--orders-think-min", type=float, default=3.0,
                        help="Shortest pause between two actions of one user, in seconds")
    parser.add_argument("--orders-think-max", type=float, default=10.0,
                        help="Longest pause between two actions of one user, in seconds")
    parser.add_argument("--orders-max-pages", type=int, default=5,
                        help="How deep a user pages before going back to the first page")
    parser.add_argument("--orders-search-terms", type=str, default="a,an,ri,08",
                        help="Comma-separated search texts; use real customer names or order refs from sandbox")


def status_where(status):
    """The `where` of one status tab (/order/<status>)."""
    return {"status": {"equals": status}}


def think_time(opts):
    """A random pause between two actions, within the think-min / think-max settings."""
    low = max(0.0, opts.orders_think_min)
    high = max(low, opts.orders_think_max)
    return random.uniform(low, high)


def search_terms(opts):
    return [t.strip() for t in (opts.orders_search_terms or "").split(",") if t.strip()]


def order_variables(where, rows, search_text=None, after=None):
    """filteredOrders variables, as the list page sends them."""
    variables = {"where": where, "orderBy": ORDER_BY, "first": max(1, rows)}
    if search_text:
        variables["query"] = search_text
    if after:
        variables["after"] = after
    return variables


def log_total_once(result, rows):
    """Log how many orders the token sees on sandbox, once: with only a few, the per-row cost doesn't show."""
    global _total_logged
    if not _total_logged:
        _total_logged = True
        logger.info("order-list: the 'all' tab has %s orders for this token (%s pages of %s rows)",
                    result.get("totalCount"), result.get("totalPages"), rows)
