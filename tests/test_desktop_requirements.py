# encoding:utf-8
"""The desktop backend installs from its own trimmed list, so a dependency added
to requirements.txt alone never reaches the packaged app: the feature behind it
quietly turns itself off there (2.3.1 shipped without dulwich, so version
history and sync could not be switched on)."""

import os
import re

_ROOT = os.path.join(os.path.dirname(__file__), "..")

# Left out of the desktop build on purpose.
_NOT_BUNDLED = {
    "lark-oapi",  # fetched on demand by channel/feishu/lark_install.py
}


def _names(path):
    names = set()
    with open(os.path.join(_ROOT, path), encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            name = re.split(r"[<>=!~;\[\s]", line, maxsplit=1)[0]
            names.add(name.lower().replace("_", "-"))
    return names


def test_every_runtime_dependency_reaches_the_desktop_build():
    missing = _names("requirements.txt") - _names("desktop/build/requirements-desktop.txt") - _NOT_BUNDLED
    assert not missing, f"add to desktop/build/requirements-desktop.txt: {sorted(missing)}"
