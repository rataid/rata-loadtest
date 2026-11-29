"""
Every check of this repo, in one go. Run it before you push: `master` goes live on the Locust VM within minutes.

    .\\tools\\check.ps1          (Windows)
    ./tools/check.sh           (macOS / Linux)

Both run this file inside the Locust image with networking off, so nothing can reach sandbox or any real service.
It runs:
  1. the unit tests of the shared code (unit_tests/, a few seconds). When they fail, the slower steps are skipped;
  2. every test loads together, as on the VM (locust -f tests --list);
  3. every test's dry run (tests/<name>/_dryrun_test.py);
  4. what common/ adds to the dashboard (tools/check_dashboard.py);
  5. the VM's supervisor (tools/check_vm.py).

    python tools/check_all.py                 everything
    python tools/check_all.py unit            only the steps whose name contains one of these words
    python tools/check_all.py dashboard vm
"""

import glob
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


UNIT_TESTS = "unit tests"


def steps():
    yield UNIT_TESTS, [sys.executable, "-m", "pytest"]  # its settings: pytest.ini
    yield "tests load together", ["locust", "-f", "tests,vm/locust_state_hook.py", "--list"]
    for path in sorted(glob.glob(os.path.join(REPO, "tests", "*", "_dryrun_test.py"))):
        yield f"dry run: {os.path.basename(os.path.dirname(path))}", [sys.executable, path]
    yield "dashboard add-ons", [sys.executable, os.path.join(REPO, "tools", "check_dashboard.py")]
    yield "vm supervisor", [sys.executable, os.path.join(REPO, "tools", "check_vm.py")]


def main(only):
    results, skipped = [], False
    for name, command in steps():
        if only and not any(word in name for word in only):
            continue
        print(f"\n{'=' * 100}\n{name}\n{'=' * 100}", flush=True)
        started = time.time()
        code = subprocess.run(command, cwd=REPO, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode
        results.append((name, code, time.time() - started))
        if name == UNIT_TESTS and code != 0:
            skipped = True  # fix the fast ones first: the slower steps build on the same code
            break

    print(f"\n{'=' * 100}\nSummary\n{'=' * 100}")
    for name, code, seconds in results:
        print(f"   {'PASS' if code == 0 else 'FAIL'}  {name}  ({seconds:.0f} s)")
    if skipped:
        print("   The other steps were skipped.")
    failed = [name for name, code, _ in results if code != 0]
    print("\n" + ("ALL CHECKS PASSED" if not failed else f"{len(failed)} STEP(S) FAILED: " + "; ".join(failed)))
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
