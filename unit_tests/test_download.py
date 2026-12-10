"""common/download.py: the download settings and limits, the download itself, and the files shared by a run."""

import types

import gevent
import pytest
from helpers import pressed_start

from common import download


def options(**changed):
    fields = {"download_files": 0, "download_opens_per_user": 20, "download_pause_seconds": 0.0}
    return types.SimpleNamespace(**{**fields, **changed})


def test_settings_as_typed():
    settings = download.download_settings(options(download_files=3, download_opens_per_user=0,
                                                  download_pause_seconds=1.5))
    assert (settings.files, settings.opens_per_user, settings.pause_seconds) == (3, 0, 1.5)


def test_settings_never_go_outside_their_limits():
    # Start refuses these on the dashboard; an edited or headless run gets them capped here.
    settings = download.download_settings(options(download_files=500, download_opens_per_user=-3,
                                                  download_pause_seconds=-1.0))
    assert (settings.files, settings.opens_per_user, settings.pause_seconds) == (download.MAX_FILES, 0, 0.0)
    assert download.download_settings(options(download_files=-2)).files == 0     # 0 = one per user


@pytest.mark.parametrize("files, users, uploaded", [
    (0, 6, 6), (0, 12, 12),          # 0: one per user
    (10, 6, 10),                     # as set
    (0, None, 1), (0, 0, 1),         # user count not known: at least one file
    (0, 500, download.MAX_FILES),    # never more than the limit
])
def test_files_to_upload(files, users, uploaded):
    assert download.files_to_upload(files, users) == uploaded


DOWNLOAD_TEST = {"DownloadUser": type("DownloadUser", (), {"opens_files": True})}
OTHER_TEST = {"ListUser": type("ListUser", (), {})}


@pytest.mark.parametrize("fields, reason", [
    ([], None),
    ([("download_files", "0"), ("user_count", "12"), ("download_opens_per_user", "0"),
      ("download_pause_seconds", "0")], None),
    ([("download_files", "10"), ("user_count", "10")], None),                  # one per user, as in the cases
    ([("download_files", "12"), ("user_count", "10")], None),                  # more files than users is fine
    ([("download_files", str(download.MAX_FILES)), ("user_count", "1")], None),
    ([("download_files", "1"), ("user_count", "10")], "download-files is 1, fewer than the 10 users"),
    ([("download_files", "9"), ("user_count", "10")], "download-files is 9, fewer than the 10 users"),
    ([("download_files", "0"), ("user_count", "80")], None),                   # the most: case D of the STL test
    ([("download_files", "80"), ("user_count", "80")], None),
    ([("download_files", "0"), ("user_count", "81")], "download-files 0 means one file per user, and 81 users"),
    ([("download_files", "81"), ("user_count", "81")], "download-files is 81: the most is 80"),
    ([("download_files", "-1")], "download-files is -1: use 0"),
    ([("download_opens_per_user", "-1")], "download-opens-per-user is -1"),
    ([("download_pause_seconds", "-0.5")], "download-pause-seconds is -0.5"),
])
def test_start_refuses_download_settings_that_cant_work(fields, reason):
    found = download._download_limits(pressed_start([("user_classes", "DownloadUser"), *fields],
                                                    available=DOWNLOAD_TEST))
    assert (found is None) if reason is None else found.startswith(reason)


MIXED_TEST = {"MixUser": type("MixUser", (), {"opens_files": True, "download_share": 0.5})}


@pytest.mark.parametrize("fields, reason", [
    ([("download_files", "0"), ("user_count", "80")], None),                   # 40 download: one file each
    ([("download_files", "0"), ("user_count", "160")], None),                  # 80 download: the most
    ([("download_files", "0"), ("user_count", "161")], None),                  # 80 download (rounded down)
    ([("download_files", "10"), ("user_count", "20")], None),                  # 10 download, 10 files
    ([("download_files", "0"), ("user_count", "162")],
     "download-files 0 means one file per user, and 81 users that download (of 162)"),
    ([("download_files", "9"), ("user_count", "20")], "download-files is 9, fewer than the 10 users that download (of 20)"),
])
def test_a_mixed_test_counts_only_the_users_that_download(fields, reason):
    found = download._download_limits(pressed_start([("user_classes", "MixUser"), *fields], available=MIXED_TEST))
    assert (found is None) if reason is None else found.startswith(reason)


@pytest.mark.parametrize("classes, users, expected", [
    ([DOWNLOAD_TEST["DownloadUser"]], 12, 12),
    ([MIXED_TEST["MixUser"]], 12, 6), ([MIXED_TEST["MixUser"]], 13, 6), ([MIXED_TEST["MixUser"]], 1, 0),
    ([MIXED_TEST["MixUser"]], None, None),
    ([OTHER_TEST["ListUser"]], 12, 12),                                        # no download class: all (unused)
])
def test_download_users(classes, users, expected):
    assert download.download_users(classes, users) == expected


