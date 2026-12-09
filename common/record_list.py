"""
A list of rows shown on its own dashboard tab, with CSV downloads, kept across Locust restarts in a CSV file.

Used by the "Test data" tab (common/test_data.py: what the tests created, for cleanup) and the "Downloads" tab
(common/download_log.py: every file a download test opened), and the "Failed requests" tab (common/failure_log.py).
Each list:
  - shows its newest rows on its tab (newest first, the last SHOWN_ROWS), optionally under a summary row;
  - offers "Download <csv_name> CSV (latest run)" and "(all runs)" under Download Data;
  - keeps every row in memory for this Locust process (column "Run started" tells the runs apart), and in a CSV
    file when one is given (on the VM: from an environment variable, see vm/docker-compose.yml). Every row is added
    to the file as it is made and read back at startup, so a Locust restart or crash doesn't lose the list. A file
    with other columns (an older version) is set aside as <file>.<time>.old and a new one is started; a row cut off
    by a crash is left out.

Uses Locust's documented way to extend the web UI (template args "extended_tabs", "extended_tables",
"extended_csv_files", and "extended_stats" in the /stats/requests answer). Every list adds to those, so the tabs
don't replace each other.
"""

import csv
import io
import json
import logging
import os
import time

from flask import Response, request
from locust import events

SHOWN_ROWS = 500  # newest rows on a tab; the CSV has all of them

logger = logging.getLogger(__name__)
_lists = []
_run_started = {"at": ""}


