"""
Load test: STL uploads and downloads through the Linode assets proxy (s3-proxy) at the same time, sandbox.

Half the users upload, half download (users 1, 3, 5, ... upload; 2, 4, 6, ... download):
- An uploading user is one designer dropping a batch of STL files on Design Export, 3 at a time like Stackboard
  (common/upload.py), then it is done:
    U1 generatePresignedUploadUrl  (GraphQL, gateway)
    U2 PUT the file                (proxy -> bucket)
    U3 createAssetFromKey          (GraphQL, gateway)
    and one "batch of N files" row per drop.
- A downloading user is one person clicking STL previews, one file after another (common/download.py):
    D1 asset(id) { url }           (GraphQL, gateway: a fresh signed link on the proxy)
    D2 GET the file                (proxy -> bucket; the whole file, read in pieces and thrown away)
  Each has a file of its own and keeps opening it until every uploading user is done (or after
  download-opens-per-user opens, when that is not 0).

Before either half starts, the files to open are uploaded once per run, 'upload-parallel' at a time (rows D0.1 to
D0.3), then every user waits mix-start-gap-seconds (row D0.4), so Grafana shows the setup apart from the main load.
Then both halves start together, so the uploads and the downloads overlap for the whole run.

When every user is done, the run stops by itself (common/autostop.py). All uploaded files are listed on the Test
data tab, every download on the Downloads tab.

This file is only the flow. The test's specifics are in _config.py.
"""

import logging
import time

import gevent
from gevent.pool import Pool
from locust import HttpUser, constant, task

from common import auth_headers, report_missing_token, token
from common.config import load_config
from common.download import LinkClock, TestFiles, download_settings, files_to_upload, open_file
from common.upload import report_batch, upload_file, upload_settings

config = load_config(__file__)  # this folder's _config.py: what makes this test this test

test_files = TestFiles()  # the files the downloading users open: uploaded once per run


