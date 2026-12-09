"""
Dry run for locustfile.py: runs the test against a fake gateway + proxy on 127.0.0.1. Nothing is sent to sandbox or
any real service.

Run it with the repo tool (inside the official Locust image, no local Python needed):
    .\\tools\\dryrun.ps1 -Test stl-proxy-download      (Windows)
    ./tools/dryrun.sh stl-proxy-download             (macOS / Linux)
or directly:
    python _dryrun_test.py              all scenarios
    python _dryrun_test.py stop hang    only these scenarios

The fake server is this same file started in "--serve" mode in a separate process, so it runs without Locust's
gevent patching. It plays the gateway (GraphQL POST: the upload steps and asset(id)) and the proxy (PUT the file,
GET it back through a signed link).

This checks the test's flow. The helpers it builds on (download settings and limits, size checks, failure reasons)
have their own unit tests in unit_tests/.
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

def serve(port, mode, lifetime, get_delay):
    """Fake gateway and proxy. GET /__state returns what it saw."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = {"puts": 0, "presign": 0, "assets_created": 0, "asset_queries": 0, "gets": 0, "gets_done": 0,
             "running": 0, "max": 0, "auth_on_proxy": 0, "auth_missing_on_gql": 0, "gql": 0, "signatures": [],
             "asked_ids": [], "asked_at": []}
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
                path = f"/loadtest-download/file/a/b/{name}"
                url = f"http://127.0.0.1:{port}{path}?X-Amz-Signature=up-{name}"
                self.send(200, json.dumps({"data": {"generatePresignedUploadUrl":
                                                    {"uploadUrl": url, "key": path[1:], "expiresIn": 300}}}))
            elif "createAssetFromKey" in query:
                key = variables["input"]["key"]
                with lock:
                    state["assets_created"] += 1
                    asset_id = f"asset{len(assets) + 1}"
                    assets[asset_id] = key
                if mode == "createhang":
                    time.sleep(20)
                self.send(200, json.dumps({"data": {"createAssetFromKey":
                                                    {"id": asset_id, "name": key, "size": 1}}}))
            else:  # asset(id)
                asset_id = variables["id"]
                with lock:
                    state["asset_queries"] += 1
                    state["asked_ids"].append(asset_id)
                    state["asked_at"].append(time.time())
                    key = assets.get(asset_id)
                    n = state["asset_queries"]
                if key is None:
                    self.send(200, json.dumps({"data": {"asset": None}}))
                    return
                size_kb = math.ceil(sizes[key] / 1024)
                if mode == "wrongsize":
                    size_kb += 100
                url = None if mode == "urlnull" else f"http://127.0.0.1:{port}/{key}?X-Amz-Signature=sig{n}"
                if mode == "refuse":
                    url = f"http://127.0.0.1:1/{key}?X-Amz-Signature=sig{n}"
                self.send(200, json.dumps({"data": {"asset": {"id": asset_id, "name": key, "ext": ".stl",
                                                              "size": size_kb, "url": url}}}))

        def do_PUT(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            key = self.path.partition("?")[0][1:]
            with lock:
                state["puts"] += 1
                if self.headers.get("Authorization"):
                    state["auth_on_proxy"] += 1
                sizes[key] = len(body)
            if mode == "put403":
                self.send(403, "<Error><Code>AccessDenied</Code><RequestId>tx1</RequestId></Error>",
                          "application/xml")
            else:
                self.send(200, "")

        def do_GET(self):
            if self.path == "/__state":
                self.send(200, json.dumps(state))
                return
            key, _, query = self.path.partition("?")
            with lock:
                state["gets"] += 1
                state["running"] += 1
                state["max"] = max(state["max"], state["running"])
                if self.headers.get("Authorization"):
                    state["auth_on_proxy"] += 1
                state["signatures"].append(query)
            try:
                if mode == "get403":
                    self.send(403, "<Error><Code>AccessDenied</Code><RequestId>tx9</RequestId></Error>",
                              "application/xml")
                    return
                size = sizes.get(key[1:], 0)
                self.send_response(200)
                self.send_header("Content-Type", "model/stl")
                self.send_header("Content-Length", str(size))
                with lock:
                    request_id = f"tx{state['gets']:06d}"
                # Both caches' answers. "cache" mode takes 4 turns, with an Age that changes every time (it must
                # never reach a row name): Cloudflare HIT (it keeps nginx's MISS from when it stored the file),
                # both MISS, Cloudflare DYNAMIC with an nginx HIT (the stored request id again), then no header.
                if mode == "cache":
                    with lock:
                        turn = state["gets"] % 4
                    if turn == 1:
                        self.send_header("CF-Cache-Status", "HIT")
                        self.send_header("X-Cache-Status", "MISS")
                        self.send_header("Age", str(state["gets"]))
                        request_id = None  # answered by Cloudflare: Linode never saw it
                    elif turn == 2:
                        self.send_header("cf-cache-status", "MISS")
                        self.send_header("X-Cache-Status", "MISS")
                    elif turn == 3:
                        self.send_header("cf-cache-status", "DYNAMIC")
                        self.send_header("X-Cache-Status", "HIT")
                        request_id = "txcached"  # answered by nginx: the id Linode gave when it was stored
                elif mode == "ok":
                    self.send_header("cf-cache-status", "MISS")
                    self.send_header("X-Cache-Status", "MISS")
                if request_id:
                    self.send_header("x-amz-request-id", request_id)
                self.send_header("CF-RAY", f"ray{request_id or 'hit'}-SIN")
                self.end_headers()
                if mode == "hang":
                    self.wfile.write(b"\0" * 1000)
                    self.wfile.flush()
                    time.sleep(20)
                    return
                if mode == "short":
                    self.wfile.write(b"\0" * (size // 2))
                    self.wfile.flush()
                    self.close_connection = True
                    return
                # Sent in a few pieces with a pause, so Stop can cut a download off in the middle.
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
                    state["running"] -= 1

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            # The client hanging up mid-download (Stop, timeouts) is expected here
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
        lengths = {f"{e.method} {e.name}": e.total_content_length for e in env.stats.entries.values()}
        return rows, errors, lengths

    def count(rows, prefix):
        """(requests, failures) of all rows whose name starts with `prefix`, added up."""
        found = [v for k, v in rows.items() if k.startswith(prefix)]
        return (sum(v[0] for v in found), sum(v[1] for v in found))

    def run(mode, port, users, seconds, settings=(), get_delay=0.1, patch=None, stop_at=None, after_stop=0.0):
        server = subprocess.Popen([sys.executable, __file__, "--serve", str(port), mode, "90", str(get_delay)])
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(50):
                try:
                    fetch_state(base)
                    break
                except Exception:
                    time.sleep(0.2)
            values = {"--upload-file-mb": "0.2", "--download-opens-per-user": "5", "--download-files": "0",
                      "--download-pause-seconds": "0.1", "--rata-token": "tok", "--upload-proxy-endpoint": base}
            values.update(dict(zip(settings[::2], settings[1::2])))
            args = ["-f", LOCUSTFILE, "--host", base]
            for key, value in values.items():
                args += [key, value]
            opts = get_parser().parse_args(args=args)
            # Its own events for every run, with the listeners common/ adds to a real run's start and stop (files
            # built at Start, test files reset, the run stopping by itself), so a dry run behaves like Start.
            run_events = Events()
            for hook in ("test_start", "test_stop"):
                for listener in getattr(shared_events, hook)._handlers:
                    getattr(run_events, hook).add_listener(listener)
            env = Environment(user_classes=[mod.StlProxyDownloadUser], host=base, parsed_options=opts,
                              events=run_events)
            runner = env.create_local_runner()
            # A user's links a second apart would make every scenario slow: shorter here, except where checked.
            patch = {"LINK_SPACING_SECONDS": 0.05, **(patch or {})}
            saved = {k: getattr(download_mod, k) for k in patch}
            for key, value in patch.items():
                setattr(download_mod, key, value)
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
                gevent.sleep(seconds)
                result.stopped_by_itself = runner.state == "stopped"
                runner.stop()
            result.rows, result.errors, result.lengths = snapshot(env)
            result.state = fetch_state(base)
            result.listed = test_data.LIST.records[listed_before:]  # rows for the "Test data" tab
            result.downloads = download_log.LIST.records[downloads_before:]  # rows for the "Downloads" tab
            result.summary = download_log.summarize(result.downloads)["url"] if result.downloads else ""
            runner.quit()
            for key, value in saved.items():
                setattr(download_mod, key, value)
            return result
        finally:
            server.terminate()

    def get_errors(r):
        return {k: v for k, v in r.errors.items() if k.startswith("GET ")}

    scenarios = []

    def scenario(fn):
        scenarios.append(fn)
        return fn

    @scenario
    def opens():
        """3 users, 5 opens each, one file per user uploaded once; the run stops by itself when all are done"""
        r = run("ok", 8301, users=3, seconds=8)
        check("the run stopped by itself once every user was done", r.stopped_by_itself)
        check("download-files 0: one file per user, uploaded once per run (3 files)",
              (r.state["presign"], r.state["puts"], r.state["assets_created"]) == (3, 3, 3),
              (r.state["presign"], r.state["puts"], r.state["assets_created"]))
        check("upload rows are step 0", all(count(r.rows, f"{m} 0.{n}")[0] == 3
                                            for m, n in (("POST", 1), ("PUT", 2), ("POST", 3))), r.rows)
        check("exactly 15 opens: 15 asset queries, 15 downloads",
              (r.state["asset_queries"], r.state["gets_done"]) == (15, 15),
              (r.state["asset_queries"], r.state["gets_done"]))
        check("rows 1 and 2: 15 each, 0 failures",
              (count(r.rows, "POST 1 asset url"), count(r.rows, "GET 2 GET proxy 0.2 MB (cf MISS, nginx MISS)")) == ((15, 0), (15, 0)),
              r.rows)
        check("row 2 counts the whole file (15 x 0.2 MB)",
              abs(r.lengths.get("GET 2 GET proxy 0.2 MB (cf MISS, nginx MISS)", 0) - 15 * 209715) < 15 * 50, r.lengths)
        check("each user downloads one file at a time", r.state["max"] <= 3, r.state["max"])
        check("each user keeps a file of its own: every file opened 5 times",
              sorted(r.state["asked_ids"]) == ["asset1"] * 5 + ["asset2"] * 5 + ["asset3"] * 5,
              sorted(r.state["asked_ids"]))
        check("a fresh signed link for every download", len(set(r.state["signatures"])) == 15)
        check("token sent to the gateway only, never to the proxy",
              (r.state["auth_missing_on_gql"], r.state["auth_on_proxy"]) == (0, 0),
              (r.state["auth_missing_on_gql"], r.state["auth_on_proxy"]))
        check("the 3 uploaded files are listed for cleanup, with asset id and resource key",
              sorted(x["asset"] for x in r.listed) == ["asset1", "asset2", "asset3"]
              and all(x["row"] == "created" and x["key"].startswith("loadtest-download/")
                      and x["resource"] == "loadtest_download|file_asset_id" and x["test"] == "stl-proxy-download"
                      for x in r.listed), r.listed)
        check("the Downloads tab lists the 15 opens with test, user, asset and result",
              len(r.downloads) == 15 and all(x["test"] == "stl-proxy-download" and x["result"] == "ok"
                                             and x["status"] == 200 and x["cache"] == "MISS" for x in r.downloads)
              and sorted({x["user"] for x in r.downloads}) == [1, 2, 3]
              and {x["asset"] for x in r.downloads} == {"asset1", "asset2", "asset3"}, r.downloads[:1])
        check("each user keeps to its file on the tab too",
              all(len({x["asset"] for x in r.downloads if x["user"] == u}) == 1 for u in (1, 2, 3)))
        check("the tab shows the URL without its signature, and a fingerprint per URL",
              all(x["url"].startswith("http://127.0.0.1:8301/loadtest-download/file/") and "?" not in x["url"]
                  and len(x["fingerprint"]) == 8 for x in r.downloads)
              and not any("Signature" in str(v) or "sig" in str(v) for x in r.downloads for v in x.values()),
              r.downloads[:1])
        check("request id and cf-ray of each download are listed",
              len({x["amz"] for x in r.downloads}) == 15 and all(x["ray"].endswith("-SIN") for x in r.downloads))
        check("summary: 15 downloads, 15 request ids, no reused URL, no HIT",
              r.summary == "15 downloads · 15 distinct request ids · 0 reused URL fingerprints · 0 nginx HIT · "
                           "0 Cloudflare HIT", r.summary)
        check("no failures", not r.errors, r.errors)

    @scenario
    def more_files_than_users():
        """download-files 3 with 2 users: 3 files uploaded, each user keeps its own, the third stays unopened"""
        r = run("ok", 8302, users=2, seconds=6, settings=("--download-files", "3", "--download-opens-per-user", "4"))
        check("3 files uploaded once", r.state["puts"] == 3, r.state["puts"])
        check("two users, two different files, 4 opens each",
              sorted(r.state["asked_ids"]) == ["asset1"] * 4 + ["asset2"] * 4, sorted(r.state["asked_ids"]))
        check("8 downloads", r.state["gets_done"] == 8, r.state["gets_done"])

    @scenario
    def links_a_second_apart():
        """a fast download (small file): the user still asks for its next link a second after the last one"""
        r = run("ok", 8317, users=1, seconds=6, settings=("--download-opens-per-user", "3"),
                patch={"LINK_SPACING_SECONDS": 1.0})
        times = r.state["asked_at"]
        gaps = [round(b - a, 2) for a, b in zip(times, times[1:])]
        check("3 links, at least a second apart (the backend signs to the second)",
              len(times) == 3 and all(gap >= 0.95 for gap in gaps), gaps)

    @scenario
    def cloudflare_cache():
        """Both caches answer in turn: row 2 is split by their values, without the Age"""
        r = run("cache", 8318, users=1, seconds=6, settings=("--download-opens-per-user", "8"))
        gets = {k: v for k, v in r.rows.items() if k.startswith("GET ")}
        row = "GET 2 GET proxy 0.2 MB "
        check("one row per pair of cache answers as sent, none without them, 2 opens each, no failures",
              gets == {row + "(cf HIT, nginx MISS)": (2, 0), row + "(cf MISS, nginx MISS)": (2, 0),
                       row + "(cf DYNAMIC, nginx HIT)": (2, 0), row + "(cf none, nginx none)": (2, 0)}, gets)
        check("still a fresh signed link for every open", len(set(r.state["signatures"])) == 8)
        check("the Downloads tab has both cache answers, and an Age only where Cloudflare sent one",
              sorted((x["cache"], x["proxy_cache"]) for x in r.downloads)
              == [("DYNAMIC", "HIT")] * 2 + [("HIT", "MISS")] * 2 + [("MISS", "MISS")] * 2 + [("none", "none")] * 2
              and all(bool(x["age"]) == (x["cache"] == "HIT") for x in r.downloads), r.downloads)
        check("summary: 8 downloads, 5 request ids (Cloudflare HITs have none, nginx HITs repeat one), 2 HIT each",
              r.summary == "8 downloads · 5 distinct request ids · 0 reused URL fingerprints · 2 nginx HIT · "
                           "2 Cloudflare HIT", r.summary)

    @scenario
    def unlimited():
        """download-opens-per-user 0 repeats until stopped"""
        r = run("ok", 8303, users=2, seconds=4, settings=("--download-opens-per-user", "0"))
        check("more than 10 opens ran", r.state["gets"] > 10, r.state["gets"])
        check("a run that repeats doesn't stop by itself", not r.stopped_by_itself)

    @scenario
    def get_403():
        """storage refuses the download link"""
        r = run("get403", 8304, users=2, seconds=5)
        check("10 downloads, all failed", count(r.rows, "GET 2 GET proxy") == (10, 10), r.rows)
        check("one failure row without request ids or the URL",
              list(get_errors(r).items()) == [("GET 2 GET proxy 0.2 MB (cf none, nginx none) :: status 403: AccessDenied", 10)],
              get_errors(r))
        check("the failed downloads are on the Downloads tab with their reason",
              len(r.downloads) == 10 and all(x["status"] == 403 and x["result"] == "status 403: AccessDenied"
                                             for x in r.downloads), r.downloads[:1])
        check("the users still stop after 5 opens each", r.stopped_by_itself)

    @scenario
    def hang():
        """the proxy sends the headers, then stalls: the read timeout turns it into a failure"""
        r = run("hang", 8305, users=1, seconds=6, settings=("--download-opens-per-user", "2"),
                patch={"DOWNLOAD_TIMEOUT": (2, 2)})
        errors = get_errors(r)
        check("2 downloads failed", count(r.rows, "GET 2 GET proxy")[1] == 2, r.rows)
        check("reason says it was cut off by a timeout, without the URL",
              errors and all("cut off after 0 MB" in k and "Timeout" in k and "Signature" not in k for k in errors),
              errors)

    @scenario
    def short_body():
        """the proxy closes the connection halfway"""
        r = run("short", 8306, users=1, seconds=4, settings=("--download-opens-per-user", "2"))
        errors = get_errors(r)
        check("2 downloads failed as cut off", count(r.rows, "GET 2 GET proxy")[1] == 2 and errors
              and all("cut off after" in k for k in errors), errors)

    @scenario
    def wrong_size():
        """the whole body arrives, but it is not the size of the asset"""
        r = run("wrongsize", 8307, users=1, seconds=4, settings=("--download-opens-per-user", "2"))
        check("counted as failed with a stable reason",
              list(get_errors(r).values()) == [2] and all("size differs" in k for k in get_errors(r)),
              get_errors(r))

    @scenario
    def refused():
        """the proxy refuses the connection"""
        r = run("refuse", 8308, users=1, seconds=6, settings=("--download-opens-per-user", "2"))
        errors = get_errors(r)
        check("one grouped reason, without the URL",
              len(errors) == 1 and all("no response: ConnectionError" in k and "Signature" not in k
                                       for k in errors), errors)

    @scenario
    def url_null():
        """the backend can't sign the link (url null)"""
        r = run("urlnull", 8309, users=1, seconds=4, settings=("--download-opens-per-user", "2"))
        check("step 1 counted as failed, once per open",
              r.errors.get("POST 1 asset url :: no asset.url in the answer") == 2 and
              count(r.rows, "POST 1 asset url") == (2, 2), (r.errors, r.rows))
        check("nothing downloaded", r.state["gets"] == 0, r.state["gets"])

    @scenario
    def unauthorized():
        """expired or wrong token: the upload fails, so there is nothing to open"""
        r = run("unauth", 8310, users=3, seconds=4)
        check("the upload fails with the backend's message",
              r.errors.get("POST 0.1 generatePresignedUploadUrl :: Unauthorized") == 3, r.errors)
        setup = {k: v for k, v in r.errors.items() if k.startswith("SETUP ")}
        check("'no file to open' shown once, not once per user", list(setup.values()) == [1], setup)
        check("nothing downloaded", r.state["gets"] == 0)
        check("the run stopped by itself", r.stopped_by_itself)

    @scenario
    def upload_refused():
        """storage refuses the test files: nothing to open, nothing listed"""
        r = run("put403", 8311, users=2, seconds=4)
        check("both PUTs (one file per user) failed with their reason",
              r.errors.get("PUT 0.2 PUT proxy (0.2 MB) :: status 403: AccessDenied") == 2, r.errors)
        check("no asset created, nothing listed", (r.state["assets_created"], len(r.listed)) == (0, 0))
        check("nothing downloaded", r.state["gets"] == 0)

    @scenario
    def no_token():
        """token field left empty"""
        r = run("ok", 8312, users=2, seconds=3, settings=("--rata-token", ""))
        setup = {k: v for k, v in r.errors.items() if k.startswith("SETUP ")}
        check("shown on the results page, once per user", list(setup.values()) == [2], setup)
        check("no request sent", r.state["gql"] == 0, r.state["gql"])
        check("the run stopped by itself (nobody has anything to do)", r.stopped_by_itself)

    @scenario
    def stop():
        """Stop pressed while downloads are running"""
        r = run("ok", 8313, users=2, seconds=0, settings=("--download-opens-per-user", "50"),
                get_delay=1.0, stop_at=2.5, after_stop=2.0)
        at_stop, later = count(r.at_stop[0], "GET 2 GET proxy")[0], count(r.later[0], "GET 2 GET proxy")[0]
        check("no download is reported after Stop", later == at_stop, (at_stop, later))
        check("downloads were cut off, not finished", r.state["gets_done"] < r.state["gets"],
              (r.state["gets_done"], r.state["gets"]))
        check("downloads cut off by Stop are on the Downloads tab as stopped",
              any(x["result"] == "stopped" for x in r.downloads)
              and len(r.downloads) == r.state["gets"], (len(r.downloads), r.state["gets"]))

    @scenario
    def stopped_in_step_0_3():
        """Stop pressed while the test file waits for createAssetFromKey: it is in the bucket, so it is listed"""
        r = run("createhang", 8314, users=2, seconds=0, stop_at=2.0, after_stop=0.5)
        check("the uploaded file is listed, marked as cut off in step 3",
              len(r.listed) == 1 and r.listed[0]["row"] == "unknown (stopped during step 3)"
              and r.listed[0]["key"].startswith("loadtest-download/"), r.listed)
        check("nothing downloaded", r.state["gets"] == 0)

    @scenario
    def next_run_uploads_again():
        """a second run on the same Locust uploads its own file (the first run's isn't reused)"""
        first = run("ok", 8315, users=1, seconds=3, settings=("--download-opens-per-user", "1"))
        second = run("ok", 8316, users=1, seconds=3, settings=("--download-opens-per-user", "1"))
        check("each run uploaded and opened its own file",
              (first.state["puts"], second.state["puts"], second.state["gets_done"]) == (1, 1, 1),
              (first.state["puts"], second.state["puts"], second.state["gets_done"]))

    for fn in scenarios:
        if only and fn.__name__ not in only:
            continue
        print(f"\n[{fn.__name__}] {fn.__doc__}")
        fn()

    print("\n" + ("ALL PASSED" if not failures else f"{len(failures)} CHECK(S) FAILED: " + "; ".join(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(int(sys.argv[2]), sys.argv[3], float(sys.argv[4]), float(sys.argv[5]))
    else:
        sys.exit(main(set(sys.argv[1:])))
