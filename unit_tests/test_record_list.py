"""common/record_list.py (a dashboard tab's rows, kept in a file across restarts) and common/test_data.py on it."""

import pytest

from common import record_list, test_data
from common.record_list import RecordList

MB = 1024 * 1024
COLUMNS = [("test", "Test"), ("key", "Storage key")]


@pytest.fixture
def data_file(tmp_path):
    """Where a list is saved, in a temporary folder (as on the VM)."""
    path = tmp_path / "data" / "list.csv"
    path.parent.mkdir()
    return path


@pytest.fixture(autouse=True)
def no_new_tabs(monkeypatch):
    """Lists made by a test don't stay registered for the dashboard."""
    monkeypatch.setattr(record_list, "_lists", list(record_list._lists))


def new_list(path, **kwargs):
    return RecordList("rows", "Rows", COLUMNS, file=str(path) if path else "", **kwargs)


def restart(path, **kwargs):
    """What a Locust restart does: a list with nothing in memory, the file read back."""
    rows = new_list(path, **kwargs)
    rows.load()
    return rows


def keys(rows):
    return [record["key"] for record in rows.records]


def test_rows_are_saved_and_read_back_after_a_restart(data_file):
    rows = new_list(data_file)
    for number in (1, 2, 3):
        rows.add({"test": "t", "key": f"k/{number}"})
    lines = data_file.read_text().splitlines()
    assert lines[0] == "Run started,Test,Storage key" and len(lines) == 4

    rows = restart(data_file)
    assert keys(rows) == ["k/1", "k/2", "k/3"]
    rows.load()                              # reading twice doesn't list them twice
    assert keys(rows) == ["k/1", "k/2", "k/3"]

    rows.add({"test": "t", "key": "k/4"})
    assert [row[2] for row in rows.all_rows()] == ["k/1", "k/2", "k/3", "k/4"]


def test_a_missing_column_is_left_empty(data_file):
    rows = new_list(data_file)
    assert rows.add({"key": "k/1"})["test"] == ""


def test_the_tab_gets_the_newest_rows_and_the_csv_all_of_them(data_file):
    rows = new_list(data_file, shown_rows=2)
    for number in (1, 2, 3):
        rows.add({"test": "t", "key": f"k/{number}"})
    assert [row["key"] for row in rows.tab_rows()] == ["k/3", "k/2"]            # newest first
    rows = restart(data_file, shown_rows=2)
    assert keys(rows) == ["k/2", "k/3"]
    assert len(rows.all_rows()) == 3


def test_the_summary_row_is_on_top_and_counts_the_latest_run_only(data_file, monkeypatch):
    rows = new_list(data_file, summary=lambda latest: {"key": f"{len(latest)} rows"})
    assert rows.tab_rows() == []                                                 # nothing yet: no summary
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    rows.add({"key": "k/1"})
    rows.add({"key": "k/2"})
    monkeypatch.setitem(record_list._run_started, "at", "run 2")
    rows.add({"key": "k/3"})
    assert [row["key"] for row in rows.tab_rows()] == ["1 rows", "k/3", "k/2", "k/1"]
    assert rows.csv_text().count("rows") == 0                                    # not in the CSV


def test_the_latest_run_csv(data_file, monkeypatch):
    rows = new_list(data_file)
    monkeypatch.setitem(record_list._run_started, "at", "run 1")
    rows.add({"key": "k/1"})
    monkeypatch.setitem(record_list._run_started, "at", "run 2")
    rows.add({"key": "k/2"})
    assert rows.csv_text(latest=True).splitlines()[1:] == ["run 2,,k/2"]
    assert len(rows.csv_text().splitlines()) == 3


def test_a_key_with_commas_and_quotes_survives(data_file):
    odd_key = 'folder/"name", with a comma.stl'
    new_list(data_file).add({"test": "t", "key": odd_key})
    rows = restart(data_file)
    assert keys(rows) == [odd_key] and rows.all_rows()[0][2] == odd_key


def test_a_file_that_cannot_be_written_falls_back_to_memory(data_file, caplog):
    rows = new_list(data_file.parent / "no-such-folder" / "list.csv")
    rows.add({"key": "k/1"})
    rows.add({"key": "k/2"})
    assert keys(rows) == ["k/1", "k/2"] and rows.usable is False
    assert [row[2] for row in rows.all_rows()] == ["k/1", "k/2"]                 # the CSV still works
    assert sum("can't write" in record.getMessage() for record in caplog.records) == 1   # said once, not per row