class StlProxyMixUser(HttpUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).
    # Pauses are handled in the task (upload-wait-seconds, download-pause-seconds, and idle when done).
    wait_time = constant(0)
    form_fields = config.FORM_FIELDS  # the custom parameters it reads
    form_cases = ("mix-case", config.CASES)  # the case dropdown (common/cases.py)
    opens_files = True  # the download-* limits apply (common/download.py) ...
    download_share = config.DOWNLOAD_SHARE  # ... to the half of the users that download
    # The file both halves use; common/upload.py builds it once before users start.
    file_kind = config.FILE_KIND
    default_file_mb = config.DEFAULT_FILE_MB
    default_files_per_batch = config.DEFAULT_FILES_PER_BATCH

    def on_start(self):
        opts = self.environment.parsed_options
        self.upload = upload_settings(opts, self.default_file_mb, self.default_files_per_batch)
        self.download = download_settings(opts)
        self.role = config.roles.join()  # "upload" or "download", in turn
        self.batches_done = 0
        self.pool = None
        self.opened = 0
        self.my_file = None  # a downloading user's own file, given on its first open
        self.links = LinkClock()  # its link requests a second apart
        self.prepared = None  # the files to open (asset ids), once the setup and the gap are over
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        if not self.ready:
            # Shown on the results page (Failures tab). On the dashboard Start already refuses an empty token, so
            # this is for runs without it (a dry run).
            report_missing_token(self.environment)

    def on_stop(self):
        # Locust stops the user itself; also stop its uploads that are still running.
        if self.pool is not None:
            self.pool.kill()

    @task
    def work(self):
        if self.ready and self.prepared is None:
            # Every user, of both halves, waits here until the files to open are uploaded and the gap is over. The
            # first user does the setup; the others wait for it (common/download.py, TestFiles).
            self.prepared = test_files.get(self.prepare)
        if self.role == "upload":
            self.upload_batch()
        else:
            self.open_next_file()

    # ------------------------------------------------------------ the uploading half

    def upload_batch(self):
        """One Design Export drop: all files, 'upload-parallel' at a time, then one batch row."""
        limit = self.upload.batches_per_user
        if not self.ready or (limit and self.batches_done >= limit):
            return self.done()

        total = max(1, self.upload.files_per_batch)
        started = time.time()
        self.pool = Pool(self.upload.parallel)
        jobs = [self.pool.spawn(self.upload_one, i, total) for i in range(total)]
        self.pool.join()
        failed = sum(1 for job in jobs if not job.value)
        self.batches_done += 1
        report_batch(self.environment, total, failed, started)

        if not limit or self.batches_done < limit:
            gevent.sleep(self.upload.wait_seconds)

    def upload_one(self, index, total):
        """One STL file: presign, PUT through the proxy, create the asset (rows U1 to U3)."""
        return upload_file(
            self.client, self.auth,
            file_name=config.stl_file_name("upload", index, total),
            file_kind=self.file_kind,
            mime_type=config.STL_MIME_TYPE,
            resource_key=config.RESOURCE_KEY,
            size_mb=self.upload.file_mb,
            proxy_endpoint=self.upload.proxy_endpoint,
            test=config.TEST,
            step_prefix="U",
        )

    # ------------------------------------------------------------ the downloading half

    def open_next_file(self):
        """One click on an STL preview: its signed link, then the whole file through the proxy (rows D1, D2)."""
        limit = self.download.opens_per_user
        if not self.ready or (limit and self.opened >= limit) or self.uploads_over():
            return self.done()
        if self.my_file is None:
            if not self.prepared:
                test_files.report_none(self.environment)
                return self.done()
            self.my_file = test_files.assign()  # a file of its own, for the whole run
            self.number = test_files.turn  # its number in this run, on the Downloads tab

        open_file(self.client, self.auth, self.my_file, self.links, test=config.TEST, user=self.number,
                  step_prefix="D")
        self.opened += 1
        if self.download.pause_seconds and (not limit or self.opened < limit):
            gevent.sleep(self.download.pause_seconds)

    def uploads_over(self):
        """True once every uploading user of this run is done: the downloads stop with them."""
        return config.roles.uploads_over(getattr(self.environment.runner, "target_user_count", None))

    def prepare(self):
        """Once per run, by the first user (the others wait): upload the files to open, one per downloading user
        (download-files 0) or as many as set, 'upload-parallel' at a time (rows D0.1 to D0.3), then wait
        mix-start-gap-seconds (row D0.4). Their asset ids."""
        users = getattr(self.environment.runner, "target_user_count", None) or 0
        downloading = int(users * config.DOWNLOAD_SHARE)
        count = files_to_upload(self.download.files, downloading)
        self.pool = Pool(max(1, self.upload.parallel))
        jobs = [self.pool.spawn(self.upload_test_file, index) for index in range(count)]
        self.pool.join()
        ids = [job.value["id"] for job in jobs if job.value]
        if ids:
            self.gap()
        return ids

    def upload_test_file(self, index):
        """One file to open (rows D0.1 to D0.3): its asset, or None."""
        return upload_file(
            self.client, self.auth,
            file_name=config.stl_file_name("download", index),
            file_kind=self.file_kind,
            mime_type=config.STL_MIME_TYPE,
            resource_key=config.RESOURCE_KEY,
            size_mb=self.upload.file_mb,
            proxy_endpoint=self.upload.proxy_endpoint,
            test=config.TEST,
            step_prefix="D0.",
        )

    def gap(self):
        """Wait mix-start-gap-seconds with nothing running, so the setup's bump on Grafana is over before the main
        load starts. One row, D0.4, when it ends: the main load starts at that moment."""
        seconds = config.start_gap_seconds(self.environment.parsed_options)
        if not seconds:
            return
        logging.info("stl-proxy-mix: files to open are ready; waiting %g s before the main load", seconds)
        gevent.sleep(seconds)
        self.environment.events.request.fire(
            request_type="WAIT", name=config.GAP_ROW, response_time=seconds * 1000, response_length=0,
            exception=None, context={})
        logging.info("stl-proxy-mix: main load starts now")

    # ------------------------------------------------------------ both

    def done(self):
        """Nothing (more) to do: say so and stay idle. When every user is done the run stops by itself
        (common/autostop.py). Don't end the user: Locust would start a replacement that does the work again."""
        if not getattr(self, "work_done", False):
            self.work_done = True
            if self.role == "upload":
                config.roles.upload_finished()  # the downloading users stop once every uploading one is here
        gevent.sleep(config.IDLE_SECONDS)