def test_an_unknown_user_count_is_not_checked_against_the_files():
    start = pressed_start([("user_classes", "MixUser"), ("download_files", "3")], available=MIXED_TEST)
    assert download._download_limits(start) is None


def test_the_limits_are_only_for_download_tests():
    start = pressed_start([("user_classes", "ListUser"), ("download_files", "1"), ("user_count", "10")],
                          available=OTHER_TEST)
    assert download._download_limits(start) is None


@pytest.mark.parametrize("size_kb, label", [(15360, "15"), (15412, "15.1"), (205, "0.2"), (0, "0"), (None, "0")])
def test_size_label(size_kb, label):
    assert download.size_label(size_kb) == label


def test_same_size_compares_in_whole_kb_rounded_up():
    assert download.same_size(209715, 205)          # 204.8 KB, stored as 205
    assert download.same_size(1024, 1)
    assert not download.same_size(1025, 1)
    assert not download.same_size(104857, 205)      # half the file
    assert download.same_size(5, None)              # no size to compare with


class Streamed:
    """What download() needs from a streamed Locust response, and what it did with it."""

    def __init__(self, status=200, pieces=(), headers=None, cut_by=None, raw=True, text=""):
        self.status_code, self.pieces, self.cut_by, self.text = status, pieces, cut_by, text
        self.headers = headers if headers is not None else {"Content-Length": str(sum(len(p) for p in pieces))}
        self.raw = object() if raw else None
        self.error = None
        self.request_meta = {"response_time": 1, "response_length": 0}
        self.failed, self.closed, self.asked = None, False, None

    def iter_content(self, chunk_size):
        for piece in self.pieces:
            yield piece
        if self.cut_by is not None:
            raise self.cut_by

    def failure(self, reason):
        self.failed = reason

    def success(self):
        self.failed = False

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def fetch(answer, size_kb=None):
    def get(url, **kwargs):
        answer.asked = kwargs
        return answer
    client = types.SimpleNamespace(get=get)
    return download.download(client, "https://proxy.test/f?X-Amz-Signature=s", "2 GET proxy", size_kb=size_kb)


def test_a_whole_file_is_read_counted_and_thrown_away():
    answer = Streamed(pieces=[b"a" * 1024, b"b" * 1024])
    assert fetch(answer, size_kb=2) == 2048
    assert answer.failed is False
    assert answer.request_meta["response_length"] == 2048   # the bytes received, not the headers' promise
    assert answer.closed
    assert answer.asked["stream"] and answer.asked["catch_response"]
    assert answer.asked["timeout"] == download.DOWNLOAD_TIMEOUT
    assert "headers" not in answer.asked                    # no token to the proxy


def test_the_row_time_runs_until_the_last_byte():
    answer = Streamed(pieces=[b"a"])
    original = answer.iter_content

    def slow(chunk_size):
        gevent.sleep(0.05)
        yield from original(chunk_size)
    answer.iter_content = slow
    fetch(answer)
    assert answer.request_meta["response_time"] >= 50


def test_an_error_answer_fails_with_its_status_and_summary():
    answer = Streamed(status=403, text="<Error><Code>AccessDenied</Code></Error>")
    assert fetch(answer) is None
    assert answer.failed == "status 403: AccessDenied"
    assert answer.closed


class ReadTimeoutError(Exception):
    pass


def test_a_download_cut_off_midway_fails_with_its_cause():
    answer = Streamed(pieces=[b"a" * (2 * 1024 * 1024)], headers={},
                      cut_by=ConnectionError(ReadTimeoutError("https://proxy.test/f?X-Amz-Signature=s")))
    assert fetch(answer) is None
    assert answer.failed == "cut off after 2 MB: ConnectionError (ReadTimeoutError)"
    assert answer.request_meta["response_length"] == 2 * 1024 * 1024


def test_fewer_bytes_than_promised_fails():
    answer = Streamed(pieces=[b"a" * 10], headers={"Content-Length": "20"})
    assert fetch(answer) is None
    assert answer.failed == "incomplete download (fewer bytes than Content-Length)"


def test_a_file_of_another_size_than_the_asset_fails():
    answer = Streamed(pieces=[b"a" * 1024])
    assert fetch(answer, size_kb=300) is None
    assert answer.failed == "size differs from the asset's size"


def test_no_content_length_is_fine_when_the_size_matches():
    answer = Streamed(pieces=[b"a" * 1024], headers={})
    assert fetch(answer, size_kb=1) == 1024


