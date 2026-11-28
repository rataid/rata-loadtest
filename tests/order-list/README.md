# Locust load test: Order list (sandbox)

`locustfile.py` simulates staff using the Order page at the same time. It is **read-only**: nothing is created or
changed, so there is nothing to clean up.

Each Locust user opens the list, then keeps doing what the page allows, with a pause between actions:

| Row | What the user does | Request |
|---|---|---|
| `1 open list (all)` | opens `/order` (all tabs, first page) | `filteredOrders`, `where.status.in` = all six statuses |
| `2 status tab (<STATUS>)` | clicks a status tab | `filteredOrders`, `where.status.equals` = that status |
| `3 next page` | goes to the next page of the current view | same variables + `after` (cursor from the last answer) |
| `4 search` | types in the search box | same variables + `query` |

Every request is the same query the frontend sends, with the same fields: `filtered_orders.graphql`, copied from
stackboard `src/models/order/gql/filtered-orders.query.gql` (`dev`, commit `0ff355629f`). If the frontend changes
that file, copy it again.

**Why this page:** for every order row, the backend loads the items, payments, refunds and the "can cancel"
check one by one, then the customer, unit, products and signed image URLs from other services. One page of 10
rows is many database queries; 100 rows is many more. The test shows how that holds up with many users.

The four actions are tasks in the class picker (⚙ next to `OrderListUser`). Their weights are 3 : 3 : 2 : 2
(open list and status tab more often than paging and search). Untick one to leave it out of a run.

## Before the test

- **Script:** on the Locust VM set up as in [vm/README.md](../../vm/README.md), `master` is loaded by itself.
- **Only this test should run.** Under **User classes**, tick only `OrderListUser`.
- **Time slot:** agree on one with Kin (and anyone else load testing sandbox), so results don't mix.
- **Token:** on sandbox Stackboard, DevTools → Console → `localStorage.getItem('rata.token')`. Use an account
  that can see every order status (e.g. an admin), otherwise the tabs it can't list fail. Type it into the
  Locust form only; never into chat, files, the Docker command or environment.
- **Sandbox data:** the console log shows `OrderListUser: '1 open list (all)' has N rows for this token` on the first
  answer. With only a few orders the per-row cost doesn't show; note N in the report.

## Start a case in the Locust dashboard

- **Host:** `https://gateway-sandbox-dynamic.rata.id` (type it in; the script has no default host).
- **Number of users / Ramp up:** see the cases below.
- **Custom parameters:**

| Parameter | Default | Meaning |
|---|---|---|
| `rata-token` | empty | Bearer token (shared with the other tests) |
| `table-rows` | 10 | Rows per page: 5, 10, 20, 50 or 100 (Stackboard default 10) |
| `table-actions-per-user` | 20 | Actions per user, then it stays idle. 0 = repeat until stopped |
| `table-think-min` / `table-think-max` | 3 / 10 | Pause between two actions of one user, in seconds (random in between) |
| `table-max-pages` | 5 | How deep a user pages before going back to the first page |
| `table-search-terms` | empty = `a,an,ri,08` | Comma-separated search texts. Empty uses this test's defaults (`DEFAULT_SEARCH_TERMS` in `_order_list.py`); type real customer names or order refs from sandbox |

This test reads only `rata-token` and the `table-*` fields (help text starts with "Table tests"; shared with any
other table test, see `common/table.py`). The form also shows the other tests' fields, which don't affect it.

With the defaults, one user sends 20 requests over about 2 minutes and then idles. For a steady load over a
fixed time, set `table-actions-per-user` to 0 and use **Run time** (Advanced options), e.g. 10 minutes.

## Cases

The number of staff using the order list at the same time is **unknown**: ask the PM, then replace case C.

| Case | Users | Ramp up | `table-rows` | Checks |
|---|---|---|---|---|
| A. Baseline | 1 | 1/s | 10 | Normal response time per action, with no other load |
| B. Big page | 1 | 1/s | 100 | Cost of the largest page size |
| C. Many users | 5, then 10, then 20 | 1/s | 10 | Where p95 starts to climb. Use the PM's peak as the last step |

For C, use `table-actions-per-user` 0 and a fixed **Run time** (e.g. 5 minutes per step), so every step has the
same length. Write down the start and end time of every case.

## What to read in Locust

| Row | Good |
|---|---|
| `1 open list (all)` | No failures; p95 steady as users increase |
| `2 status tab (…)` | One row per status. A slow status usually has more orders or heavier rows |
| `3 next page` | Close to `1 open list`. Much slower means deep pages cost more |
| `4 search` | Search goes through Meilisearch first; compare with `1 open list` |

- Compare p95 between cases A and C: that's the effect of other users.
- Read the rows, not only **Aggregated**.
- Check the **Failures** tab, and download the report (Download Data) after each case.

### Failures and what they mean

| Failure | Cause |
|---|---|
| `token missing` | The token field was empty. Stop, paste a token, start again. |
| `Unauthorized` / a permission message | Token expired, or the account can't list that status. Use a fresh token from an admin account. |
| `no filteredOrders in the answer` | The backend answered without data (and without an error message). |
| `status 502` / `status 504` | Gateway or a service overloaded or timed out. This is what the test is looking for: note the case and user count. |
| `no response: ReadTimeout …` | No answer for 60 s. The request hung. |
| `no response: ConnectionError …` | The connection was refused or dropped. |
| `status 429`, or `status 403` with a Cloudflare page title | Cloudflare is blocking the test traffic (all from one VM IP). Ask SRE to allow the VM's IP. |

## What to watch in Grafana

Note the normal values for a few minutes before you start:

| Service | Watch | Bad sign |
|---|---|---|
| `gateway` | CPU, request latency | Latency climbs as users increase |
| `sale` (runs `filteredOrders`) | CPU, memory, pod restarts | CPU pinned, a restart |
| `customer`, `base`, `auth` (federated fields, image URLs) | CPU, memory | One of them climbing more than `sale` |
| Sale database (Postgres) | Connections, slow queries | Connections near the limit, many slow queries |
| Meilisearch | CPU, latency | Only during search |

For the report, set the Grafana time range to the test window and take one screenshot per case.

## Rehearsal on your own machine

```powershell
.\run-local.ps1 -Test order-list        # Windows
```
```bash
TEST=order-list ./run-local.sh          # macOS / Linux
```

Open `http://localhost:8089`, type the Host and your token, then run 1 user with the defaults. It sends 20 read
requests to sandbox in about 2 minutes. Check every row is green and note N from the log.

There is no dry run (`_dryrun_test.py`) for this test: it only reads, so the rules don't require one. Ask if you
want one added.

## Report template

| Case | Users | Rows | Orders in "all" (N) | Requests | Failures | p95 open list | p95 next page | p95 search | `sale` CPU | DB connections | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 1 | 10 | | | | | | | | | |
| B | 1 | 100 | | | | | | | | | |
| C | 5 / 10 / 20 | 10 | | | | | | | | | |
