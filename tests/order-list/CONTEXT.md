# Load test context: order-list

Filled in from the code on `dev` (stackboard and rata-dynamic, read 2026-11-26). Numbers marked "unknown" must
come from the PM before a real run.

## 1. Goal

- **Question this test answers:** How does the order list (`filteredOrders`) hold up when many staff open it,
  page through it, switch status tabs and search at the same time? Where does response time start to climb, and
  does anything fail?
- **Why now:** found while looking for a second load test. The code suggests the query does a lot of work per row
  (see "Why it is load-sensitive" below); no incident yet.
- **Ticket / PR:** none (existing behavior)

## 2. Flow under test

- **Code to test (repo + branch, or PR):** stackboard `dev`, rata-dynamic `dev` (existing behavior)
- **Already deployed to the test environment?** yes, assuming sandbox runs `dev`
- **User action:** open Order (`/order`, "all" tab, 10 rows), then any of: switch to a status tab
  (`/order/<status>`), go to the next page, type in the search box (sent 500 ms after typing stops), change rows
  per page (5, 10, 20, 50, 100).
- **Where in the frontend (stackboard):**
  - `src/features/order/pages/list.route.tsx` (`ordersArgs`, `orderListLoader`)
  - `src/features/order/components/list.tsx` (search sends `query: q`)
  - `src/models/order/gql/filtered-orders.query.gql` (the query, very deep selection)
  - `src/nui/pagination/store.tsx` (next page = same args + `after: pageInfo.endCursor`),
    `src/nui/pagination/components/header.tsx` (search debounce 500 ms), `src/nui/pagination/config.tsx`
    (page sizes 5/10/20/50/100, default 10)
- **Where in the backend (rata-dynamic):**
  - `apps/sale/src/order/order.resolver.ts` `filteredOrders` → `order.service.ts` `filtered`
  - per-row fields: `orderItems`, `orderPayments`, `refunds`, `isOrderCancellable` (no DataLoader in sale);
    federated `customer` (customer subgraph), `unit` (auth/base), `product` and `medias`/`avatar` `url`
    (base subgraph, one lookup and one signed URL per row)
  - search: Meilisearch (`limit: 500`), matched ids go into `id IN (...)`
- **Requests, in order:** every step is the same query with different variables.

| Step | Method | Host / endpoint | Operation / path | Auth | Notes |
|---|---|---|---|---|---|
| open list | POST | gateway `/graphql` | `FilteredOrders` | Bearer | `first: 10`, `orderBy: [{orderDate: desc}, {createdAt: desc}]`, `where.status.in` = statuses the user may list |
| status tab | POST | gateway `/graphql` | `FilteredOrders` | Bearer | `where.status.equals` = `DRAFT` / `WF_PAYMENT` / `NEW` / `COMPLETED` / `CANCELED` / `PAYMENT_TROUBLED` |
| next page | POST | gateway `/graphql` | `FilteredOrders` | Bearer | same variables + `after: <pageInfo.endCursor>` |
| search | POST | gateway `/graphql` | `FilteredOrders` | Bearer | same variables + `query: "<text>"` |

- **Anything the frontend changes before sending:** "all" tab sends `status in [statuses the user has
  order.order.<status>.list permission for]`; the test sends all six (the backend still applies the user's
  permissions). Filters (unit, partner, payment scheme) exist but are not part of this test.

## 3. Load model

| Item | Value | Source |
|---|---|---|
| Users at the same time (peak) | unknown | PM |
| Actions per user | open list, then a mix of tab / next page / search | code (what the page allows); mix is an assumption |
| Parallel requests per user | 1 | code (one query at a time per page) |
| Payload size | small request; response grows with rows per page (10 default, up to 100) | code |
| Think time between actions | unknown; assumption 3-10 s | PM / team |
| Repeat per user (once, or until stopped) | repeat until stopped (read-only) | assumption |

- **Cases to run** (small → full), until the PM gives numbers:
  - A: 1 user, rows 10, all actions — baseline response time per action.
  - B: 1 user, rows 100 — cost of a big page.
  - C: 5 → 10 → 20 users, rows 10, ramp 1 user/s — find where p95 climbs. Replace with the PM's peak.

## 4. Environment and limits

- **Environment:** sandbox
- **Base host (Locust "Host"):** https://gateway-sandbox-dynamic.rata.id
- **Other hosts the test calls:** none
- **Known limits:** subgraph request timeout 60 s (`server.requestTimeout`); no rate limiting found in the code
- **Auth:** sandbox Stackboard token (`localStorage.getItem('rata.token')`), typed in the form. The user's role
  decides which orders and statuses it may list.
- **Sandbox data:** unknown how many orders sandbox has. With only a few orders the per-row cost doesn't show;
  check `totalCount` in the first run.

## 5. Test data and cleanup

- **Label / prefix for created data:** none, read-only
- **What the test creates:** nothing
- **How to clean up:** nothing to clean up

## 6. Pass / fail

- **Pass when:** unknown target from the team; suggested: 0 failures, p95 per action under 2 s at the PM's peak,
  no pod restarts.
- **What to watch in Grafana:** gateway, sale, customer and base services (CPU, memory, restarts), the sale
  Postgres (connections, slow queries), Meilisearch during search.

## 7. People

- **Runs the Locust VM:** SRE
- **Time slot agreed with:** unknown (Kin, and anyone else load testing sandbox)
- **Reviewer of the generated script:** unknown