def test_no_answer_at_all_is_not_closed():
    answer = Streamed(status=0, raw=False)
    answer.error = ConnectionError(ConnectionRefusedError())
    assert fetch(answer) is None
    assert answer.failed == "no response: ConnectionError (ConnectionRefusedError)"
    assert not answer.closed


def test_files_are_uploaded_once_and_the_others_wait():
    files = download.TestFiles()
    calls = []

    def upload():
        calls.append(1)
        gevent.sleep(0.05)
        return ["a1"]

    got = [gevent.spawn(files.get, upload) for _ in range(3)]
    gevent.joinall(got)
    assert calls == [1]
    assert [g.value for g in got] == [["a1"]] * 3


def test_a_failed_upload_gives_nothing_to_everyone_and_is_reported_once():
    files = download.TestFiles()
    got = [gevent.spawn(files.get, lambda: []) for _ in range(2)]
    gevent.joinall(got)
    assert [g.value for g in got] == [[], []]

    fired = []
    environment = types.SimpleNamespace(events=types.SimpleNamespace(
        request=types.SimpleNamespace(fire=lambda **kw: fired.append(kw))))
    files.report_none(environment)
    files.report_none(environment)
    assert len(fired) == 1 and fired[0]["request_type"] == "SETUP"


def test_an_upload_that_raises_still_lets_the_others_go_on():
    files = download.TestFiles()

    def upload():
        gevent.sleep(0.02)
        raise RuntimeError("stopped")

    first = gevent.spawn(files.get, upload)
    second = gevent.spawn(files.get, lambda: ["never"])
    gevent.joinall([first, second])
    assert isinstance(first.exception, RuntimeError)
    assert second.value == []


def test_a_new_run_uploads_again():
    files = download.TestFiles()
    assert files.get(lambda: ["run1"]) == ["run1"]
    assert files.get(lambda: ["other"]) == ["run1"]   # same run: the first upload's files
    download._new_run()
    assert files.get(lambda: ["run2"]) == ["run2"]


@pytest.mark.parametrize("headers, status", [
    ({"cf-cache-status": "HIT", "Age": "13"}, "HIT"),
    ({"CF-Cache-Status": "MISS"}, "MISS"),          # any spelling of the name
    ({"cf-cache-status": " hit "}, "HIT"),          # any spelling of the value
    ({"cf-cache-status": "DYNAMIC"}, "DYNAMIC"),    # every other Cloudflare value, as sent
    ({"cf-cache-status": "EXPIRED"}, "EXPIRED"),
    ({"cf-cache-status": "bypass"}, "BYPASS"),
    ({"cf-cache-status": ""}, "none"),              # empty, missing, or no answer at all
    ({"Content-Length": "5"}, "none"),
    ({}, "none"),
    (None, "none"),
    ({"cf-cache-status": "MISS; age=3"}, "unexpected"),   # not one word: can't split the table
    ({"cf-cache-status": "X" * 21}, "unexpected"),
    ({"cf-cache-status": "HIT 12"}, "unexpected"),
])
def test_cache_status(headers, status):
    assert download.cache_status(headers) == status


@pytest.mark.parametrize("headers, status", [
    ({"X-Cache-Status": "MISS"}, "MISS"),           # nginx's header, any spelling of the name
    ({"x-cache-status": "hit"}, "HIT"),
    ({"x-cache-status": "EXPIRED"}, "EXPIRED"),
    ({"cf-cache-status": "HIT"}, "none"),           # Cloudflare's header is not nginx's
    ({"x-cache-status": "MISS from x"}, "unexpected"),
])
def test_nginx_cache_status(headers, status):
    assert download.cache_status(headers, download.PROXY_CACHE_HEADER) == status


def test_the_row_is_split_by_both_caches_without_the_age():
    hit = Streamed(pieces=[b"a" * 1024], headers={"Content-Length": "1024", "cf-cache-status": "HIT", "Age": "13",
                                                  "X-Cache-Status": "MISS"})
    fetch(hit, size_kb=1)
    assert hit.request_meta["name"] == "2 GET proxy (cf HIT, nginx MISS)"
    failed = Streamed(status=403, headers={"cf-cache-status": "MISS"}, text="<Error><Code>AccessDenied</Code></Error>")
    fetch(failed)
    assert failed.request_meta["name"] == "2 GET proxy (cf MISS, nginx none)"
    none = Streamed(status=0, raw=False, headers={})
    none.error = ConnectionError(ConnectionRefusedError())
    fetch(none)
    assert none.request_meta["name"] == "2 GET proxy (cf none, nginx none)"
    nginx_hit = Streamed(pieces=[b"a" * 1024], headers={"Content-Length": "1024", "cf-cache-status": "DYNAMIC",
                                                        "x-cache-status": "HIT"})
    fetch(nginx_hit, size_kb=1)
    assert nginx_hit.request_meta["name"] == "2 GET proxy (cf DYNAMIC, nginx HIT)"


