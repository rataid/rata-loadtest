"""
Keep the Locust dashboard running with the latest tests from this repo (runs on the Locust VM).

git-sync (see vm/docker-compose.yml) keeps a checkout of `master` at REPO_DIR, switching a
symlink to each new commit. This script:

  1. starts Locust with every test under tests/ and --class-picker, so the dashboard lists
     each test's user class and you pick the one to run;
  2. checks for a new commit every CHECK_SECONDS;
  3. on a new commit, checks once that the new tests load (locust --list); if they don't, it keeps
     the old version running and logs the error;
  4. restarts Locust on the new commit only when
       - no test is running (0 users), so a live run is never cut off, and
       - the last test ended at least RESTART_GRACE_SECONDS ago. A test's results and the "Last run"
         bar live in Locust's memory: a restart right after a test would wipe them before anyone
         downloads the report.
     The dashboard is down for a few seconds while it restarts;
  5. starts Locust again if it exits, on the newest commit that loads.

Settings (environment):
  REPO_DIR                git-sync link to the checkout                   default /git/rata-loadtest
  CHECK_SECONDS           how often to look for a new commit              default 30
  RESTART_GRACE_SECONDS   how long a finished test's results are kept     default 1800 (30 minutes)
  LOCUST_ARGS             extra Locust options; LOCUST_* variables are passed on too
"""
import os
import shlex
import signal
import subprocess
import sys
import time

REPO_DIR = os.environ.get("REPO_DIR", "/git/rata-loadtest")
CHECK_SECONDS = int(os.environ.get("CHECK_SECONDS", "30"))
RESTART_GRACE = int(os.environ.get("RESTART_GRACE_SECONDS", "1800"))
EXTRA_ARGS = shlex.split(os.environ.get("LOCUST_ARGS", ""))
STATE_FILE = os.environ.setdefault("LOCUST_STATE_FILE", "/tmp/locust-state")
LAST_STOP_FILE = STATE_FILE + ".last-stop"  # written by the hook when a test ends
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locust_state_hook.py")


def log(message):
    print(f"[supervisor] {message}", flush=True)


def current_checkout():
    """The commit folder the git-sync link points to, or None before the first sync."""
    path = os.path.realpath(REPO_DIR)
    return path if os.path.isdir(os.path.join(path, "tests")) else None


def locustfiles(checkout):
    return f"{os.path.join(checkout, 'tests')},{HOOK}"


def loads_ok(checkout):
    """Import the tests without starting anything. Returns (ok, output)."""
    try:
        result = subprocess.run(
            ["locust", "-f", locustfiles(checkout), "--list"],
            cwd=checkout, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"could not check them: {error}"
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def start(checkout):
    """Start Locust on this checkout. Returns the process, or None when it couldn't be started."""
    for path in (STATE_FILE, LAST_STOP_FILE):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    log(f"starting Locust on {os.path.basename(checkout)}")
    try:
        return subprocess.Popen(["locust", "-f", locustfiles(checkout), "--class-picker", *EXTRA_ARGS], cwd=checkout)
    except OSError as error:
        log(f"could not start Locust: {error}")
        return None


def stop(process):
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def test_running():
    """True while users are running or spawning. Unknown state counts as running (safe side)."""
    try:
        with open(STATE_FILE) as f:
            state, users = f.read().split()
        users = int(users)
    except (OSError, ValueError):
        return True
    if state in ("ready", "stopped"):
        return False
    return state == "spawning" or users > 0


def results_kept_until():
    """Until when Locust must not restart, so the last test's results can still be downloaded.

    0 when no test ended since Locust started (nothing to keep).
    """
    try:
        return os.path.getmtime(LAST_STOP_FILE) + RESTART_GRACE
    except OSError:
        return 0


def main():
    process = None   # the running Locust
    running = None   # the checkout it runs
    verified = None  # the newest checkout whose tests load
    rejected = None  # the newest checkout whose tests don't load (checked once, not on every round)
    noted = None     # the last note logged, so a repeated one shows once

    def note(message):
        nonlocal noted
        if message != noted:
            noted = message
            log(message)

    def shutdown(*_args):
        if process is not None:
            stop(process)
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    while True:
        checkout = current_checkout()

        if process is not None and process.poll() is not None:
            log(f"Locust exited with code {process.returncode}")
            process = None

        if checkout is None:
            note(f"waiting for the first git-sync checkout at {REPO_DIR}")
        elif process is not None and checkout == running:
            noted = None  # up to date
        else:
            # A new commit, or Locust isn't running.
            if checkout not in (verified, rejected):
                ok, output = loads_ok(checkout)
                if ok:
                    verified = checkout
                else:
                    rejected = checkout
                    keeping = ", keeping the current version" if process is not None else ""
                    log(f"the tests at {os.path.basename(checkout)} don't load{keeping}:\n{output}")

            if process is None:
                # Nothing in Locust's memory to keep: start right away. On the newest commit when it loads,
                # else on the one that ran before (if git-sync hasn't removed its folder yet).
                if checkout == verified:
                    target = checkout
                else:
                    target = running if running and os.path.isdir(running) else None
                if target is None:
                    note("no version of the tests loads: the dashboard is down until master is fixed")
                else:
                    process = start(target)
                    running = target if process is not None else running
            elif checkout != verified:
                pass  # the new tests don't load (logged above): the current version keeps running
            elif test_running():
                note("new tests available; waiting for the running test to finish before restarting")
            elif results_kept_until() > time.time():
                at = time.strftime("%H:%M", time.gmtime(results_kept_until()))
                wait = f"{RESTART_GRACE // 60} min" if RESTART_GRACE >= 60 else f"{RESTART_GRACE} s"
                note(f"new tests available; restarting at {at} UTC ({wait} after the last test ended), so its "
                     "results can still be downloaded")
            else:
                log("new tests available; restarting Locust")
                stop(process)
                process = start(checkout)
                running = checkout if process is not None else running

        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    main()
