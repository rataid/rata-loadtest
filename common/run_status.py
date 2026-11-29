"""
Who is load testing right now: a banner on every dashboard page, and a check before Stop.

The VM runs one Locust process that everyone opens, so it shows when someone else's test is running:
  - a required `run-by` field on the start form (your name): Start refuses an empty one;
  - a banner at the top of the dashboard: "Load test running: <class>, <users> users, started 10:05 (12 min ago)
    by <name>, Profile <profile>, stops at 10:20" while a test runs, and "Last run ..." after it ended;
  - pressing Stop asks first: "Started by <name> at 10:05. Stop it?", so nobody stops someone else's run by
    accident.

It only knows about runs on this Locust process. Load tests from anywhere else (a laptop, another tool) don't show:
tell the team before running those (root README, "Run a test on the VM").

The banner reads /run-status every few seconds. Like common/dashboard.py, it is added to Locust's page with a small
script (Locust's documented `events.init` + `web_ui.app` hooks; Locust's own files are not changed). If the page
changes in a Locust upgrade, the banner or the Stop check may stop showing; nothing else breaks.

Run time: the banner's "stops at" must stay true. Locust drops its own Run time timer whenever a running test is
edited (the edit form has no Run time field), and the run would then go on until someone presses Stop. So this module
keeps the stop time itself and stops the run then, edited or not.
"""

import logging
import time

import gevent
from flask import jsonify, request
from locust import events
from locust.util.timespan import parse_timespan

from common.auth import duration, token_expiry
from common.start_checks import accepted, is_running, start_check

_run = {}  # the latest run started from the dashboard
_run_time_timer = {"greenlet": None}

SCRIPT = r"""
<script>
(function () {
  var status = null;
  var bar = document.createElement("div");
  bar.id = "rata-run-status";
  bar.style.cssText = "position:sticky;top:0;z-index:2000;padding:8px 16px;font:14px/1.4 sans-serif;" +
    "display:none;text-align:center";
  document.body.insertBefore(bar, document.body.firstChild);

  function clock(epoch) {
    return new Date(epoch * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  function ago(epoch) {
    var minutes = Math.max(0, Math.round((Date.now() / 1000 - epoch) / 60));
    return minutes < 60 ? minutes + " min ago" : Math.floor(minutes / 60) + " h " + (minutes % 60) + " min ago";
  }
  function describe(s) {
    var parts = [(s.classes || []).join(", ") || "test", s.users + " users", "started " + clock(s.started_at)];
    if (s.running) parts[2] += " (" + ago(s.started_at) + ")";
    parts.push("by " + (s.run_by || "unknown"));
    if (s.profile) parts.push("Profile " + s.profile);
    return parts.join(", ");
  }
  function render() {
    if (!status || !status.started_at) { bar.style.display = "none"; return; }
    if (status.running) {
      var end = status.run_time ? ", stops at " + clock(status.started_at + status.run_time) : ", no Run time set";
      bar.textContent = "Load test running: " + describe(status) + end + ". Don't start or stop it unless it's yours.";
      bar.style.background = "#b71c1c"; bar.style.color = "#fff";
    } else {
      bar.textContent = "Last run: " + describe(status) +
        (status.ended_at ? ", ended " + clock(status.ended_at) + " (" + ago(status.ended_at) + ")" : "") + ".";
      bar.style.background = "#455a64"; bar.style.color = "#fff";
    }
    bar.style.display = "";
  }
  function refresh() {
    fetch("./run-status", { cache: "no-store", credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (s) { if (s) { status = s; render(); } })
      .catch(function () { /* keep the last banner */ });
  }

  // Stop: ask first. Runs before Locust's own click handler (capture on the document), and cancels it on "no".
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("button");
    if (!button || button.textContent.trim() !== "Stop" || !status || !status.running) return;
    var question = "Started by " + (status.run_by || "unknown") + " at " + clock(status.started_at) +
      " (" + ((status.classes || []).join(", ") || "test") + "). Stop it?";
    if (!window.confirm(question)) { event.preventDefault(); event.stopPropagation(); }
  }, true);

  refresh();
  setInterval(refresh, 5000);
  setInterval(render, 30000);  // keep "min ago" current between answers
})();
</script>
"""


@events.init_command_line_parser.add_listener
def _run_by_field(parser):
    parser.add_argument("--run-by", type=str, default="",
                        help="All tests, required: your name, shown to everyone on the dashboard while your test runs")


@start_check
def _need_run_by(start):
    if not start.text("run_by"):
        return "Fill in run-by (your name), so others can see whose test is running."
    return None


def status(environment):
    """The latest run started from the dashboard, for the banner."""
    return {**_run, "running": bool(_run) and is_running(environment)}


@events.test_stop.add_listener
def _ended(**_kwargs):
    if _run and not _run.get("ended_at"):
        _run["ended_at"] = time.time()


@events.init.add_listener
def _add_status(environment, web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    @web_ui.app.after_request
    def _after(response):
        try:
            change = accepted(response)  # "start", "edit", or None (any other request, or a refused Start)
            if change == "start":
                _remember_start(environment, response.get_json(silent=True) or {})
            elif change == "edit" and _run and request.form.get("user_count"):
                _run["users"] = request.form["user_count"]  # "Edit running load test" changed the users
            elif (request.endpoint == "locust.index" and response.mimetype == "text/html"
                  and not response.direct_passthrough):
                page = response.get_data(as_text=True)
                if "</body>" in page:
                    response.set_data(page.replace("</body>", SCRIPT + "</body>", 1))
        except Exception:  # noqa: BLE001  (the dashboard must keep working)
            pass
        return response

    @web_ui.app.route("/run-status")
    @web_ui.auth_required_if_enabled  # same login as the dashboard, when one is set
    def _run_status():
        return jsonify(status(environment))


def _remember_start(environment, answer):
    form = request.form
    try:
        run_time = parse_timespan(form.get("run_time")) if form.get("run_time") else None
    except ValueError:
        run_time = None
    started_at = time.time()
    _run.clear()
    _run.update({
        "run_by": form.get("run_by", "").strip()[:60],
        "classes": answer.get("user_classes") or form.getlist("user_classes"),
        "users": form.get("user_count", ""),
        "profile": form.get("profile", "")[:80],
        "run_time": run_time,
        "started_at": started_at,
        "ended_at": None,
    })
    # How long the token still works goes to the log (dashboard: Logs tab), never the token itself.
    expires = token_expiry(form.get("rata_token"))
    token_note = f"; token valid for another {duration(expires - started_at)}" if expires else ""
    logging.info("Run started by %s: %s, %s users%s", _run["run_by"], ", ".join(_run["classes"]), _run["users"],
                 token_note)
    _keep_run_time(environment, started_at, run_time)


def _keep_run_time(environment, started_at, run_time):
    """Stop this run when its Run time is over, also after "Edit running load test" (see the top of this file).

    It fires a second after Locust's own timer. When that one already stopped the run, or the run ended some other
    way, there is nothing left to do. A later run is never touched: it has another start time.
    """
    if _run_time_timer["greenlet"] is not None:
        _run_time_timer["greenlet"].kill(block=False)
        _run_time_timer["greenlet"] = None
    if not run_time:
        return

    def stop():
        if _run.get("started_at") == started_at and is_running(environment):
            logging.info("Run time (%s) is over: stopping the run", duration(run_time))
            environment.runner.stop()

    _run_time_timer["greenlet"] = gevent.spawn_later(run_time + 1, stop)
