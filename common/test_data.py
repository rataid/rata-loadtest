"""
A list of the test data the tests created on the target, for a person to review and delete. Nothing is deleted
automatically.

On the dashboard:
  - a "Test data" tab: one row per uploaded file (newest first), with its asset id, storage key and size, and what
    is known about its asset row:
        created                            the file is in the bucket and has its asset row
        missing (step 3 failed)            only the file is in the bucket
        unknown (stopped during step 3)    the file is in the bucket; Stop cut the answer off, so the asset row may
                                           or may not exist
  - "Download Data" → "Download test data CSV (latest run)" and "(all runs)", to hand to whoever deletes them.

Where the list is kept (common/record_list.py, shared with the Downloads tab):
  - in memory, for this Locust process (column "Run started" tells the runs apart);
  - and in a CSV file when RATA_TEST_DATA_FILE names one (the VM does, see vm/docker-compose.yml). Every row is
    added to the file as it is made and read back at startup, so a Locust restart or crash doesn't lose the list.
    Rows stay in it after the data was deleted; SRE can empty the file when it is no longer needed.
Without that file the list is gone after a Locust restart, so download the CSV after each run. Leftovers can also be
found by each test's resource key (see the test's README, "After the test").
"""

import os

from common.record_list import RecordList

LIST = RecordList(
    "test-data", "Test data",
    [
        ("test", "Test"),
        ("asset", "Asset id"),
        ("row", "Asset row"),
        ("key", "Storage key"),
        ("mb", "Size (MB)"),
        ("resource", "Resource key"),
    ],
    file=os.environ.get("RATA_TEST_DATA_FILE", ""),
)


def record_upload(test, resource_key, storage_key, size_bytes, asset_id, answered=True):
    """Call once a file reached storage (its PUT succeeded), whatever happened to its asset row.

    `answered` is False when step 3 was cut off (Stop): nobody knows then whether the asset row was made.
    """
    if asset_id:
        row = "created"
    elif answered:
        row = "missing (step 3 failed)"
    else:
        row = "unknown (stopped during step 3)"
    return LIST.add({
        "test": test,
        "asset": asset_id or "",
        "row": row,
        "key": storage_key,
        "mb": round(size_bytes / (1024 * 1024), 2),
        "resource": resource_key,
    })