def test_a_file_with_other_columns_is_set_aside(data_file):
    data_file.write_text("Old,Columns\n1,2\n")
    rows = restart(data_file)
    assert rows.records == [] and not data_file.exists()
    kept = [path.name for path in data_file.parent.iterdir()]
    assert len(kept) == 1 and kept[0].startswith("list.csv.") and kept[0].endswith(".old")

    rows.add({"key": "k/1"})                                                     # a new file is started
    assert data_file.read_text().splitlines()[0] == "Run started,Test,Storage key"


def test_a_row_cut_off_by_a_crash_does_not_damage_the_rest(data_file):
    new_list(data_file).add({"test": "t", "key": "k/1"})
    with open(data_file, "a", newline="") as f:
        f.write("\r\n2026-01-01 00:00:00,t")         # an empty line, then half a row without a line end
    rows = restart(data_file)
    assert keys(rows) == ["k/1"]

    rows.add({"test": "t", "key": "k/3"})            # starts on a line of its own
    saved = rows.all_rows()
    assert [row[2] for row in saved] == ["k/1", "k/3"] and all(len(row) == 3 for row in saved)


def test_without_a_file_the_list_is_in_memory_only():
    rows = new_list(None)
    rows.add({"key": "k/1"})
    rows.load()
    assert keys(rows) == ["k/1"] and [row[2] for row in rows.all_rows()] == ["k/1"]


@pytest.mark.parametrize("env, expected", [
    ({"RATA_DOWNLOADS_FILE": "/x/d.csv", "RATA_TEST_DATA_FILE": "/home/locust/test-data.csv"}, "/x/d.csv"),
    ({"RATA_TEST_DATA_FILE": "/home/locust/test-data.csv"}, "/home/locust/downloads.csv"),   # the VM: same volume
    ({}, ""),                                                                                 # memory only
])
def test_file_next_to(monkeypatch, env, expected):
    for name in ("RATA_DOWNLOADS_FILE", "RATA_TEST_DATA_FILE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert record_list.file_next_to("RATA_DOWNLOADS_FILE", "downloads.csv").replace("\\", "/") == expected


# ---------------------------------------------------------------- the Test data tab (common/test_data.py)

@pytest.fixture
def test_data_list(monkeypatch, data_file):
    rows = new_list(data_file)
    rows.columns, rows.keys, rows.header = test_data.LIST.columns, test_data.LIST.keys, test_data.LIST.header
    monkeypatch.setattr(test_data, "LIST", rows)
    return rows


def test_what_is_known_about_the_asset_row(test_data_list):
    test_data.record_upload("stl", "res|key", "k/1", 15 * MB, "asset-1")
    test_data.record_upload("stl", "res|key", "k/2", MB, None)
    test_data.record_upload("stl", "res|key", "k/3", MB, None, answered=False)
    assert [(r["asset"], r["row"]) for r in test_data_list.records] == [
        ("asset-1", "created"), ("", "missing (step 3 failed)"), ("", "unknown (stopped during step 3)")]
    assert test_data_list.records[0]["mb"] == 15.0 and test_data_list.records[0]["resource"] == "res|key"


def test_the_test_data_columns_are_those_of_the_file_on_the_vm():
    # The VM's file (RATA_TEST_DATA_FILE) was written with these: other columns would set it aside.
    assert test_data.LIST.header == ["Run started", "Test", "Asset id", "Asset row", "Storage key", "Size (MB)",
                                     "Resource key"]


def test_the_csv_links_are_named_after_the_list(monkeypatch):
    import types
    monkeypatch.setattr(record_list, "_lists", [])
    new_list(None)
    RecordList("downloads", "Downloads", COLUMNS, csv_name="opened files")
    app = types.SimpleNamespace(after_request=lambda f: f, add_url_rule=lambda *a, **k: None)
    web_ui = types.SimpleNamespace(template_args={}, app=app, auth_required_if_enabled=lambda f: f)
    record_list._add_tabs(environment=None, web_ui=web_ui)
    assert [link["title"] for link in web_ui.template_args["extended_csv_files"]] == [
        "Download rows CSV (latest run)", "Download rows CSV (all runs)",
        "Download opened files CSV (latest run)", "Download opened files CSV (all runs)"]
