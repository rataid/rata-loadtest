"""common/config.py: every test folder gets its own _config.py, though the file name is the same everywhere."""

import pytest

from common.config import load_config


def folder_with_config(tmp_path, name, source):
    """A test folder with this _config.py; returns the path of its locustfile (what a test passes as __file__)."""
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "_config.py").write_text(source)
    return str(folder / "locustfile.py")


def test_each_folder_gets_its_own_config(tmp_path):
    one = load_config(folder_with_config(tmp_path, "order-list", "VALUE = 1\n"))
    two = load_config(folder_with_config(tmp_path, "stl-presign-upload", "VALUE = 2\n"))
    assert (one.VALUE, two.VALUE) == (1, 2)


def test_loaded_once_per_folder(tmp_path):
    locustfile = folder_with_config(tmp_path, "order-list", "VALUE = 1\n")
    assert load_config(locustfile) is load_config(locustfile)


def test_names_that_differ_only_in_dash_and_underscore(tmp_path):
    one = load_config(folder_with_config(tmp_path, "a-b", "VALUE = 1\n"))
    two = load_config(folder_with_config(tmp_path, "a_b", "VALUE = 2\n"))
    assert (one.VALUE, two.VALUE) == (1, 2)


def test_the_same_folder_name_in_two_places(tmp_path):
    one = load_config(folder_with_config(tmp_path / "first", "order-list", "VALUE = 1\n"))
    two = load_config(folder_with_config(tmp_path / "second", "order-list", "VALUE = 2\n"))
    assert (one.VALUE, two.VALUE) == (1, 2)


def test_a_config_that_fails_is_not_kept(tmp_path):
    locustfile = folder_with_config(tmp_path, "broken", "raise RuntimeError('boom')\n")
    with pytest.raises(RuntimeError, match="boom"):
        load_config(locustfile)
    folder_with_config(tmp_path, "broken", "VALUE = 3\n")          # fixed: the next load reads the file again
    assert load_config(locustfile).VALUE == 3
