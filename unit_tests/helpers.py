"""Small helpers shared by the unit tests."""

import base64
import importlib.util
import json
import os
import types

from werkzeug.datastructures import MultiDict

from common.start_checks import Start

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_file(relative_path, name):
    """Import a file of this repo that isn't part of a package (a locustfile, vm/supervisor.py)."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, relative_path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_token(claims):
    """A token shaped like Stackboard's (a JWT) with these claims. Made up: it signs nothing."""
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part(claims)}.signature"


def pressed_start(fields=(), picker=True, loaded=None, available=None, options=None):
    """The Start that was pressed (common.start_checks.Start), with these form fields.

    fields     [(name, text), ...] as the dashboard sends them; a name may repeat (user_classes)
    picker     whether the class picker is on (the VM) or one locustfile is loaded (run-local)
    available  {class name: class} to pick from; loaded: the classes when there is no picker
    options    the custom parameters' current values, {name: value}
    """
    environment = types.SimpleNamespace(available_user_classes=available, user_classes=loaded or [],
                                        parsed_options=types.SimpleNamespace(**(options or {})))
    web_ui = types.SimpleNamespace(userclass_picker_is_active=picker)
    return Start(environment, web_ui, MultiDict(list(fields)))


class Answer:
    """What gql_post needs from a Locust response, and what it did with it (.failed: the reason, or False)."""

    def __init__(self, status=200, body=None, text="", is_json=True):
        self.status_code, self.body, self.text, self.is_json = status, body, text, is_json
        self.failed, self.error = None, None

    def json(self):
        if not self.is_json:
            raise ValueError("not JSON")
        return self.body

    def failure(self, reason):
        self.failed = reason

    def success(self):
        self.failed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False
