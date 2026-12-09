"""
Check of what common/ adds to the Locust dashboard, against a real Locust on 127.0.0.1 and a fake target.
Nothing is sent to sandbox or any real service.

It presses Start, Update and Stop the way the dashboard's forms do (the same form fields) and reads what the
dashboard shows:
  - the Start checks: one user class, run-by, a token that is there and hasn't expired, upload and download limits, a chosen
    case's values;
  - the "Load test running" status: who, what, and that a refused Start doesn't change it;
  - a run stopping by itself when its users are done, and at its Run time even after it was edited;
  - that Locust's page is told about such a stop (it stops refreshing at the first state other than running);
  - the Test data tab and CSVs, also after a Locust restart (the file from RATA_TEST_DATA_FILE), and the Downloads
    and Failed requests tabs next to it (a failed PUT listed with its cf-ray, page text and no signature);
  - the order list's row count in the log, once per run.
The scripts added to the page run in a browser, so they aren't covered here: after a Locust upgrade, open the
start form once (vm/README.md).

Run it with tools/check.ps1 or tools/check.sh (inside the Locust image, with the other checks), or directly:
    python tools/check_dashboard.py
"""

import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _check_helpers import Checks, fake_token, start_fake_target, start_locust, wait_for  # noqa: E402

TARGET_PORT, WEB_PORT = 18200, 18201
TARGET = f"http://127.0.0.1:{TARGET_PORT}"
STL, ORDERS, STLDL = "StlPresignUploadUser", "OrderListUser", "StlProxyDownloadUser"


def tab(stats, key):
    """The rows of an added tab (common/record_list.py) in a /stats/requests answer."""
    return next(entry["data"] for entry in stats["extended_stats"] if entry["key"] == key)


def page_states(dash, answered, after=0.02):
    """The states Locust's page is given during a run whose Start was answered at `answered` (time.monotonic()).

    The page asks for stats/requests every 2 s from the moment Start is answered. At the first state other than
    "spawning" or "running" it stops asking, so the last state here is what the page shows from then on.
    `after` stands for the network: the time the answer and the next request take to travel.
    """
    seen = []
    for tick in range(1, 31):
        time.sleep(max(0.0, answered + after + 2 * tick - time.monotonic()))
        seen.append(dash.json("/stats/requests")["state"])
        if seen[-1] not in ("spawning", "running"):
            break
    return seen


