"""
Load test: opening STL files through the Linode assets proxy (s3-proxy), sandbox.

Each Locust user acts like one person clicking STL previews, one file after another (Stackboard
src/components/preview: one file per click; "Download file" uses the same URL). Per open (common/download.py):
  1. asset(id) { url }   (GraphQL, gateway: a fresh signed link on the proxy)
  2. GET the file        (Cloudflare -> proxy -> bucket; the whole file, read in pieces and thrown away)
N users keep up to N downloads going at once. Cloudflare and the proxy's nginx both cache by the whole URL, and the
backend signs links to the second, so users never share a file (one file per user) and a user asks for links at
least a second apart: every open gets a link no cache has seen and reaches Linode. Row 2 is split by both caches'
answers ("(cf DYNAMIC, nginx MISS)", ...) as a safeguard: any HIT makes the run invalid (README, "Caches:
Cloudflare and nginx").

The files to open (one per user) are uploaded once per run, before any user opens one (rows 0.1 to 0.3,
common/upload.py), and are listed on the Test data tab. After "download-opens-per-user" opens (default 20) the user is done and stays idle;
when every user is done, the run stops by itself (common/autostop.py).

This file is only the flow. The test's specifics are in _config.py.
"""

import gevent
from locust import HttpUser, constant, task

from common import auth_headers, report_missing_token, token
from common.config import load_config
from common.download import LinkClock, TestFiles, download_settings, files_to_upload, open_file
from common.upload import upload_file, upload_settings

config = load_config(__file__)  # this folder's _config.py: what makes this test this test

test_files = TestFiles()  # uploaded once per run, shared by all users of this test


class StlProxyDownloadUser(HttpUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).
    # Pauses are handled in the task (download-pause-seconds, and idle when done).
    wait_time = constant(0)
    form_fields = config.FORM_FIELDS  # the custom parameters it reads
    form_cases = ("stldl-case", config.CASES)  # the case dropdown (common/cases.py)
    opens_files = True  # the download-* limits apply (common/download.py)
    # The file uploaded at Start; common/upload.py builds it once before users start.
    file_kind = config.FILE_KIND
    default_file_mb = config.DEFAULT_FILE_MB
    default_files_per_batch = 1

    def on_start(self):
        opts = self.environment.parsed_options
        self.download = download_settings(opts)
        self.upload = upload_settings(opts, self.default_file_mb, 1)  # only file_mb and proxy_endpoint are used
        self.opened = 0
        self.my_file = None  # its own file, given on its first open
        self.links = LinkClock()  # its link requests a second apart
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        if not self.ready:
            # Shown on the results page (Failures tab). On the dashboard Start already refuses an empty token, so
            # this is for runs without it (a dry run).
            report_missing_token(self.environment)

    @task
    def open_next_file(self):
        """One click on an STL preview: its signed link, then the whole file through the proxy."""
        limit = self.download.opens_per_user
        if not self.ready or (limit and self.opened >= limit):
            return self.done()
        if self.my_file is None:
            if not test_files.get(self.upload_test_files):  # the first user uploads them; the others wait
                test_files.report_none(self.environment)
                return self.done()
            self.my_file = test_files.assign()  # a file of its own, for the whole run
            self.number = test_files.turn  # its number in this run, on the Downloads tab

        open_file(self.client, self.auth, self.my_file, self.links, test=config.TEST, user=self.number)
        self.opened += 1
        if self.download.pause_seconds and (not limit or self.opened < limit):
            gevent.sleep(self.download.pause_seconds)

    def done(self):
        """Nothing (more) to do: say so and stay idle. When every user is done the run stops by itself
        (common/autostop.py). Don't end the user: Locust would start a replacement that opens files again."""
        self.work_done = True
        gevent.sleep(config.IDLE_SECONDS)

    def upload_test_files(self):
        """Step 0, once per run (the first user only; the others wait): upload the files to open, one per user
        (download-files 0) or as many as set. Their asset ids."""
        ids = []
        users = getattr(self.environment.runner, "target_user_count", None)
        for index in range(files_to_upload(self.download.files, users)):
            asset = upload_file(
                self.client, self.auth,
                file_name=config.stl_file_name(index),
                file_kind=self.file_kind,
                mime_type=config.STL_MIME_TYPE,
                resource_key=config.RESOURCE_KEY,
                size_mb=self.upload.file_mb,
                proxy_endpoint=self.upload.proxy_endpoint,
                test=config.TEST,
                step_prefix="0.",
            )
            if asset:
                ids.append(asset["id"])
        return ids