def test_each_user_gets_a_file_of_its_own():
    files = download.TestFiles()
    assert files.assign() is None                   # nothing uploaded yet
    files.get(lambda: ["a1", "a2", "a3"])
    assert [files.assign() for _ in range(3)] == ["a1", "a2", "a3"]   # 3 users, 3 different files
    download._new_run()
    assert files.assign() is None                   # a new run starts with nothing, from the first file
    files.get(lambda: ["b1", "b2"])
    assert files.assign() == "b1"


class Clock:
    """time.monotonic and gevent.sleep for LinkClock, without waiting."""

    def __init__(self, monkeypatch):
        self.now, self.slept = 100.0, []
        monkeypatch.setattr(download.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(download.gevent, "sleep", self.sleep)

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


def test_a_users_links_are_a_second_apart(monkeypatch):
    clock, links = Clock(monkeypatch), download.LinkClock()
    links.wait()
    assert clock.slept == []                        # the first link: no wait
    links.mark()
    clock.now += 0.3                                # a fast download (a small file)
    links.wait()
    assert clock.slept == [0.7]                     # waits out the rest of the second
    links.mark()
    clock.now += 4.0                                # a 15 MB download: longer than a second
    links.wait()
    assert clock.slept == [0.7]                     # no wait


def test_open_file_spaces_its_links_and_marks_even_a_failed_one(monkeypatch):
    clock, links = Clock(monkeypatch), download.LinkClock()
    asked = []

    def post(*_args, **_kwargs):
        asked.append(clock.now)
        raise RuntimeError("cut off by Stop")
    client = types.SimpleNamespace(post=post)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            download.open_file(client, {}, "a1", links)
    assert asked == [100.0, 101.0]


@pytest.fixture
def downloads(monkeypatch):
    """The Downloads tab's list, empty and in memory only."""
    from common import download_log, record_list
    monkeypatch.setattr(record_list, "_lists", list(record_list._lists))
    rows = record_list.RecordList("downloads", "Downloads", download_log.COLUMNS, summary=download_log.summarize)
    monkeypatch.setattr(download_log, "LIST", rows)
    return rows


def fetch_logged(answer, size_kb=None):
    client = types.SimpleNamespace(get=lambda url, **kwargs: answer)
    return download.download(client, "https://proxy.test/f.stl?X-Amz-Signature=secret", "2 GET proxy",
                             size_kb=size_kb, log={"test": "t", "user": 2, "asset": "a1"})


def test_every_download_is_listed_on_the_downloads_tab(downloads):
    fetch_logged(Streamed(pieces=[b"a" * 1024], headers={"Content-Length": "1024", "cf-cache-status": "DYNAMIC",
                                                         "X-Cache-Status": "MISS", "x-amz-request-id": "tx1",
                                                         "Age": "0"}), size_kb=1)
    fetch_logged(Streamed(status=403, headers={"x-amz-request-id": "tx2"},
                          text="<Error><Code>AccessDenied</Code></Error>"))
    first, second = downloads.records
    assert (first["result"], first["cache"], first["proxy_cache"], first["amz"], first["status"], first["user"]) == (
        "ok", "DYNAMIC", "MISS", "tx1", 200, 2)
    assert first["url"] == "https://proxy.test/f.stl" and "secret" not in str(first)
    assert (second["result"], second["cache"], second["proxy_cache"], second["status"]) == (
        "status 403: AccessDenied", "none", "none", 403)


def test_a_download_cut_off_by_stop_is_still_listed(downloads):
    import gevent
    answer = Streamed(pieces=[b"a"], headers={}, cut_by=gevent.GreenletExit())
    with pytest.raises(gevent.GreenletExit):
        fetch_logged(answer)
    assert downloads.records[0]["result"] == "stopped" and answer.closed


def test_open_file_names_its_rows_with_the_prefix(monkeypatch):
    names = []

    def post(_client, name, *_args, **_kwargs):
        names.append(name)
        return {"url": "https://proxy.test/f.stl?X-Amz-Signature=s", "size": 15360}

    monkeypatch.setattr(download, "gql_post", post)
    monkeypatch.setattr(download, "download", lambda _client, _url, name, **_kwargs: names.append(name) or 1)
    assert download.open_file(None, {}, "a1", download.LinkClock(), step_prefix="D")
    assert names == ["D1 asset url", "D2 GET proxy 15 MB"]
