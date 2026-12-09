"""
Dry run for locustfile.py: runs the test against a fake gateway + proxy on 127.0.0.1. Nothing is sent to sandbox or
any real service.

Run it with the repo tool (inside the official Locust image, no local Python needed):
    .\\tools\\dryrun.ps1 -Test stl-proxy-mix      (Windows)
    ./tools/dryrun.sh stl-proxy-mix             (macOS / Linux)
or directly:
    python _dryrun_test.py              all scenarios
    python _dryrun_test.py stop odd     only these scenarios

The fake server is this same file started in "--serve" mode in a separate process, so it runs without Locust's
gevent patching. It plays the gateway (GraphQL: the upload steps and asset(id)) and the proxy (PUT a file, GET it
back through a signed link).

This checks the test's flow: the split into uploading and downloading users, both running together, and the run
ending when the uploads are done. The steps themselves (upload, open, failure reasons, timeouts, the Test data and
Downloads tabs) are checked by the upload and download tests' dry runs and the unit tests.
"""

import json
import math
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LOCUSTFILE = os.path.join(HERE, "locustfile.py")
# The repo root, so the locustfile can import common/ (as when Locust starts from the repo root).
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
# This folder, as Locust does when it loads the locustfile.
sys.path.insert(0, HERE)


# ---------------------------------------------------------------- fake server

