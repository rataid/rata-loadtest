"""
A list of the test data the tests created on the target, for a person to review and delete. Nothing is deleted
automatically.

On the dashboard:
  - a "Test data" tab: one row per uploaded file (newest first), with its asset id, storage key and size, and what
    is known about its asset row:
        created                            the file is in the bucket and has its asset row
        missing (step 3 failed)            only the file is in the bucket
        unknown (stopped during step 3)    the file is in the bucket; Stop cut the answer off, so the asset row may
                                           or may not exist
  - "Download Data" → "Download test data CSV (latest run)" and "(all runs)", to hand to whoever deletes them.

Where the list is kept:
  - in memory, for this Locust process (column "Run started" tells the runs apart);
  - and in a CSV file when RATA_TEST_DATA_FILE names one (the VM does, see vm/docker-compose.yml). Every row is
    added to the file as it is made and read back at startup, so a Locust restart or crash doesn't lose the list.
    Rows stay in it after the data was deleted; SRE can empty the file when it is no longer needed.
Without that file the list is gone after a Locust restart, so download the CSV after each run. Leftovers can also be
found by each test's resource key (see the test's README, "After the test").

Uses Locust's documented way to extend the web UI (template args "extended_tabs", "extended_tables",
"extended_csv_files", and "extended_stats" in the /stats/requests answer).
"""

import csv
import io
import json
import logging
import os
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
KEYS = [key for key, _ in COLUMNS]
HEADER = [title for _, title in COLUMNS]
FILE = os.environ.get("RATA_TEST_DATA_FILE", "").strip()

logger = logging.getLogger(__name__)
_records = []  # the rows for the tab: this process's, plus the newest rows of FILE read at startup
_run_started = {"at": ""}
_file = {"usable": bool(FILE), "loaded": False}


def record_upload(test, resource_key, storage_key, size_bytes, asset_id, answered=True):
    """Call once a file reached storage (its PUT succeeded), whatever happened to its asset row.

    `answered` is False when step 3 was cut off (Stop): nobody knows then whether the asset row was made.
    """
    if asset_id:
        row = "created"
    elif answered:
        row = "missing (step 3 failed)"
    else:
        row = "unknown (stopped during step 3)"
    record = {
        "run": _run_started["at"] or time.strftime("%Y-%m-%d %H:%M:%S"),
        "test": test,
        "asset": asset_id or "",
        "row": row,
        "key": storage_key,
        "mb": round(size_bytes / (1024 * 1024), 2),
        "resource": resource_key,
    }
    _records.append(record)
    _save(record)


def _save(record):
    """Add the row to FILE (when one is set). If the file can't be written, say so once and go on in memory."""
    if not _file["usable"]:
        return
    try:
        is_new = not os.path.exists(FILE) or os.path.getsize(FILE) == 0
        with open(FILE, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if is_new:
                writer.writerow(HEADER)
            writer.writerow([record[key] for key in KEYS])
    except OSError as error:
        _file["usable"] = False
        logger.warning("Test data list: can't write %s (%s). It is kept in memory only: download the CSV before "
                       "Locust restarts.", FILE, error)


def _read_file():
    """FILE as (header, rows). A damaged row is left out: an empty line, or a row cut off by a crash in the middle
    of a write."""
    with open(FILE, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return (rows[0] if rows else None), [row for row in rows[1:] if len(row) == len(KEYS)]


def _end_last_line():
    """A row cut off in the middle of a write has no line end: add one, so the next row isn't glued to it."""
    if os.path.getsize(FILE) == 0:
        return
    with open(FILE, "rb+") as f:
        f.seek(-1, os.SEEK_END)
        if f.read(1) not in (b"\n", b"\r"):
            f.write(b"\r\n")


def _load():
    """At startup, read FILE back: its newest rows go on the tab. A file with other columns is set aside."""
    if _file["loaded"] or not _file["usable"]:
        return
    _file["loaded"] = True
    try:
        if not os.path.exists(FILE):
            return
        header, saved = _read_file()
        if header is not None and header != HEADER:
            aside = f"{FILE}.{time.strftime('%Y%m%d-%H%M%S')}.old"
            os.replace(FILE, aside)
            logger.warning("Test data list: %s has other columns than this version. Kept as %s; a new file is "
                           "started.", FILE, aside)
            return
        _end_last_line()
        _records[:0] = [dict(zip(KEYS, row)) for row in saved[-SHOWN_ROWS:]]
        if saved:
            logger.info("Test data list: %s rows from earlier runs read from %s", len(saved), FILE)
    except (OSError, ValueError, csv.Error) as error:
        _file["usable"] = False
        logger.warning("Test data list: can't read %s (%s). It is kept in memory only.", FILE, error)


def _all_rows():
    """Every row, as CSV cells: from FILE when there is one (it has the rows from before a restart too)."""
    if _file["usable"] and os.path.exists(FILE):
        try:
            header, saved = _read_file()
            if header == HEADER:
                return saved
        except (OSError, ValueError, csv.Error):
            pass
    return [[record[key] for key in KEYS] for record in _records]


@events.test_start.add_listener
def _new_run(**_kwargs):
    _run_started["at"] = time.strftime("%Y-%m-%d %H:%M:%S")


@events.init.add_listener
def _add_tab(environment, web_ui=None, **_kwargs):
    _load()
    if web_ui is None:
        return  # headless run: no dashboard

    web_ui.template_args["extended_tabs"] = [{"title": "Test data", "key": TAB}]
    web_ui.template_args["extended_tables"] = [
        {"key": TAB, "structure": [{"key": key, "title": title} for key, title in COLUMNS]}
    ]
    web_ui.template_args["extended_csv_files"] = [
        {"href": f"./{TAB}/csv?run=latest", "title": "Download test data CSV (latest run)"},
        {"href": f"./{TAB}/csv", "title": "Download test data CSV (all runs)"},
    ]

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
        rows = _all_rows()
        latest = request.args.get("run") == "latest"
        if latest and rows:
            # The latest run that made test data: every row with the same "Run started" as the last one.
            rows = [row for row in rows if row[0] == rows[-1][0]]
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(HEADER)
        writer.writerows(rows)
        name = f"test-data-{'latest-run-' if latest else ''}{time.strftime('%Y%m%d-%H%M%S')}.csv"
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})
