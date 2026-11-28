"""
Load test: STL presigned upload through the Linode assets proxy (sandbox).

Each Locust user acts like one designer dropping files on Design Export.
For every file it does what Stackboard does:
  1. generatePresignedUploadUrl  (GraphQL, gateway)
  2. PUT the file                (Linode assets proxy -> bucket)
  3. createAssetFromKey          (GraphQL, gateway)
It uploads 3 files at a time (same as Stackboard). After its batches
("batches-per-user", default 1) the user stays idle until the test is stopped.

This file is only the flow. Settings, queries and helpers are in _stl_presign_upload.py; the token field and
request helpers shared with the other tests are in common/ at the repo root.
"""

import time

import gevent
from gevent.pool import Pool
from locust import HttpUser, constant, task

from common import auth_headers, failure_reason, gql_post, report_missing_token, token
from _stl_presign_upload import (
    CREATE_ASSET_MUTATION, GRAPHQL_TIMEOUT, IDLE_SECONDS, PRESIGN_MUTATION, RESOURCE_KEY, STL_MIME_TYPE,
    UPLOAD_TIMEOUT, payload, report_batch, stl_file_name, upload_target,
)


class StlPresignUploadUser(HttpUser):
    # No host here: the target is the Host field on the start form (sandbox: https://gateway-sandbox-dynamic.rata.id).
    # Pauses are handled in the task (wait-seconds, and idle when done).
    wait_time = constant(0)

    def on_start(self):
        self.opts = self.environment.parsed_options
        self.batches_done = 0
        self.pool = None
        self.auth = auth_headers(self.environment)
        self.ready = bool(token(self.environment))
        if not self.ready:
            # Shown on the results page (Failures tab). The user then stays idle.
            report_missing_token(self.environment)

    def on_stop(self):
        # Locust stops the user itself; also stop its uploads that are still running.
        if self.pool is not None:
            self.pool.kill()

    @task
    def upload_batch(self):
        """One Design Export drop: all files, 'parallel' at a time, then one batch row."""
        limit = self.opts.batches_per_user
        if not self.ready or (limit and self.batches_done >= limit):
            # Nothing (more) to do: stay idle until the test is stopped.
            gevent.sleep(IDLE_SECONDS)
            return

        total = max(1, self.opts.files_per_batch)
        started = time.time()
        self.pool = Pool(max(1, self.opts.parallel))
        jobs = [self.pool.spawn(self.upload_one, i, total) for i in range(total)]
        self.pool.join()
        failed = sum(1 for job in jobs if not job.value)
        self.batches_done += 1
        report_batch(self.environment, total, failed, started)

        if not limit or self.batches_done < limit:
            gevent.sleep(self.opts.wait_seconds)

    def upload_one(self, index, total):
        """Upload one file (all 3 steps). Returns True when its asset was created."""
        # 1. Ask the backend for an upload link.
        presigned = self.gql(
            "1 generatePresignedUploadUrl", PRESIGN_MUTATION,
            {"input": {"resourceKey": RESOURCE_KEY, "fileName": stl_file_name(index, total),
                       "mimeType": STL_MIME_TYPE}},
            "generatePresignedUploadUrl",
        )
        if not presigned:
            return False

        # 2. PUT the file to that link, through the proxy like the frontend.
        #    Absolute URL, and no Authorization header: the link itself is the permission.
        url, route = upload_target(presigned["uploadUrl"], self.opts.proxy_endpoint)
        with self.client.put(
            url,
            data=payload(self.opts.file_mb),
            headers={"Content-Type": STL_MIME_TYPE},
            name=f"2 PUT {route} ({self.opts.file_mb:g} MB)",
            timeout=UPLOAD_TIMEOUT,
            catch_response=True,
        ) as res:
            if res.status_code != 200:
                res.failure(failure_reason(res))
                return False
            res.success()

        # 3. Tell the backend the file is there, so it records the asset.
        asset = self.gql(
            "3 createAssetFromKey", CREATE_ASSET_MUTATION,
            {"input": {"key": presigned["key"], "resourceKey": RESOURCE_KEY}},
            "createAssetFromKey",
        )
        return bool(asset)

    def gql(self, name, query, variables, field):
        """POST a GraphQL mutation. Returns data[field], or None after recording the failure."""
        return gql_post(self.client, name, query, variables, field, self.auth, GRAPHQL_TIMEOUT)
