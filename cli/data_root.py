"""Where an install keeps config.json, its logs and other writable data.

Imports nothing from the project: the logger, the config loader and the CLI
all need the answer before anything else is loaded.
"""

import os


def data_root(project_root: str) -> str:
    """The data directory of the install whose code is at ``project_root``.

    1. ``COW_DATA_DIR`` when set (desktop, mobile, docker compose, or a second
       instance started by hand).
    2. ``project_root`` when it holds a config.json: installs made before the
       data moved out of the project directory stay where they are.
    3. ``~/.cow``. A home that cannot be written to (some system services have
       none) falls back to ``project_root``.
    """
    configured = os.environ.get("COW_DATA_DIR")
    if configured:
        return os.path.expanduser(configured)
    if os.path.lexists(os.path.join(project_root, "config.json")):
        return project_root
    home = os.path.join(os.path.expanduser("~"), ".cow")
    if os.path.isfile(os.path.join(home, "config.json")):
        return home
    try:
        os.makedirs(home, exist_ok=True)
        if os.access(home, os.W_OK | os.X_OK):
            return home
    except OSError:
        pass
    return project_root
