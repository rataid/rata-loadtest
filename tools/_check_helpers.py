"""
Shared by tools/check_dashboard.py and tools/check_vm.py: a fake target, a real Locust dashboard to talk to, and
small helpers. Everything stays on 127.0.0.1; nothing is sent to sandbox or any real service.
"""

import base64
import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Checks:
    """Prints PASS / FAIL per check, like the dry runs, and remembers the failures."""

    def __init__(self):
        self.failures = []

    def section(self, title):
        print(f"\n[{title}]", flush=True)

    def check(self, name, ok, detail=""):
        print(f"   {'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if detail != "" and not ok else ""), flush=True)
        if not ok:
            self.failures.append(name)

    def finish(self):
        print("\n" + ("ALL PASSED" if not self.failures
                      else f"{len(self.failures)} CHECK(S) FAILED: " + "; ".join(self.failures)), flush=True)
        return 1 if self.failures else 0


def wait_for(probe, timeout, every=0.25):
    """Call probe() until it returns something true (returned), or the time is up (None). Errors count as "not yet"."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = probe()
            if value:
                return value
        except Exception:  # noqa: BLE001  (e.g. the dashboard isn't up yet)
            pass
        time.sleep(every)
    return None


def fake_token(seconds_left):
    """A token shaped like Stackboard's (a JWT with an expiry time). Made up: it signs nothing."""
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part({'exp': int(time.time() + seconds_left)})}.signature"


def start_fake_target(port):
    """A fake gateway (GraphQL) and proxy (PUT) on 127.0.0.1, answering the order list and the upload steps.

    Returns what it saw: {"auth": [Authorization headers of the GraphQL calls], "puts": n, "assets": n, "orders": n}.
    Set its "fail_puts" to n to answer the next n PUTs with a Cloudflare-like 502 page (with a cf-ray header).
    """
    seen = {"auth": [], "puts": 0, "assets": 0, "orders": 0, "fail_puts": 0}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def answer(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = body.get("query", "")
            with lock:
                seen["auth"].append(self.headers.get("Authorization", ""))
            if "filteredOrders" in query:
                with lock:
                    seen["orders"] += 1
                self.answer({"data": {"filteredOrders": {
                    "totalCount": 7, "totalPages": 1, "edges": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}})
            elif "generatePresignedUploadUrl" in query:
                key = "loadtest-presign/file/a/b/c/" + body["variables"]["input"]["fileName"]
                self.answer({"data": {"generatePresignedUploadUrl": {
                    "uploadUrl": f"http://127.0.0.1:{port}/{key}?X-Amz-Signature=sig", "key": key, "expiresIn": 300}}})
            else:
                with lock:
                    seen["assets"] += 1
                    number = seen["assets"]
                self.answer({"data": {"createAssetFromKey": {"id": f"asset-{number}", "name": "n", "size": 1}}})

        def do_PUT(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            with lock:
                seen["puts"] += 1
                fail = seen["fail_puts"] > 0
                seen["fail_puts"] -= fail
            if fail:
                page = (b"<html><head><title>rata.id | 502: Bad gateway</title></head>"
                        b"<body><div>127.0.0.1 Host Error</div></body></html>")
                self.send_response(502)
                self.send_header("Content-Type", "text/html")
                self.send_header("CF-RAY", "0123456789abcdef-SIN")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                return
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    class Server(ThreadingHTTPServer):
        daemon_threads = True

    threading.Thread(target=Server(("127.0.0.1", port), Handler).serve_forever, daemon=True).start()
    return seen


def request(method, url, fields=None, timeout=10):
    """(status, text). `fields` are sent like the dashboard's forms; a list value is sent once per item."""
    data = urllib.parse.urlencode(fields, doseq=True).encode() if fields is not None else None
    if method == "POST" and data is None:
        data = b""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=timeout) as res:
            return res.status, res.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


class Dashboard:
    """A Locust dashboard on 127.0.0.1:<port>, to press Start, Stop and read what it shows."""

    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"

    def up(self):
        return request("GET", self.base + "/")[0] == 200

    def get(self, path):
        return request("GET", self.base + path)

    def json(self, path):
        return json.loads(self.get(path)[1])

    def swarm(self, fields):
        """Press Start (or Update, on a running test) with these form fields. Returns Locust's answer."""
        return json.loads(request("POST", self.base + "/swarm", fields)[1])

    def press_stop(self):
        return request("POST", self.base + "/stop")[0]

    def status(self):
        return self.json("/run-status")

    def running(self):
        return bool(self.status().get("running"))

    def logs(self):
        return "\n".join(self.json("/logs")["master"])


class Process:
    """A background process whose output goes to a file (read it with .output())."""

    def __init__(self, command, env=None, cwd=None):
        handle, self.log_path = tempfile.mkstemp(prefix="rata-check-", suffix=".log")
        self._log = os.fdopen(handle, "w")
        self.process = subprocess.Popen(command, env={**os.environ, **(env or {})}, cwd=cwd or REPO,
                                        stdout=self._log, stderr=subprocess.STDOUT)

    def output(self):
        with open(self.log_path, errors="replace") as f:
            return f.read()

    def alive(self):
        return self.process.poll() is None

    def stop(self, timeout=40):
        if self.alive():
            self.process.terminate()
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        return self.process.returncode


def start_locust(port, args, env=None):
    """Start Locust with a dashboard on 127.0.0.1:<port>. Returns (process, dashboard) once the dashboard answers."""
    process = Process(["locust", *args, "--web-host", "127.0.0.1", "--web-port", str(port)], env=env)
    dashboard = Dashboard(port)
    if not wait_for(dashboard.up, 40):
        process.stop()
        raise RuntimeError("the Locust dashboard didn't come up:\n" + process.output()[-2000:])
    return process, dashboard
