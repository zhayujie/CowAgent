"""Gemini and Claude paginate their model lists; discovery must ask for a full page."""

from unittest.mock import patch

import pytest

from channel.web.api.models import _discover_models


class _Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


@pytest.mark.parametrize(
    "provider_id, size_param, default_size, rows_key",
    [
        ("claudeAPI", "limit", 20, "data"),
        ("gemini", "pageSize", 50, "models"),
    ],
)
def test_discovery_is_not_cut_at_the_default_page_size(
    provider_id, size_param, default_size, rows_key
):
    names = [f"model-{i}" for i in range(60)]

    def fake_get(url, headers=None, params=None, timeout=None):
        size = int((params or {}).get(size_param, default_size))
        return _Response({rows_key: [{"id": name} for name in names[:size]]})

    with patch("channel.web.api.models.requests.get", side_effect=fake_get):
        models = _discover_models(provider_id, "key", "https://api.example.com/v1")

    assert [model["name"] for model in models] == names
