"""common/cases.py: the case dropdown's field, and Start refusing a form that no longer holds the chosen case."""

import argparse
import json

import pytest

from common import cases
from common.cases import CUSTOM, add_case_field, case_values, difference
from helpers import load_file, pressed_start

CASES = {
    "A normal": {"user_count": 3, "spawn_rate": 3, "upload-files-per-batch": 25, "upload-file-mb": 15.0,
                 "run_time": "15m", "profile": "stl-caseA-{date}"},
    "B busy": {"user_count": 6, "spawn_rate": 6, "uploadFilesPerBatch": 60, "upload_file_mb": 15.0},
}
FORM_B = [("stl_case", "B busy"), ("user_count", "6"), ("spawn_rate", "6"), ("upload_files_per_batch", "60"),
          ("upload_file_mb", "15")]


def problem(fields):
    return difference(pressed_start(fields), "stl_case", case_values(CASES))


def test_field_names_in_any_spelling():
    assert case_values(CASES)["B busy"] == {"user_count": 6, "spawn_rate": 6, "upload_files_per_batch": 60,
                                            "upload_file_mb": 15.0}


def test_the_dropdown_has_custom_first_and_the_cases():
    parser = argparse.ArgumentParser()
    add_case_field(parser, "stl-case", CASES, "help")
    action = parser._option_string_actions["--stl-case"]
    assert (action.default, action.choices) == (CUSTOM, [CUSTOM, "A normal", "B busy"])


def test_the_case_values_are_accepted():
    assert problem(FORM_B) is None
    assert problem([("stl_case", "B busy"), ("user_count", "6.0"), ("spawn_rate", " 6 "),
                    ("upload_files_per_batch", "60"), ("upload_file_mb", "15.0")]) is None


def test_custom_or_no_case_is_not_checked():
    assert problem([("stl_case", CUSTOM), ("user_count", "99")]) is None
    assert problem([("user_count", "99")]) is None
    assert problem([("stl_case", "Z unknown"), ("user_count", "99")]) is None  # Locust refuses it itself


def test_a_changed_custom_parameter_is_refused_with_the_field():
    fields = dict(FORM_B, upload_files_per_batch="30")
    assert problem(list(fields.items())) == (
        'stl-case is "B busy", but upload-files-per-batch is 30: the case uses 60. Set it back, or choose "custom" '
        'to run other values.')


@pytest.mark.parametrize("name, label", [("user_count", "Number of users"), ("spawn_rate", "Ramp up")])
def test_a_changed_locust_field_is_named_as_on_the_form(name, label):
    fields = dict(FORM_B, **{name: "3"})
    assert f"but {label} is 3: the case uses 6" in problem(list(fields.items()))


def test_an_empty_or_text_value_is_refused():
    assert "upload-file-mb is empty" in problem(list(dict(FORM_B, upload_file_mb="").items()))
    assert "upload-file-mb is abc" in problem(list(dict(FORM_B, upload_file_mb="abc").items()))


def test_run_time_and_profile_are_filled_in_but_not_checked():
    fields = [("stl_case", "A normal"), ("user_count", "3"), ("spawn_rate", "3"), ("upload_files_per_batch", "25"),
              ("upload_file_mb", "15"), ("run_time", "1h"), ("profile", "my own name")]
    assert problem(fields) is None


class WithCases:
    form_cases = ("stl-case", CASES)


class WithoutCases:
    pass


def test_the_start_check_reads_the_ticked_class():
    available = {"WithCases": WithCases, "WithoutCases": WithoutCases}
    changed = [("user_classes", "WithCases"), *dict(FORM_B, user_count="1").items()]
    assert "Number of users is 1" in cases._case_values(pressed_start(changed, available=available))
    other = [("user_classes", "WithoutCases"), *dict(FORM_B, user_count="1").items()]
    assert cases._case_values(pressed_start(other, available=available)) is None


def test_the_stl_cases_match_the_readme():
    config = load_file("tests/stl-presign-upload/_config.py", "_stl_config_for_cases")
    values = case_values(config.CASES)
    assert {case: (v["user_count"], v["spawn_rate"], v["upload_files_per_batch"], v["upload_file_mb"])
            for case, v in values.items()} == {"A normal": (3, 3, 25, 15.0), "B busy": (6, 6, 60, 15.0),
                                                "C worst": (6, 6, 160, 15.0), "D 30 at once": (10, 10, 60, 15.0),
                                                "E 36 at once": (12, 12, 60, 15.0),
                                                "F 240 at once": (80, 80, 30, 15.0)}
    json.dumps(values)  # the page gets them as JSON


def test_the_stl_download_cases_match_the_readme():
    config = load_file("tests/stl-proxy-download/_config.py", "_stldl_config_for_cases")
    values = case_values(config.CASES)
    found = {case: (v["user_count"], v["spawn_rate"], v["download_files"], v["download_opens_per_user"],
                    v["upload_file_mb"]) for case, v in values.items()}
    assert found == {"A 6 at once": (6, 6, 6, 20, 15.0), "B 10 at once": (10, 10, 10, 20, 15.0),
                     "C 12 at once": (12, 12, 12, 20, 15.0), "D 80 at once": (80, 80, 80, 40, 15.0)}
    json.dumps(values)  # the page gets them as JSON
