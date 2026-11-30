"""
Dashboard tweak: under "Custom parameters", show only the fields the ticked user classes use, with the fields every
test uses (rata-token, run-by) on top.

Locust has no option for this, so a small script is added to the dashboard's start page (Locust's documented way to
extend the web UI: a listener on `events.init` that hooks into `environment.web_ui.app`; Locust's own files are not
changed). Each test lists the fields it reads in its config file, as field name prefixes, and its user class picks
that up:

    # tests/order-list/_config.py
    FORM_FIELDS = ["table-"]      # every table-* field
    # or single fields, in any spelling: "table-rows", "table_rows", "tableRows" (the name in the page's HTML)

    # tests/order-list/locustfile.py
    class OrderListUser(TableUser):
        form_fields = FORM_FIELDS

A field no class claims (rata-token, run-by) is always shown, first. The test's fields follow in the order of its
FORM_FIELDS: ["stl-case", "upload-proxy-endpoint", "upload-"] shows stl-case, then the proxy, then the other upload-*
fields (in Locust's order).

The script depends on how Locust's dashboard page is built (checked with Locust 2.47.0). If it can't find what it
expects, it changes nothing and every field shows, as without it. After a Locust upgrade, check the start form once.
Hidden fields are still sent with their values when you press Start; a class only reads its own fields, so that is
harmless.

Start also refuses a run unless exactly one user class is ticked (one test per run, so its results aren't mixed
with another test's). The form shows the reason, like Locust's own start errors (common/start_checks.py). Editing a
running test isn't checked.
"""

import json
import re

from flask import request
from locust import events

from common.start_checks import start_check

SCRIPT = r"""
<script>
(function () {
  // {"OrderListUser": ["table_"], ...} from the user classes' form_fields.
  var FIELDS = __FIELDS__;
  // Custom parameters no class claims (e.g. ["rata_token"]): always shown, first.
  var COMMON = __COMMON__;
  var toSnake = function (name) { return name.replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase(); };

  // Where a field goes among its class's fields: the first FORM_FIELDS entry it matches.
  function position(cls, field) {
    var list = FIELDS[cls] || [];
    for (var i = 0; i < list.length; i++) if (field.indexOf(list[i]) === 0) return i;
    return list.length;
  }

  function owners(field) {
    var result = [];
    Object.keys(FIELDS).forEach(function (cls) {
      if ((FIELDS[cls] || []).some(function (p) { return field.indexOf(p) === 0; })) result.push(cls);
    });
    return result;
  }

  // Ticked classes from the "User Classes" table: a row per class, checkbox in the first cell, name in the second.
  // null when the picker isn't on the page (e.g. "Edit running load test").
  function tickedClasses() {
    var found = false, ticked = [];
    document.querySelectorAll("tr").forEach(function (row) {
      var cells = row.querySelectorAll("td");
      if (cells.length < 2) return;
      var name = cells[1].textContent.trim();
      var box = cells[0].querySelector("input[type=checkbox]");
      if (!box || !Object.prototype.hasOwnProperty.call(FIELDS, name)) return;
      found = true;
      if (box.checked) ticked.push(name);
    });
    return found ? ticked : null;
  }

  function apply() {
    var ticked = tickedClasses();
    document.querySelectorAll("input[name], select[name]").forEach(function (input) {
      var field = toSnake(input.name);
      var mine = owners(field);
      var root = input.closest(".MuiFormControl-root");
      if (!root || root.parentElement === null) return;
      if (mine.length === 0) {
        // A common custom parameter goes first; any other input (Locust's own: users, host, ...) is left alone.
        if (COMMON.indexOf(field) !== -1) { root.style.order = "-1"; root.style.display = ""; }
        return;
      }
      var shownFor = (ticked || []).filter(function (cls) { return mine.indexOf(cls) !== -1; })[0] || mine[0];
      root.style.order = String(position(shownFor, field));
      // No picker, or nothing ticked yet: show everything, like without this script.
      var show = ticked === null || ticked.length === 0 ||
        mine.some(function (cls) { return ticked.indexOf(cls) !== -1; });
      root.style.display = show ? "" : "none";
    });
  }
  var pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    setTimeout(function () { pending = false; try { apply(); } catch (e) { /* leave the form as it is */ } }, 50);
  }
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true, attributes: true,
                                                           attributeFilter: ["checked", "class"] });
  document.addEventListener("click", schedule, true);
  document.addEventListener("change", schedule, true);
  schedule();
})();
</script>
"""


def _snake(entry):
    """A field name or prefix in any spelling (uploadWaitSeconds, upload-wait-seconds, upload_) as Python's name."""
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(entry)).replace("-", "_").lower()


def _form_fields(environment):
    classes = environment.available_user_classes or {c.__name__: c for c in environment.user_classes}
    return {name: [_snake(e) for e in (getattr(cls, "form_fields", []) or [])] for name, cls in classes.items()}


def _common_fields(environment, fields_by_class):
    """Custom parameters no class claims, e.g. rata_token: shown first, always."""
    from locust.argument_parser import ui_extra_args_dict

    prefixes = [p for ps in fields_by_class.values() for p in ps]
    try:
        names = ui_extra_args_dict().keys()
    except Exception:  # noqa: BLE001  (a parser problem must never break the dashboard)
        names = vars(environment.parsed_options).keys()
    return sorted(n for n in names if not any(n.startswith(p) for p in prefixes))


@start_check
def _one_class_per_run(start):
    if not start.picker_is_on:
        return None  # one locustfile loaded (run-local): there is nothing to pick
    ticked = start.ticked
    if len(ticked) == 1:
        return None
    found = f" (ticked: {', '.join(ticked)})" if ticked else ""
    return f"Tick exactly one user class: one test per run{found}."


@events.init.add_listener
def _add_script(environment, web_ui=None, **_kwargs):
    if web_ui is None:
        return  # headless run: no dashboard

    @web_ui.app.after_request
    def _inject(response):
        if request.endpoint != "locust.index" or response.mimetype != "text/html" or response.direct_passthrough:
            return response
        try:
            fields = _form_fields(environment)
            script = (SCRIPT.replace("__FIELDS__", json.dumps(fields))
                      .replace("__COMMON__", json.dumps(_common_fields(environment, fields))))
            page = response.get_data(as_text=True)
            if "</body>" in page:
                response.set_data(page.replace("</body>", script + "</body>", 1))
        except Exception:  # noqa: BLE001  (the dashboard must always load, with or without the tweak)
            pass
        return response
