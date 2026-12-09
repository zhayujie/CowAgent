"""Credentials of the built-in ``iteracompute`` provider.

IteraCompute exposes an OpenAI-compatible multi-model gateway at
``https://api.iteracompute.com/v1``, reusing the standard ChatGPTBot /
OpenAICompatibleBot transport with isolated provider credentials.
"""

import os

from common import const
from config import conf


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def resolve_iteracompute_credentials():
    """Return ``(api_key, api_base)``: config first, then environment, then default base."""
    api_key = _text(conf().get("iteracompute_api_key")) or _text(os.environ.get("ITERACOMPUTE_API_KEY"))
    api_base = (
        _text(conf().get("iteracompute_api_base"))
        or _text(os.environ.get("ITERACOMPUTE_API_BASE"))
        or const.ITERACOMPUTE_API_BASE
    )
    return api_key, api_base.rstrip("/")