def serve(port, mode, lifetime, put_delay, get_delay):
    """Fake gateway and proxy. GET /__state returns what it saw."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    # puts_running / puts_max: batch uploads only, not the files to open (one downloading user uploads those).
    state = {"presign": 0, "puts": 0, "puts_running": 0, "puts_max": 0, "assets_created": 0, "asset_queries": 0,
             "gets": 0, "gets_done": 0, "gets_running": 0, "gets_max": 0, "auth_on_proxy": 0,
             "auth_missing_on_gql": 0, "gql": 0, "signatures": [], "asked_ids": [], "names": [],
             "last_upload_done": 0.0, "get_started": [], "test_puts_running": 0, "test_puts_max": 0,
             "test_files_ready": 0.0, "first_batch_presign": 0.0}
    sizes = {}  # storage key -> bytes received by PUT
    assets = {}  # asset id -> storage key
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def send(self, status, body, ctype="application/json"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query, variables = body["query"], body["variables"]
            with lock:
                state["gql"] += 1
                if not self.headers.get("Authorization", "").startswith("Bearer "):
                    state["auth_missing_on_gql"] += 1
            if mode == "unauth":
                self.send(200, json.dumps({"errors": [{"message": "Unauthorized"}], "data": None}))
            elif "generatePresignedUploadUrl" in query:
                name = variables["input"]["fileName"]
                with lock:
                    state["presign"] += 1
                    state["names"].append(name)
                    if "mix_stage_" in name and not state["first_batch_presign"]:
                        state["first_batch_presign"] = time.time()
                path = f"/loadtest-mix/file/a/b/{name}"
                url = f"http://127.0.0.1:{port}{path}?X-Amz-Signature=up-{name}"
                self.send(200, json.dumps({"data": {"generatePresignedUploadUrl":
                                                    {"uploadUrl": url, "key": path[1:], "expiresIn": 300}}}))
            elif "createAssetFromKey" in query:
                key = variables["input"]["key"]
                with lock:
                    state["assets_created"] += 1
                    asset_id = f"asset{len(assets) + 1}"
                    assets[asset_id] = key
                    if "mix_stage_" in key:
                        state["last_upload_done"] = time.time()
                    else:
                        state["test_files_ready"] = time.time()
                self.send(200, json.dumps({"data": {"createAssetFromKey": {"id": asset_id, "name": key, "size": 1}}}))
            else:  # asset(id)
                asset_id = variables["id"]
                with lock:
                    state["asset_queries"] += 1
                    state["asked_ids"].append(asset_id)
                    key = assets.get(asset_id)
                    n = state["asset_queries"]
                if key is None:
                    self.send(200, json.dumps({"data": {"asset": None}}))
                    return
                url = f"http://127.0.0.1:{port}/{key}?X-Amz-Signature=sig{n}"
                self.send(200, json.dumps({"data": {"asset": {"id": asset_id, "name": key, "ext": ".stl",
                                                              "size": math.ceil(sizes[key] / 1024), "url": url}}}))

        def do_PUT(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            key = self.path.partition("?")[0][1:]
            batch = "mix_stage_" in key
            with lock:
                state["puts"] += 1
                if batch:
                    state["puts_running"] += 1
                    state["puts_max"] = max(state["puts_max"], state["puts_running"])
                else:
                    state["test_puts_running"] += 1
                    state["test_puts_max"] = max(state["test_puts_max"], state["test_puts_running"])
                if self.headers.get("Authorization"):
                    state["auth_on_proxy"] += 1
                sizes[key] = len(body)
            try:
                time.sleep(put_delay)
                if mode == "put403":
                    self.send(403, "<Error><Code>AccessDenied</Code><RequestId>tx1</RequestId></Error>",
                              "application/xml")
                else:
                    self.send(200, "")
            finally:
                with lock:
                    state["puts_running" if batch else "test_puts_running"] -= 1

        def do_GET(self):
            if self.path == "/__state":
                self.send(200, json.dumps(state))
                return
            key, _, query = self.path.partition("?")
            with lock:
                state["gets"] += 1
                state["gets_running"] += 1
                state["gets_max"] = max(state["gets_max"], state["gets_running"])
                state["get_started"].append(time.time())
                if self.headers.get("Authorization"):
                    state["auth_on_proxy"] += 1
                state["signatures"].append(query)
                request_id = f"tx{state['gets']:06d}"
            try:
                if mode == "get403":
                    self.send(403, "<Error><Code>AccessDenied</Code><RequestId>tx9</RequestId></Error>",
                              "application/xml")
                    return
                size = sizes.get(key[1:], 0)
                self.send_response(200)
                self.send_header("Content-Type", "model/stl")
                self.send_header("Content-Length", str(size))
                self.send_header("cf-cache-status", "DYNAMIC")
                self.send_header("X-Cache-Status", "MISS")
                self.send_header("x-amz-request-id", request_id)
                self.end_headers()
                pieces = 4
                step = math.ceil(size / pieces)
                for start in range(0, size, step):
                    self.wfile.write(b"\0" * min(step, size - start))
                    self.wfile.flush()
                    time.sleep(get_delay / pieces)
                with lock:
                    state["gets_done"] += 1
            finally:
                with lock:
                    state["gets_running"] -= 1

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            # The client hanging up mid-transfer (Stop) is expected here
            if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
                super().handle_error(request, client_address)

    server = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(lifetime)


# ---------------------------------------------------------------- scenarios

def main(only):
    import importlib.util
    import types

    import gevent
    from locust import events as shared_events
    from locust.argument_parser import get_parser
    from locust.env import Environment
    from locust.event import Events

    spec = importlib.util.spec_from_file_location("locustfile_under_test", LOCUSTFILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from common import autostop, download_log, test_data
    import common.download as download_mod
    autostop.CHECK_SECONDS = 0.5  # look for "every user is done" more often than in a real run, to keep this short
    mod.config.IDLE_SECONDS = 0.5
    failures = []

    def check(name, ok, detail=""):
        print(f"   {'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(name)

    def fetch_state(base):
        return json.loads(urllib.request.urlopen(base + "/__state", timeout=5).read().decode())

    def snapshot(env):
        rows = {f"{e.method} {e.name}": (e.num_requests, e.num_failures) for e in env.stats.entries.values()}
        errors = {f"{e.method} {e.name} :: {e.error}": e.occurrences for e in env.stats.errors.values()}
        return rows, errors

    def count(rows, prefix):
        """(requests, failures) of all rows whose name starts with `prefix`, added up."""
        found = [v for k, v in rows.items() if k.startswith(prefix)]
        return (sum(v[0] for v in found), sum(v[1] for v in found))

    def run(mode, port, users, seconds, settings=(), put_delay=0.3, get_delay=0.1, stop_at=None, after_stop=0.0):
        server = subprocess.Popen([sys.executable, __file__, "--serve", str(port), mode, "90", str(put_delay),
                                   str(get_delay)])
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(50):
                try:
                    fetch_state(base)
                    break
                except Exception:
                    time.sleep(0.2)
            values = {"--upload-file-mb": "0.2", "--upload-files-per-batch": "12", "--upload-parallel": "2",
                      "--download-opens-per-user": "0", "--download-files": "0", "--download-pause-seconds": "0",
                      "--rata-token": "tok", "--upload-proxy-endpoint": base,
                      "--mix-start-gap-seconds": "0"}  # the gap has its own scenario
            values.update(dict(zip(settings[::2], settings[1::2])))
            args = ["-f", LOCUSTFILE, "--host", base]
            for key, value in values.items():
                args += [key, value]
            opts = get_parser().parse_args(args=args)
            # Its own events for every run, with the listeners common/ and _config.py add to a real run's start and
            # stop (files built at Start, roles and test files reset, the run stopping by itself).
            run_events = Events()
            for hook in ("test_start", "test_stop"):
                for listener in getattr(shared_events, hook)._handlers:
                    getattr(run_events, hook).add_listener(listener)
            env = Environment(user_classes=[mod.StlProxyMixUser], host=base, parsed_options=opts, events=run_events)
            runner = env.create_local_runner()
            saved = download_mod.LINK_SPACING_SECONDS
            download_mod.LINK_SPACING_SECONDS = 0.05  # a second apart would make every scenario slow
            listed_before = len(test_data.LIST.records)
            downloads_before = len(download_log.LIST.records)
            runner.start(users, spawn_rate=users)
            result = types.SimpleNamespace()
            if stop_at is not None:
                gevent.sleep(stop_at)
                runner.stop()
                result.at_stop = snapshot(env)
                gevent.sleep(after_stop)
                result.later = snapshot(env)
            else:
                waited = 0.0
                while waited < seconds and runner.state != "stopped":
                    gevent.sleep(0.25)
                    waited += 0.25
                result.stopped_by_itself = runner.state == "stopped"
                runner.stop()
            result.rows, result.errors = snapshot(env)
            result.state = fetch_state(base)
            result.listed = test_data.LIST.records[listed_before:]
            result.downloads = download_log.LIST.records[downloads_before:]
            result.summary = download_log.summarize(result.downloads)["url"] if result.downloads else ""
            runner.quit()
            download_mod.LINK_SPACING_SECONDS = saved
            return result
        finally:
            server.terminate()

    scenarios = []

    def scenario(fn):
        scenarios.append(fn)
        return fn

    @scenario
    def mixed():
        """4 users: 2 upload a batch of 12 files, 2 download until the uploads are done; then the run stops"""
        r = run("ok", 8401, users=4, seconds=20)
        s = r.state
        uploaded = [n for n in s["names"] if "mix_stage_" in n]
        test_file_names = [n for n in s["names"] if "mix_download_" in n]
        check("the run stopped by itself once every user was done", r.stopped_by_itself)
        check("2 uploading users: 24 files (2 batches of 12)", len(uploaded) == 24, len(uploaded))
        check("2 downloading users: 2 files to open, uploaded once", len(test_file_names) == 2, len(test_file_names))
        check("upload rows U1 to U3 and 2 batch rows, no failures",
              (count(r.rows, "POST U1 generatePresignedUploadUrl"), count(r.rows, "PUT U2 PUT proxy (0.2 MB)"),
               count(r.rows, "POST U3 createAssetFromKey"), count(r.rows, "BATCH batch of 12 files"))
              == ((24, 0), (24, 0), (24, 0), (2, 0)), r.rows)
        check("the files to open are rows D0.1 to D0.3",
              all(count(r.rows, f"{m} D0.{n}") == (2, 0) for m, n in (("POST", 1), ("PUT", 2), ("POST", 3))), r.rows)
        check("no batch upload started before the files to open were ready (both halves start together)",
              0 < s["test_files_ready"] <= s["first_batch_presign"], (s["test_files_ready"], s["first_batch_presign"]))
        check("no gap row with mix-start-gap-seconds 0", count(r.rows, "WAIT")[0] == 0, r.rows)
        opens = count(r.rows, "POST D1 asset url")
        check("downloads ran while uploading (rows D1, D2), no failures",
              opens[0] >= 4 and opens[1] == 0 and count(r.rows, "GET D2 GET proxy 0.2 MB (cf DYNAMIC, nginx MISS)") == opens,
              r.rows)
        check("no download started well after the last upload was done (they stop together)",
              s["get_started"] and max(s["get_started"]) <= s["last_upload_done"] + 1.0,
              (max(s["get_started"] or [0]), s["last_upload_done"]))
        check("at most 2 PUTs at once per uploading user (4 in all)", s["puts_max"] <= 4, s["puts_max"])
        check("each downloading user downloads one file at a time", s["gets_max"] <= 2, s["gets_max"])
        own = {u: {x["asset"] for x in r.downloads if x["user"] == u} for u in (1, 2)}
        check("each downloading user keeps a file of its own (asset ids count both halves' uploads)",
              len({x["user"] for x in r.downloads}) == 2 and all(len(a) == 1 for a in own.values())
              and own[1] != own[2], own)
        check("a fresh signed link for every download", len(set(s["signatures"])) == s["gets"])
        check("token sent to the gateway only, never to the proxy",
              (s["auth_missing_on_gql"], s["auth_on_proxy"]) == (0, 0),
              (s["auth_missing_on_gql"], s["auth_on_proxy"]))
        check("all 26 uploaded files listed for cleanup, with the test's resource key",
              len(r.listed) == 26 and all(x["row"] == "created" and x["key"].startswith("loadtest-mix/")
                                          and x["resource"] == "loadtest_mix|file_asset_id"
                                          and x["test"] == "stl-proxy-mix" for x in r.listed), r.listed[:1])
        check("the Downloads tab lists every download for this test, one request id each",
              len(r.downloads) == s["gets"] and all(x["test"] == "stl-proxy-mix" for x in r.downloads)
              and r.summary.startswith(f"{s['gets']} downloads · {s['gets']} distinct request ids"), r.summary)
        check("no failures", not r.errors, r.errors)

    @scenario
    def gap():
        """6 users, gap 2 s: the 3 files to open go up 2 at a time, then nothing for 2 s, then both halves"""
        r = run("ok", 8410, users=6, seconds=25, settings=("--mix-start-gap-seconds", "2"), put_delay=0.5)
        s = r.state
        check("the files to open were uploaded in parallel (upload-parallel 2)", s["test_puts_max"] == 2,
              s["test_puts_max"])
        waited = s["first_batch_presign"] - s["test_files_ready"]
        check("the main load started about 2 s after the files were ready", 1.9 <= waited <= 3.5, round(waited, 2))
        check("one gap row, D0.4, no failures", count(r.rows, "WAIT D0.4 wait before the main load") == (1, 0), r.rows)
        check("both halves ran, the run stopped by itself",
              count(r.rows, "BATCH batch of 12 files") == (3, 0) and count(r.rows, "GET D2")[0] > 0
              and r.stopped_by_itself, r.rows)

    @scenario
    def odd():
        """3 users: 2 upload, 1 downloads"""
        r = run("ok", 8402, users=3, seconds=20, settings=("--upload-files-per-batch", "6"))
        names = r.state["names"]
        check("2 batches of 6 uploaded, 1 file to open",
              (sum("mix_stage_" in n for n in names), sum("mix_download_" in n for n in names)) == (12, 1), names)
        check("one user downloaded", {x["user"] for x in r.downloads} == {1}, r.downloads[:1])
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def opens_cap():
        """download-opens-per-user 2: each downloading user stops after 2 opens, though the uploads go on"""
        r = run("ok", 8403, users=4, seconds=20, settings=("--download-opens-per-user", "2"), put_delay=0.5)
        check("exactly 4 opens (2 downloading users x 2)", count(r.rows, "POST D1 asset url") == (4, 0), r.rows)
        check("the uploads still finished", count(r.rows, "BATCH batch of 12 files") == (2, 0), r.rows)
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def upload_refused():
        """storage refuses every PUT: the batches fail, there is nothing to open, the run still ends"""
        r = run("put403", 8404, users=2, seconds=15, put_delay=0.05)
        check("the 12 upload PUTs failed with their reason",
              r.errors.get("PUT U2 PUT proxy (0.2 MB) :: status 403: AccessDenied") == 12, r.errors)
        check("the batch counts as failed", r.errors.get("BATCH batch of 12 files :: 12 of 12 files failed") == 1,
              r.errors)
        check("'no file to open' shown once", sum(v for k, v in r.errors.items() if k.startswith("SETUP ")) == 1,
              r.errors)
        check("nothing downloaded, nothing listed", (r.state["gets"], len(r.listed)) == (0, 0))
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def download_refused():
        """storage refuses the downloads: only the D2 row fails, the uploads are fine"""
        r = run("get403", 8405, users=2, seconds=15)
        gets = count(r.rows, "GET D2 GET proxy")
        check("every download failed, with one grouped reason",
              gets[0] > 0 and gets[0] == gets[1]
              and [k for k in r.errors if k.startswith("GET ")] == ["GET D2 GET proxy 0.2 MB (cf none, nginx none) :: "
                                                                    "status 403: AccessDenied"], r.errors)
        check("the upload half passed", count(r.rows, "BATCH batch of 12 files") == (1, 0), r.rows)
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def unauthorized():
        """expired or wrong token: every step fails, and the run ends"""
        r = run("unauth", 8406, users=2, seconds=15)
        check("the upload and the file to open fail with the backend's message",
              r.errors.get("POST U1 generatePresignedUploadUrl :: Unauthorized") == 12
              and r.errors.get("POST D0.1 generatePresignedUploadUrl :: Unauthorized") == 1, r.errors)
        check("nothing uploaded or downloaded", (r.state["puts"], r.state["gets"]) == (0, 0))
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def no_token():
        """token field left empty"""
        r = run("ok", 8407, users=2, seconds=10, settings=("--rata-token", ""))
        setup = {k: v for k, v in r.errors.items() if k.startswith("SETUP ")}
        check("shown on the results page, once per user", list(setup.values()) == [2], setup)
        check("no request sent", r.state["gql"] == 0, r.state["gql"])
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def stop():
        """Stop pressed while both halves are running"""
        r = run("ok", 8408, users=4, seconds=0, settings=("--upload-files-per-batch", "40"), put_delay=0.5,
                get_delay=0.5, stop_at=3.0, after_stop=2.0)
        at_stop = count(r.at_stop[0], "PUT U2")[0] + count(r.at_stop[0], "GET D2")[0]
        later = count(r.later[0], "PUT U2")[0] + count(r.later[0], "GET D2")[0]
        check("both halves were running", count(r.at_stop[0], "GET D2")[0] > 0 and count(r.at_stop[0], "PUT U2")[0] > 0,
              r.at_stop[0])
        check("nothing is reported after Stop", later == at_stop, (at_stop, later))
        check("the batches were cut off (no batch row)", count(r.later[0], "BATCH")[0] == 0, r.later[0])

    @scenario
    def repeat():
        """upload-batches-per-user 0 repeats: neither half stops by itself"""
        r = run("ok", 8409, users=2, seconds=5, settings=("--upload-batches-per-user", "0",
                                                          "--upload-wait-seconds", "0.1",
                                                          "--upload-files-per-batch", "2"))
        check("more than 2 batches ran", count(r.rows, "BATCH")[0] > 2, r.rows)
        check("the downloads went on too", count(r.rows, "GET D2")[0] > 2, r.rows)
        check("a run that repeats doesn't stop by itself", not r.stopped_by_itself)

    for fn in scenarios:
        if only and fn.__name__ not in only:
            continue
        print(f"\n[{fn.__name__}] {fn.__doc__}")
        fn()

    print("\n" + ("ALL PASSED" if not failures else f"{len(failures)} CHECK(S) FAILED: " + "; ".join(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(int(sys.argv[2]), sys.argv[3], float(sys.argv[4]), float(sys.argv[5]), float(sys.argv[6]))
    else:
        sys.exit(main(set(sys.argv[1:])))
