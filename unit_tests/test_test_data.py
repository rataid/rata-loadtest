"""common/test_data.py: the list of created test data, and the file that keeps it across restarts."""

import pytest

from common import test_data

MB = 1024 * 1024


@pytest.fixture
def data_file(tmp_path, monkeypatch):
    """An empty list, saved to a file in a temporary folder (as on the VM)."""
    path = tmp_path / "data" / "test-data.csv"
    path.parent.mkdir()
    monkeypatch.setattr(test_data, "FILE", str(path))
    monkeypatch.setattr(test_data, "_records", [])
    monkeypatch.setattr(test_data, "_file", {"usable": True, "loaded": False})
    return path


def restart(monkeypatch):
    """What a Locust restart does to the list: memory is empty, the file is read back."""
    monkeypatch.setattr(test_data, "_records", [])
    monkeypatch.setattr(test_data, "_file", {"usable": True, "loaded": False})
    test_data._load()


def keys():
    return [record["key"] for record in test_data._records]


def test_what_is_known_about_the_asset_row(data_file):
    test_data.record_upload("stl", "res|key", "k/1", 15 * MB, "asset-1")
    test_data.record_upload("stl", "res|key", "k/2", MB, None)
    test_data.record_upload("stl", "res|key", "k/3", MB, None, answered=False)
    assert [(r["asset"], r["row"]) for r in test_data._records] == [
        ("asset-1", "created"), ("", "missing (step 3 failed)"), ("", "unknown (stopped during step 3)")]
    assert test_data._records[0]["mb"] == 15.0 and test_data._records[0]["resource"] == "res|key"


def test_rows_are_saved_and_read_back_after_a_restart(data_file, monkeypatch):
    for number in (1, 2, 3):
        test_data.record_upload("stl", "res|key", f"k/{number}", MB, f"asset-{number}")
    lines = data_file.read_text().splitlines()
    assert lines[0] == ",".join(test_data.HEADER) and len(lines) == 4

    restart(monkeypatch)
    assert keys() == ["k/1", "k/2", "k/3"]
    test_data._load()                      # reading twice doesn't list them twice
    assert keys() == ["k/1", "k/2", "k/3"]

    test_data.record_upload("stl", "res|key", "k/4", MB, "asset-4")
    assert [row[4] for row in test_data._all_rows()] == ["k/1", "k/2", "k/3", "k/4"]


def test_the_tab_gets_the_newest_rows_and_the_csv_all_of_them(data_file, monkeypatch):
    monkeypatch.setattr(test_data, "SHOWN_ROWS", 2)
    for number in (1, 2, 3):
        test_data.record_upload("stl", "res|key", f"k/{number}", MB, f"asset-{number}")
    restart(monkeypatch)
    assert keys() == ["k/2", "k/3"]
    assert len(test_data._all_rows()) == 3


def test_a_key_with_commas_and_quotes_survives(data_file, monkeypatch):
    odd_key = 'folder/"name", with a comma.stl'
    test_data.record_upload("stl", "res|key", odd_key, MB, "asset-1")
    restart(monkeypatch)
    assert keys() == [odd_key] and test_data._all_rows()[0][4] == odd_key


def test_a_file_that_cannot_be_written_falls_back_to_memory(data_file, monkeypatch, caplog):
    monkeypatch.setattr(test_data, "FILE", str(data_file.parent / "no-such-folder" / "test-data.csv"))
    test_data.record_upload("stl", "res|key", "k/1", MB, "asset-1")
    test_data.record_upload("stl", "res|key", "k/2", MB, "asset-2")
    assert keys() == ["k/1", "k/2"] and test_data._file["usable"] is False
    assert [row[4] for row in test_data._all_rows()] == ["k/1", "k/2"]          # the CSV still works
    assert sum("can't write" in record.getMessage() for record in caplog.records) == 1   # said once, not per row


def test_a_file_with_other_columns_is_set_aside(data_file):
    data_file.write_text("Old,Columns\n1,2\n")
    test_data._load()
    assert test_data._records == [] and not data_file.exists()
    kept = [path.name for path in data_file.parent.iterdir()]
    assert len(kept) == 1 and kept[0].startswith("test-data.csv.") and kept[0].endswith(".old")

    test_data.record_upload("stl", "res|key", "k/1", MB, "asset-1")             # a new file is started
    assert data_file.read_text().splitlines()[0] == ",".join(test_data.HEADER)


def test_a_row_cut_off_by_a_crash_does_not_damage_the_rest(data_file, monkeypatch):
    test_data.record_upload("stl", "res|key", "k/1", MB, "asset-1")
    with open(data_file, "a", newline="") as f:
        f.write("\r\n2026-01-01 00:00:00,stl,asset-2")       # an empty line, then half a row without a line end
    restart(monkeypatch)
    assert keys() == ["k/1"]

    test_data.record_upload("stl", "res|key", "k/3", MB, "asset-3")   # starts on a line of its own
    rows = test_data._all_rows()
    assert [row[4] for row in rows] == ["k/1", "k/3"]
    assert all(len(row) == len(test_data.KEYS) for row in rows)


def test_without_a_file_the_list_is_in_memory_only(monkeypatch):
    monkeypatch.setattr(test_data, "FILE", "")
    monkeypatch.setattr(test_data, "_records", [])
    monkeypatch.setattr(test_data, "_file", {"usable": False, "loaded": False})
    test_data.record_upload("stl", "res|key", "k/1", MB, "asset-1")
    test_data._load()
    assert keys() == ["k/1"] and [row[4] for row in test_data._all_rows()] == ["k/1"]
