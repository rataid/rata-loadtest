"""common/upload.py: the upload settings, their limits, and where a file is sent."""

import types

import pytest
from helpers import pressed_start

from common import upload


def options(**changed):
    fields = {"upload_file_mb": 0.0, "upload_files_per_batch": 0, "upload_batches_per_user": 1,
              "upload_parallel": 3, "upload_wait_seconds": 10.0, "upload_proxy_endpoint": "https://proxy.test"}
    return types.SimpleNamespace(**{**fields, **changed})


def test_fields_left_at_0_use_the_tests_defaults():
    settings = upload.upload_settings(options(), 15.0, 25)
    assert (settings.file_mb, settings.files_per_batch) == (15.0, 25)
    assert (settings.batches_per_user, settings.parallel, settings.wait_seconds) == (1, 3, 10.0)


def test_typed_values_win():
    settings = upload.upload_settings(options(upload_file_mb=0.5, upload_files_per_batch=4, upload_parallel=0), 15.0, 25)
    assert (settings.file_mb, settings.files_per_batch) == (0.5, 4)
    assert settings.parallel == 1          # at least one upload at a time


def test_size_and_parallel_never_go_over_their_limits():
    # Start refuses these on the dashboard; an edited or headless run gets them capped here.
    settings = upload.upload_settings(options(upload_file_mb=1500.0, upload_parallel=300), 15.0, 25)
    assert (settings.file_mb, settings.parallel) == (upload.MAX_FILE_MB, upload.MAX_PARALLEL)


UPLOAD_TEST = {"UploadUser": type("UploadUser", (), {"file_kind": "stl"})}
OTHER_TEST = {"ListUser": type("ListUser", (), {})}


@pytest.mark.parametrize("fields, reason", [
    ([], None),
    ([("upload_file_mb", "100"), ("upload_parallel", "10")], None),      # exactly at the limits
    ([("upload_file_mb", "-5")], None),                                  # below 0 means the test's default
    ([("upload_file_mb", "100.1")], "upload-file-mb is 100.1: the most is 100"),
    ([("upload_file_mb", "1500")], "upload-file-mb is 1500: the most is 100"),
    ([("upload_parallel", "11")], "upload-parallel is 11: the most is 10"),
])
def test_start_refuses_values_over_the_limits(fields, reason):
    answer = upload._upload_limits(pressed_start(fields, available=UPLOAD_TEST))
    assert answer is None if reason is None else reason in answer


def test_the_limits_are_for_upload_tests_only():
    # Another test's Start still sends the hidden upload fields; nothing reads them there.
    assert upload._upload_limits(pressed_start([("upload_file_mb", "1500")], available=OTHER_TEST)) is None


LINODE_LINK = "https://assets-dynamic-dev.sg-sin-1.linodeobjects.com/a/b/c.stl?X-Amz-Signature=s&x=1"


def test_a_linode_link_goes_to_the_proxy_with_the_same_path_and_query():
    assert upload.upload_target(LINODE_LINK, "https://proxy.test") == (
        "https://proxy.test/a/b/c.stl?X-Amz-Signature=s&x=1", "proxy")
    assert upload.upload_target(LINODE_LINK, "https://proxy.test/")[0] == (
        "https://proxy.test/a/b/c.stl?X-Amz-Signature=s&x=1")              # no double slash


def test_without_a_proxy_the_linode_link_is_used_and_labelled():
    assert upload.upload_target(LINODE_LINK, "") == (LINODE_LINK, "direct to Linode")
    assert upload.upload_target(LINODE_LINK, "  ") == (LINODE_LINK, "direct to Linode")


def test_a_link_that_is_not_linodes_is_kept():
    already_proxy = "https://proxy-sandbox-dynamic.rata.id/a/b/c.stl?X-Amz-Signature=s"
    assert upload.upload_target(already_proxy, "https://proxy.test") == (already_proxy, "proxy")
    # Only a real *.linodeobjects.com host is rewritten, not a name that merely contains it.
    lookalike = "https://linodeobjects.com.example.org/a"
    assert upload.upload_target(lookalike, "https://proxy.test")[0] == lookalike