def main():
    c = Checks()
    seen = start_fake_target(TARGET_PORT)
    data_file = os.path.join(tempfile.mkdtemp(prefix="rata-check-data-"), "test-data.csv")
    env = {"RATA_TEST_DATA_FILE": data_file, "PYTHONDONTWRITEBYTECODE": "1"}
    token = fake_token(2 * 3600)

    def form(**fields):
        """A Start form filled in right; `fields` change or add to it."""
        return {"user_count": 1, "spawn_rate": 1, "host": TARGET, "rata_token": token, "run_by": "check", **fields}

    def upload_form(files, **fields):
        return form(**{"user_classes": STL, "upload_file_mb": "0.2", "upload_files_per_batch": str(files),
                       "upload_proxy_endpoint": TARGET, **fields})

    def csv_lines(dashboard, query=""):
        return dashboard.get("/test-data/csv" + query)[1].strip().splitlines()

    locust, dash = start_locust(WEB_PORT, ["-f", "tests", "--class-picker"], env)
    try:
        c.section("the page")
        status, page = dash.get("/")
        c.check("the dashboard loads, with the field filter and the run status scripts",
                status == 200 and "rata-run-status" in page and f'"{ORDERS}": ["table_"]' in page
                and f'"{STL}": ["stl_case", "upload_proxy_endpoint", "upload_"]' in page)
        c.check("the case dropdown's script has the STL cases", '"stl_case": {"A normal": {"user_count": 3' in page)
        c.check("the STL download test shows its fields: case, download, the upload size and proxy",
                f'"{STLDL}": ["stldl_case", "download_", "upload_file_mb", "upload_proxy_endpoint"]' in page)
        c.check("rata-token and run-by are the shared fields", 'var COMMON = ["rata_token", "run_by"];' in page)
        c.check("both test data downloads are offered",
                "./test-data/csv?run=latest" in page and '"./test-data/csv"' in page)
        c.check("the Downloads tab and its CSVs are there too, next to Test data (not instead of it)",
                '"key": "downloads"' in page and '"key": "test-data"' in page
                and "./downloads/csv?run=latest" in page and '"./downloads/csv"' in page)
        status, text = dash.get("/downloads/csv")
        c.check("the opened files CSV links are named without repeating 'download'",
                "Download opened files CSV (latest run)" in page and "Download downloads" not in page)
        c.check("the Failed requests tab and its CSVs are there too",
                '"key": "failed-requests"' in page and "./failed-requests/csv?run=latest" in page
                and "Download failed requests CSV (latest run)" in page)
        c.check("the opened files CSV answers with its columns",
                status == 200 and text.startswith("Run started,Time,Test,User,Asset id,URL (without signature)"),
                (status, text[:80]))

        c.section("Start is refused, with the reason")

        def refused(name, expected, fields):
            answer = dash.swarm(fields)
            c.check(name, answer.get("success") is False and expected in answer.get("message", ""), answer)

        refused("no user class ticked", "Tick exactly one user class", form())
        refused("two user classes ticked", f"(ticked: {ORDERS}, {STL})", form(user_classes=[ORDERS, STL]))
        refused("rata-token empty", "Paste your token into rata-token", form(user_classes=ORDERS, rata_token=""))
        refused("an expired token", "expired 1 h ago", form(user_classes=ORDERS, rata_token=fake_token(-3600)))
        refused("a token that expires before the Run time is over", "before the Run time (30m) is over",
                form(user_classes=ORDERS, rata_token=fake_token(300), run_time="30m"))
        refused("run-by empty", "Fill in run-by", form(user_classes=ORDERS, run_by=" "))
        # Without the check, Locust starts it, every user fails at once and the run stops with no reason shown.
        refused("Host empty", "Fill in Host", form(user_classes=ORDERS, host=""))
        refused("Host without https://", 'it must start with https://',
                form(user_classes=ORDERS, host="gateway-sandbox-dynamic.rata.id"))
        refused("upload-file-mb over the limit", "upload-file-mb is 1500: the most is 100",
                upload_form(2, upload_file_mb="1500"))
        refused("upload-parallel over the limit", "upload-parallel is 300: the most is 10",
                upload_form(2, upload_parallel="300"))
        # It happened: Host on sandbox, the proxy left on the fake server. Every file "uploaded" to the fake server.
        refused("Host real, upload-proxy-endpoint on this machine", "a fake server on this machine",
                upload_form(2, host="https://gateway-sandbox-dynamic.rata.id"))
        # Without the check, Locust answers these three with a bare server error (the form: "An unknown error").
        refused("a number typed with a comma", 'upload-file-mb is "1,5": it must be a number, with a dot',
                upload_form(2, upload_file_mb="1,5"))
        refused("a decimal in a whole-number field", 'upload-parallel is "3.5": it must be a whole number',
                upload_form(2, upload_parallel="3.5"))
        refused("a number field left empty", "upload-wait-seconds is empty: it needs a number",
                upload_form(2, upload_wait_seconds=""))
        refused("a case chosen, with a value changed", 'stl-case is "B busy", but upload-files-per-batch is 30',
                upload_form(30, stl_case="B busy", user_count=6, spawn_rate=6, upload_file_mb="15"))
        # Users sharing a file can get the same signed link in the same second: Cloudflare answers it from its cache.
        refused("download-files fewer than the users", "download-files is 1, fewer than the 2 users",
                form(user_classes=STLDL, user_count=2, spawn_rate=2, download_files="1", upload_proxy_endpoint=TARGET))
        c.check("a refused Start leaves no run behind", dash.status() == {"running": False}, dash.status())

        c.section("an upload run")
        # The token is pasted with the quotes the browser console prints around it.
        answer = dash.swarm(upload_form(2, rata_token=f"'{token}'", run_time="60s", profile="check"))
        answered, page = time.monotonic(), {}
        watching = threading.Thread(target=lambda: page.update(states=page_states(dash, answered)), daemon=True)
        watching.start()
        c.check("Start is accepted", answer.get("success") is True, answer)
        status = wait_for(lambda: dash.running() and dash.status(), 15) or {}
        c.check("the status shows who runs what, and until when",
                (status.get("run_by"), status.get("classes"), status.get("users"), status.get("run_time"),
                 status.get("profile")) == ("check", [STL], "1", 60, "check"), status)
        c.check("the run stops by itself when its user is done", wait_for(lambda: not dash.running(), 40))
        c.check("... and the status has the end time", bool(dash.status().get("ended_at")), dash.status())
        # A stop passes through "cleanup". This is the first stop of this Locust, when that takes longest (about
        # 50 ms), and the page asks in that moment: left on "cleanup", it would show a Stop button for good.
        watching.join(60)
        c.check("Locust's page is told the run has stopped", (page.get("states") or [None])[-1] == "stopped", page)
        stats = dash.json("/stats/requests")
        rows = {row["name"]: (row["num_requests"], row["num_failures"]) for row in stats["stats"]}
        c.check("2 files uploaded in 1 batch, no failures",
                (rows.get("2 PUT proxy (0.2 MB)"), rows.get("batch of 2 files")) == ((2, 0), (1, 0)), rows)
        listed = tab(stats, "test-data")
        c.check("the Test data tab lists both files with their asset",
                len(listed) == 2 and all(row["row"] == "created" and row["asset"] for row in listed), listed)
        c.check("both CSV downloads have the 2 files",
                len(csv_lines(dash)) == 3 and csv_lines(dash) == csv_lines(dash, "?run=latest"), csv_lines(dash))
        c.check("the token went out without the quotes",
                bool(seen["auth"]) and set(seen["auth"]) == {f"Bearer {token}"}, set(seen["auth"]))
        logs = dash.logs()
        c.check("the log says who started it and how long the token still works",
                f"Run started by check: {STL}, 1 users; token valid for another 1 h 59 min" in logs, logs[-600:])
        c.check("the log says why the run ended", "Every user has finished its work: stopping the run" in logs)

        c.section("a refused Start after a run")
        refused("two user classes ticked, 99 users", "Tick exactly one user class",
                form(user_classes=[ORDERS, STL], user_count=99))
        c.check("the last run's status is unchanged (1 user)", dash.status().get("users") == "1", dash.status())

        c.section("the order list, twice")
        for attempt in (1, 2):
            # upload-file-mb is a hidden field here (still sent): its limit is for upload tests only.
            answer = dash.swarm(form(user_classes=ORDERS, table_actions_per_user="3", table_think_min="0.1",
                                     table_think_max="0.2", upload_file_mb="1500"))
            started = answer.get("success") is True and wait_for(dash.running, 15)
            c.check(f"run {attempt} starts, and stops by itself after its 3 actions",
                    bool(started) and bool(wait_for(lambda: not dash.running(), 40)), answer)
        c.check("each run logged how many rows the token sees",
                dash.logs().count(f"{ORDERS}: '1 open list (all)' has 7 rows for this token") == 2, dash.logs()[-800:])
        c.check("the latest test data is still the upload run's", len(csv_lines(dash, "?run=latest")) == 3)

        c.section("Run time, with an edit in between")
        answer = dash.swarm(form(user_classes=ORDERS, table_actions_per_user="0", table_think_min="0.2",
                                 table_think_max="0.3", run_time="8s"))
        started_at = time.time()
        c.check("a run that repeats until stopped starts", answer.get("success") is True and wait_for(dash.running, 10),
                answer)
        time.sleep(3)
        # What "Edit running load test" sends: users, ramp up and the custom parameters. No Run time, no classes.
        answer = dash.swarm({"user_count": 2, "spawn_rate": 1, "rata_token": token, "run_by": "check",
                             "table_actions_per_user": "0", "table_think_min": "0.2", "table_think_max": "0.3"})
        status = dash.status()
        c.check("the edit is accepted, and the status shows 2 users and the same Run time",
                answer.get("success") is True and (status.get("users"), status.get("run_time")) == ("2", 8), status)
        stopped = wait_for(lambda: not dash.running(), 20)
        took = time.time() - started_at
        c.check("the edited run still stops at its Run time", bool(stopped) and 7.5 <= took <= 15, f"{took:.1f} s")
        c.check("the log says so", "Run time (8 s) is over: stopping the run" in dash.logs())

        c.section("a failed upload")
        seen["fail_puts"] = 1
        answer = dash.swarm(upload_form(1))
        c.check("a run whose PUT gets a 502 starts and stops by itself",
                answer.get("success") is True and wait_for(dash.running, 15)
                and bool(wait_for(lambda: not dash.running(), 40)), answer)
        failed = [row for row in tab(dash.json("/stats/requests"), "failed-requests") if row.get("step")]
        row = failed[0] if failed else {}
        c.check("the Failed requests tab lists the PUT with its status, cf-ray, page text and seconds",
                len(failed) == 1 and (row.get("step"), row.get("status"), row.get("ray")) == (
                    "2 PUT proxy (0.2 MB)", 502, "0123456789abcdef-SIN")
                and "127.0.0.1 Host Error" in row.get("body", "") and row.get("test") == STL
                and isinstance(row.get("seconds"), (int, float)), failed)
        status, text = dash.get("/failed-requests/csv?run=latest")
        c.check("... and its CSV, without the link's signature",
                status == 200 and text.startswith("Run started,Sent at,User class,Step") and "0123456789abcdef-SIN" in text
                and "X-Amz-Signature=sig" not in text and "X-Amz-Signature" not in str(row), text[:300])
    finally:
        locust.stop()

    c.section("after a Locust restart")
    locust, dash = start_locust(WEB_PORT, ["-f", "tests", "--class-picker"], env)
    try:
        listed = tab(dash.json("/stats/requests"), "test-data")
        c.check("the Test data tab still lists the 2 files", len(listed) == 2, listed)
        c.check("the CSV still has them", len(csv_lines(dash)) == 3, csv_lines(dash))
        answer = dash.swarm(upload_form(1))
        c.check("a new upload run starts and stops by itself",
                answer.get("success") is True and wait_for(dash.running, 15)
                and bool(wait_for(lambda: not dash.running(), 40)), answer)
        c.check("all runs: 3 files; latest run: 1 file",
                (len(csv_lines(dash)), len(csv_lines(dash, "?run=latest"))) == (4, 2),
                (csv_lines(dash), csv_lines(dash, "?run=latest")))
    finally:
        locust.stop()

    c.section("one test loaded, without the class picker (run-local)")
    locust, dash = start_locust(WEB_PORT, ["-f", "tests/order-list/locustfile.py"], {"PYTHONDONTWRITEBYTECODE": "1"})
    try:
        answer = dash.swarm(form(run_by=""))
        c.check("no class needs ticking, but run-by is still asked for",
                answer.get("success") is False and "Fill in run-by" in answer.get("message", ""), answer)
        answer = dash.swarm(form(table_actions_per_user="0"))
        c.check("Start is accepted", answer.get("success") is True and wait_for(dash.running, 10), answer)
        dash.press_stop()
        c.check("Stop stops it", wait_for(lambda: not dash.running(), 15))
    finally:
        locust.stop()

    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
