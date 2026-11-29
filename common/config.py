"""
Loads a test's own `_config.py` (the file next to its locustfile).

Every test folder has a file with the same name, `_config.py`, and Locust loads all tests into one Python process.
A plain `import _config` would load only the first one and give it to every test (Python imports a module name
once). This loads each folder's file under its own name instead:

    from common.config import load_config
    config = load_config(__file__)      # tests/<test>/_config.py
    ...
    query = config.FILTERED_ORDERS_QUERY
"""

import importlib.util
import os
import re
import sys


def load_config(locustfile):
    """The `_config.py` module in the same folder as `locustfile` (pass `__file__`). Loaded once per folder."""
    folder = os.path.dirname(os.path.abspath(locustfile))
    name = "_config_" + re.sub(r"\W", "_", os.path.basename(folder))  # e.g. _config_order_list
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(folder, "_config.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module