class RecordList:
    """One tab's rows. `columns` is [(key, title), ...]; the first column is always "Run started" (key "run").

    `summary(records)`, when given, returns a row (dict of column keys) shown on top of the tab for the latest run.
    It is not part of the CSV.
    """

    def __init__(self, key, title, columns, file="", summary=None, shown_rows=SHOWN_ROWS, csv_name=None):
        self.key, self.title = key, title
        # Its links under Download Data: "Download <csv_name> CSV (latest run)" / "(all runs)".
        self.csv_name = csv_name or title.lower()
        self.columns = [("run", "Run started"), *columns]
        self.keys = [k for k, _ in self.columns]
        self.header = [t for _, t in self.columns]
        self.file = (file or "").strip()
        self.summary = summary
        self.shown_rows = shown_rows
        self.records = []  # this process's rows, plus the newest rows of the file read at startup
        self.usable = bool(self.file)
        self.loaded = False
        _lists.append(self)

    # ------------------------------------------------------------------ rows

    def add(self, record):
        """Add a row (a dict of column keys; missing ones are left empty), to the tab and the file."""
        row = {key: "" for key in self.keys}
        row.update(record)
        row["run"] = _run_started["at"] or time.strftime("%Y-%m-%d %H:%M:%S")
        self.records.append(row)
        self._save(row)
        return row

    def latest_run(self):
        """The rows of the latest run that made rows (all with the "Run started" of the last row)."""
        if not self.records:
            return []
        last = self.records[-1]["run"]
        return [row for row in self.records if row["run"] == last]

    def tab_rows(self):
        """What the tab shows: the summary row (if any), then the newest rows, newest first."""
        rows = list(reversed(self.records[-self.shown_rows:]))
        if self.summary is not None and self.records:
            rows.insert(0, self.summary(self.latest_run()))
        return rows

    def all_rows(self):
        """Every row, as CSV cells: from the file when there is one (it has the rows from before a restart too)."""
        if self.usable and os.path.exists(self.file):
            try:
                header, saved = self._read_file()
                if header == self.header:
                    return saved
            except (OSError, ValueError, csv.Error):
                pass
        return [[str(record[key]) for key in self.keys] for record in self.records]

    def csv_text(self, latest=False):
        rows = self.all_rows()
        if latest and rows:
            rows = [row for row in rows if row[0] == rows[-1][0]]
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(self.header)
        writer.writerows(rows)
        return out.getvalue()

    # ------------------------------------------------------------------ the file

    def _save(self, record):
        """Add the row to the file (when one is set). If it can't be written, say so once and go on in memory."""
        if not self.usable:
            return
        try:
            is_new = not os.path.exists(self.file) or os.path.getsize(self.file) == 0
            with open(self.file, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if is_new:
                    writer.writerow(self.header)
                writer.writerow([record[key] for key in self.keys])
        except OSError as error:
            self.usable = False
            logger.warning("%s list: can't write %s (%s). It is kept in memory only: download the CSV before "
                           "Locust restarts.", self.title, self.file, error)

    def _read_file(self):
        """The file as (header, rows). A damaged row is left out: an empty line, or a row cut off by a crash."""
        with open(self.file, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        return (rows[0] if rows else None), [row for row in rows[1:] if len(row) == len(self.keys)]

    def _end_last_line(self):
        """A row cut off in the middle of a write has no line end: add one, so the next row isn't glued to it."""
        if os.path.getsize(self.file) == 0:
            return
        with open(self.file, "rb+") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) not in (b"\n", b"\r"):
                f.write(b"\r\n")

    def load(self):
        """At startup, read the file back: its newest rows go on the tab. A file with other columns is set aside."""
        if self.loaded or not self.usable:
            return
        self.loaded = True
        try:
            if not os.path.exists(self.file):
                return
            header, saved = self._read_file()
            if header is not None and header != self.header:
                aside = f"{self.file}.{time.strftime('%Y%m%d-%H%M%S')}.old"
                os.replace(self.file, aside)
                logger.warning("%s list: %s has other columns than this version. Kept as %s; a new file is "
                               "started.", self.title, self.file, aside)
                return
            self._end_last_line()
            self.records[:0] = [dict(zip(self.keys, row)) for row in saved[-self.shown_rows:]]
            if saved:
                logger.info("%s list: %s rows from earlier runs read from %s", self.title, len(saved), self.file)
        except (OSError, ValueError, csv.Error) as error:
            self.usable = False
            logger.warning("%s list: can't read %s (%s). It is kept in memory only.", self.title, self.file, error)


def file_next_to(env_name, default_name):
    """A list's file: from `env_name`, else next to the Test data file (RATA_TEST_DATA_FILE) as `default_name`, so
    the VM keeps it on the same volume without a change to its compose file; "" (memory only) without either."""
    named = os.environ.get(env_name, "").strip()
    if named:
        return named
    test_data_file = os.environ.get("RATA_TEST_DATA_FILE", "").strip()
    return os.path.join(os.path.dirname(test_data_file), default_name) if test_data_file else ""


@events.test_start.add_listener
def _new_run(**_kwargs):
    _run_started["at"] = time.strftime("%Y-%m-%d %H:%M:%S")


@events.init.add_listener
def _add_tabs(environment, web_ui=None, **_kwargs):
    for record_list in _lists:
        record_list.load()
    if web_ui is None:
        return  # headless run: no dashboard

    args = web_ui.template_args
    for record_list in _lists:
        args.setdefault("extended_tabs", []).append({"title": record_list.title, "key": record_list.key})
        args.setdefault("extended_tables", []).append(
            {"key": record_list.key, "structure": [{"key": k, "title": t} for k, t in record_list.columns]})
        args.setdefault("extended_csv_files", []).extend([
            {"href": f"./{record_list.key}/csv?run=latest",
             "title": f"Download {record_list.csv_name} CSV (latest run)"},
            {"href": f"./{record_list.key}/csv", "title": f"Download {record_list.csv_name} CSV (all runs)"},
        ])

    @web_ui.app.after_request
    def _add_rows(response):
        if request.endpoint != "locust.request_stats" or response.mimetype != "application/json":
            return response
        try:
            data = response.get_json()
            stats = [entry for entry in data.get("extended_stats") or []
                     if entry.get("key") not in {record_list.key for record_list in _lists}]
            stats += [{"key": record_list.key, "data": record_list.tab_rows()} for record_list in _lists]
            data["extended_stats"] = stats
            response.set_data(json.dumps(data))
        except Exception:  # noqa: BLE001  (the dashboard must keep working)
            pass
        return response

    for record_list in _lists:
        _add_csv_route(web_ui, record_list)


def _add_csv_route(web_ui, record_list):
    """/<key>/csv: all runs; /<key>/csv?run=latest: the latest run. A route of its own per list."""

    @web_ui.auth_required_if_enabled  # same login as the dashboard, when one is set
    def _csv():
        latest = request.args.get("run") == "latest"
        name = f"{record_list.key}-{'latest-run-' if latest else ''}{time.strftime('%Y%m%d-%H%M%S')}.csv"
        return Response(record_list.csv_text(latest), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})

    web_ui.app.add_url_rule(f"/{record_list.key}/csv", endpoint=f"rata_csv_{record_list.key}", view_func=_csv)
