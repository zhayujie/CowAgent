"""CowAgent CLI - Manage your CowAgent from the command line."""

import os as _os
import sys as _sys


def _configure_console() -> None:
    """Keep console output from failing on encodings that lack the status glyphs."""
    for stream in (_sys.stdout, _sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):
            pass


def _read_version():
    version_file = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "VERSION")
    try:
        with open(version_file, "r") as f:
            return f.read().strip()
    except FileNotFoundError:
        return "0.0.0"

_configure_console()
__version__ = _read_version()
