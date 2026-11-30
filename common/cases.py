"""
Cases on the start form: a dropdown that fills in the start form for one of a test's cases (its README's table).

A test lists its cases in its _config.py and adds the dropdown there:

    # tests/stl-presign-upload/_config.py
    CASES = {
        "A normal": {"user_count": 3, "spawn_rate": 3, "upload-files-per-batch": 25, ..., "run_time": "15m"},
        ...
    }

    @events.init_command_line_parser.add_listener
    def _case_field(parser):
        add_case_field(parser, "stl-case", CASES, "STL upload, optional: ...")

    # its locustfile
    class StlPresignUploadUser(HttpUser):
        form_cases = ("stl-case", config.CASES)

Each case holds form field names (any spelling, as in FORM_FIELDS) and their values. Besides the test's custom
parameters it can hold Locust's own fields: user_count (Number of users), spawn_rate (Ramp up), run_time (Run
time) and profile (Profile), both under Advanced options. "{date}" in a value becomes today's date on the page
(2026-11-30), e.g. "profile": "stl-caseA-{date}". Host is never filled: it says where the test goes.

Choosing a case fills those fields on the page (a small script added to the dashboard, like common/dashboard.py).
"custom" (the default) fills nothing: you type the values yourself.

Start then checks that the form still holds the chosen case's values, and refuses with the field that differs
otherwise: a run named "B busy" is then really case B. Run time and Profile are not checked: a cap and a name,
not part of the case.
To run other values, choose "custom".
"""

import json
import re

from flask import request
from locust import events

from common.start_checks import start_check

CUSTOM = "custom"
NOT_CHECKED = {"run_time", "profile"}  # filled in, but a cap and a name rather than part of the case

SCRIPT = r"""
<script>
(function () {
  // {"stl_case": {"A normal": {"user_count": 3, "upload_files_per_batch": 25, ...}, ...}, ...}
  var CASES = __CASES__;
  var toCamel = function (name) { return name.replace(/_([a-z0-9])/g, function (m, c) { return c.toUpperCase(); }); };
  var last = {};
  function today() {
    var d = new Date(), two = function (n) { return (n < 10 ? "0" : "") + n; };
    return d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate());
  }

  function fill(name, value) {
    var input = document.querySelector('input[name="' + toCamel(name) + '"]');
    if (!input) return;
    var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(input, String(value).replace("{date}", today()));  // the way React notices a change
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function check() {
    Object.keys(CASES).forEach(function (field) {
      var select = document.querySelector('[name="' + toCamel(field) + '"]');
      if (!select) { delete last[field]; return; }  // not on the page (e.g. "Edit running load test")
      var chosen = select.value;
      if (last[field] === undefined) { last[field] = chosen; return; }  // the page just opened: fill nothing
      if (chosen === last[field]) return;
      last[field] = chosen;
      var values = CASES[field][chosen];
      if (!values) return;  // "custom"
      Object.keys(values).forEach(function (name) { fill(name, values[name]); });
    });
  }
  setInterval(function () { try { check(); } catch (e) { /* leave the form as it is */ } }, 300);
})();
</script>
"""


def _snake(name):
    """A field name in any spelling (uploadFileMb, upload-file-mb) as Python's name (upload_file_mb)."""
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name)).replace("-", "_").lower()


def add_case_field(parser, name, cases, help_text):
    """Add the dropdown `--<name>` with "custom" and the cases, to a test's init_command_line_parser listener."""
    parser.add_argument(f"--{name}", type=str, default=CUSTOM, choices=[CUSTOM, *cases], help=help_text)


def case_values(cases):
    """The cases with every field name in Python spelling: {case: {field: value}}."""
    return {case: {_snake(name): value for name, value in values.items()} for case, values in cases.items()}


def _cases_by_field(environment):
    """{case field (Python spelling): {case: {field: value}}} for every user class with form_cases."""
    classes = environment.available_user_classes or {c.__name__: c for c in environment.user_classes}
    found = {}
    for cls in classes.values():
        form_cases = getattr(cls, "form_cases", None)
        if form_cases:
            field, cases = form_cases
            found[_snake(field)] = case_values(cases)
    return found


def _same(expected, text):
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return float(text) == float(expected)
        except ValueError:
            return False
    return text == str(expected)


def difference(start, field, cases):
    """Why the form doesn't hold the chosen case's values, or None (also when "custom" or no case is chosen)."""
    chosen = start.text(field)
    if not chosen or chosen == CUSTOM or chosen not in cases:
        return None  # Locust itself refuses a value that isn't one of the choices
    labels = {"user_count": "Number of users", "spawn_rate": "Ramp up"}
    for name, expected in cases[chosen].items():
        if name in NOT_CHECKED:
            continue
        text = start.text(name)
        if not _same(expected, text):
            shown = labels.get(name, name.replace("_", "-"))
            return (f'{field.replace("_", "-")} is "{chosen}", but {shown} is {text or "empty"}: the case uses '
                    f'{expected}. Set it back, or choose "{CUSTOM}" to run other values.')
    return None


@start_check
def _case_values(start):
    for cls in start.user_classes:
        form_cases = getattr(cls, "form_cases", None)
        if form_cases:
            field, cases = form_cases
            reason = difference(start, _snake(field), case_values(cases))
            if reason:
                return reason
    return None


@events.init.add_listener
def _add_script(environment, web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    @web_ui.app.after_request
    def _inject(response):
        if request.endpoint != "locust.index" or response.mimetype != "text/html" or response.direct_passthrough:
            return response
        try:
            cases = _cases_by_field(environment)
            page = response.get_data(as_text=True)
            if cases and "</body>" in page:
                response.set_data(page.replace("</body>", SCRIPT.replace("__CASES__", json.dumps(cases)) + "</body>", 1))
        except Exception:  # noqa: BLE001  (the dashboard must always load, with or without the cases)
            pass
        return response
