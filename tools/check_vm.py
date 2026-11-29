"""
Check of vm/supervisor.py, the script that keeps the VM's dashboard on the latest tests.

It runs the real supervisor and a real Locust on 127.0.0.1, and plays git-sync by hand: copies of this repo stand
in for commits, and a link is switched from one to the next (and the old copy removed, as git-sync does).
Nothing is sent to sandbox or any real service; the one test it starts points at a closed local port.

What it checks:
  - a new commit is loaded at once when no test ran, but never while a test is running;
  - after a test ends, its results stay for RESTART_GRACE_SECONDS before the restart (8 s here, 30 min on the VM);
  - a commit whose tests don't load is checked once and the current version keeps running;
  - the supervisor survives Locust exiting, also when the old commit's folder is gone and the new one is broken.

Run it with tools/check.ps1 or tools/check.sh (inside the Locust image, with the other checks), or directly:
    python tools/check_vm.py
"""

import os
import shutil
import sys
import tempfile
import time

import psutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _check_helpers import REPO, Checks, Dashboard, Process, fake_token, wait_for  # noqa: E402

WEB_PORT = 18301
GRACE = 8


def main():
    c = Checks()
    root = tempfile.mkdtemp(prefix="rata-check-vm-")
    link = os.path.join(root, "rata-loadtest")

    def commit(name, broken=False):
        """A copy of this repo's code, standing in for one commit."""
        path = os.path.join(root, "worktrees", name)
        for folder in ("common", "tests", "vm"):
            shutil.copytree(os.path.join(REPO, folder), os.path.join(path, folder),
                            ignore=shutil.ignore_patterns("__pycache__", "results"))
        if broken:
            os.makedirs(os.path.join(path, "tests", "broken"))
            with open(os.path.join(path, "tests", "broken", "locustfile.py"), "w") as f:
                f.write("this is not Python (\n")
        return path

    def switch_to(path):
        """Point the link at another commit in one step, like git-sync."""
        os.symlink(path, link + ".new")
        os.replace(link + ".new", link)

    commits = {name: commit(name, broken=(name == "d-broken")) for name in ("a", "b", "c", "d-broken", "e")}
    switch_to(commits["a"])
    supervisor = Process(
        [sys.executable, "-u", os.path.join(link, "vm", "supervisor.py")],
        env={"REPO_DIR": link, "CHECK_SECONDS": "1", "RESTART_GRACE_SECONDS": str(GRACE),
             "LOCUST_STATE_FILE": os.path.join(root, "state"), "PYTHONDONTWRITEBYTECODE": "1",
             "LOCUST_ARGS": f"--web-host 127.0.0.1 --web-port {WEB_PORT}"},
    )
    dash = Dashboard(WEB_PORT)

    def log():
        return supervisor.output()

    def started_on(name, timeout=30):
        return wait_for(lambda: f"starting Locust on {name}" in log() and dash.up(), timeout)

    def locust_process():
        children = psutil.Process(supervisor.process.pid).children()
        return children[0] if children else None

    try:
        c.section("start, and a new commit while nothing ran")
        c.check("Locust starts on the first commit", started_on("a"), log()[-800:])
        switch_to(commits["b"])
        c.check("a new commit is loaded right away", started_on("b"), log()[-800:])

        c.section("a new commit while a test is running")
        answer = dash.swarm({"user_count": 1, "spawn_rate": 1, "host": "http://127.0.0.1:9", "user_classes": "OrderListUser",
                             "rata_token": fake_token(3600), "run_by": "check", "table_actions_per_user": "0",
                             "table_think_min": "0.5", "table_think_max": "0.5"})
        c.check("a test starts", answer.get("success") is True and wait_for(dash.running, 15), answer)
        switch_to(commits["c"])
        shutil.rmtree(commits["b"])  # git-sync removes the old commit's folder at once
        time.sleep(6)
        c.check("the supervisor waits for the test, and says so once",
                log().count("waiting for the running test to finish") == 1 and "starting Locust on c" not in log(),
                log()[-800:])
        c.check("the test goes on, though its commit's folder is gone",
                dash.running() and dash.get("/")[0] == 200 and dash.get("/stats/requests")[0] == 200)

        c.section("after the test ends")
        dash.press_stop()
        stopped_at = time.time()
        c.check("the test stops", wait_for(lambda: not dash.running(), 15))
        time.sleep(max(0, stopped_at + GRACE - 3 - time.time()))
        c.check(f"{GRACE - 3} s after Stop the results are still there (no restart yet)",
                "starting Locust on c" not in log() and bool(dash.status().get("started_at")), log()[-800:])
        c.check("the supervisor says when it will restart, once",
                log().count("so its results can still be downloaded") == 1, log()[-800:])
        c.check("then Locust restarts on the new commit", started_on("c", GRACE + 20), log()[-800:])
        waited = time.time() - stopped_at
        c.check(f"... not before the {GRACE} s were over", waited >= GRACE - 1, f"{waited:.1f} s")
        c.check("the restarted dashboard is empty", dash.status() == {"running": False}, dash.status())

        c.section("a commit whose tests don't load")
        switch_to(commits["d-broken"])
        c.check("it is refused, and the current version keeps running",
                wait_for(lambda: "don't load, keeping the current version" in log(), 20) and dash.up(), log()[-800:])
        time.sleep(4)
        c.check("it is checked once, not on every round", log().count("don't load") == 1, log().count("don't load"))

        c.section("Locust exits")
        shutil.rmtree(commits["c"])  # the commit Locust runs: its folder is gone, and the newest one is broken
        locust_process().kill()
        c.check("with nothing that loads, the supervisor says so and stays up",
                wait_for(lambda: "no version of the tests loads" in log(), 20) and supervisor.alive(), log()[-800:])
        switch_to(commits["e"])
        c.check("a fixed commit brings the dashboard back", started_on("e"), log()[-800:])
        locust_process().kill()
        c.check("Locust is started again when it exits",
                wait_for(lambda: log().count("starting Locust on e") == 2 and dash.up(), 30), log()[-800:])
    finally:
        code = supervisor.stop()
        c.section("shutdown")
        c.check("the supervisor stops Locust and exits cleanly", code == 0 and not wait_for(dash.up, 2), code)
        shutil.rmtree(root, ignore_errors=True)

    return c.finish()


if __name__ == "__main__":
    sys.exit(main())
