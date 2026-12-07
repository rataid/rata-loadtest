"""
Load test: STL presigned upload through the Linode assets proxy (sandbox).

Each Locust user acts like one designer dropping files on Design Export.
For every file it does what Stackboard does (common/upload.py):
  1. generatePresignedUploadUrl  (GraphQL, gateway)
  2. PUT the file                (Linode assets proxy -> bucket)
  3. createAssetFromKey          (GraphQL, gateway)
It uploads 3 files at a time (same as Stackboard). After its drops
("upload-batches-per-user", default 1) the user is done and stays idle; when every user is done, the run stops by
itself (common/autostop.py).

This file is only the flow. The STL specifics are in _config.py; the upload steps and the upload-* form
fields are shared with other upload tests in common/upload.py; the token field is in common/.
"""

import time

import gevent
from gevent.pool import Pool
from locust import HttpUser, constant, task

from common import auth_headers, report_missing_token, token
from common.upload import report_batch, upload_file, upload_settings
from common.config import load_config

config = load_config(__file__)  # this folder's _config.py: what makes this test this test


class StlPresignUploadUser(HttpUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).
    # Pauses are handled in the task (upload-wait-seconds, and idle when done).
    wait_time = constant(0)
    form_fields = config.FORM_FIELDS  # the custom parameters it reads
    form_cases = ("stl-case", config.CASES)  # the case dropdown (common/cases.py)
    # The file each upload sends; common/upload.py builds it once at Start.
    file_kind = config.FILE_KIND
    default_file_mb = config.DEFAULT_FILE_MB
    default_files_per_batch = config.DEFAULT_FILES_PER_BATCH

    def on_start(self):
        # The upload-* fields, with 0 replaced by this test's defaults (25 files of 15 MB, see _config.py).
        self.upload = upload_settings(self.environment.parsed_options,
                                      self.default_file_mb, self.default_files_per_batch)
        self.batches_done = 0
        self.pool = None
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        if not self.ready:
            # Shown on the results page (Failures tab); the user then has nothing to do. On the dashboard Start
            # already refuses an empty token, so this is for runs without it (a dry run).
            report_missing_token(self.environment)

    def on_stop(self):
        # Locust stops the user itself; also stop its uploads that are still running.
        if self.pool is not None:
            self.pool.kill()

    @task
    def upload_batch(self):
        """One Design Export drop: all files, 'upload-parallel' at a time, then one batch row."""
        limit = self.upload.batches_per_user
        if not self.ready or (limit and self.batches_done >= limit):
            # Nothing (more) to do: say so and stay idle. When every user is done the run stops by itself
            # (common/autostop.py). Don't end the user here: Locust would start a replacement that uploads again.
            self.work_done = True
            gevent.sleep(config.IDLE_SECONDS)
            return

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
        """One STL file: presign, PUT through the proxy, create the asset. The asset when it was created, else None."""
        return upload_file(
            self.client, self.auth,
            file_name=config.stl_file_name(index, total),
            file_kind=self.file_kind,
            mime_type=config.STL_MIME_TYPE,
            resource_key=config.RESOURCE_KEY,
            size_mb=self.upload.file_mb,
            proxy_endpoint=self.upload.proxy_endpoint,
            test="stl-presign-upload",
        )
