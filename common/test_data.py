"""
A list of the test data the tests created on the target, for a person to review and delete. Nothing is deleted
automatically.

On the dashboard:
  - a "Test data" tab: one row per uploaded file (newest first), with its asset id, storage key and size, and
    whether its asset row exists ("missing" = the file is in the bucket but step 3 failed, so only the bucket has it);
  - "Download Data" → "Download test data CSV": every row, to hand to whoever deletes them.

The list covers every run since this Locust process started (column "run" = when that run started). It lives in
memory: after a Locust restart it starts empty, so download the CSV after each run. Leftovers can also be found by
each test's resource key (see the test's README, "After the test").

Uses Locust's documented way to extend the web UI (template args "extended_tabs", "extended_tables",
"extended_csv_files", and "extended_stats" in the /stats/requests answer).
"""

import csv
import io
import json
import time

from flask import Response, request
from locust import events

TAB = "test-data"
SHOWN_ROWS = 500  # newest rows on the tab; the CSV has all of them

COLUMNS = [  # (key, title)
    ("run", "Run started"),
    ("test", "Test"),
    ("asset", "Asset id"),
    ("row", "Asset row"),
    ("key", "Storage key"),
    ("mb", "Size (MB)"),
    ("resource", "Resource key"),
]

_records = []
_run_started = {"at": ""}


def record_upload(test, resource_key, storage_key, size_bytes, asset_id):
    """Call after a file reached storage (its PUT succeeded), whether or not its asset row was created."""
    _records.append({
        "run": _run_started["at"] or time.strftime("%Y-%m-%d %H:%M:%S"),
        "test": test,
        "asset": asset_id or "",
        "row": "created" if asset_id else "missing (step 3 failed)",
        "key": storage_key,
        "mb": round(size_bytes / (1024 * 1024), 2),
        "resource": resource_key,
    })


@events.test_start.add_listener
def _new_run(**_kwargs):
    _run_started["at"] = time.strftime("%Y-%m-%d %H:%M:%S")


@events.init.add_listener
def _add_tab(environment, web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    web_ui.template_args["extended_tabs"] = [{"title": "Test data", "key": TAB}]
    web_ui.template_args["extended_tables"] = [
        {"key": TAB, "structure": [{"key": key, "title": title} for key, title in COLUMNS]}
    ]
    web_ui.template_args["extended_csv_files"] = [{"href": f"./{TAB}/csv", "title": "Download test data CSV"}]

    @web_ui.app.after_request
    def _add_rows(response):
        if request.endpoint != "locust.request_stats" or response.mimetype != "application/json":
            return response
        try:
            data = response.get_json()
            data["extended_stats"] = [{"key": TAB, "data": list(reversed(_records[-SHOWN_ROWS:]))}]
            response.set_data(json.dumps(data))
        except Exception:  # noqa: BLE001  (the dashboard must keep working)
            pass
        return response

    @web_ui.app.route(f"/{TAB}/csv")
    @web_ui.auth_required_if_enabled  # same login as the dashboard, when one is set
    def _csv():
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([title for _, title in COLUMNS])
        for record in _records:
            writer.writerow([record[key] for key, _ in COLUMNS])
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=test-data-{stamp}.csv"})
