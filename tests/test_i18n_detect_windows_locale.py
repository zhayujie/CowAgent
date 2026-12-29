# encoding:utf-8
"""Traditional Chinese systems get zh-Hant, also on Windows.

Windows sets no LANG, and Python's locale module reports its locales by name
("Chinese (Traditional)_Taiwan") rather than by a zh_TW style code.
"""

import locale

import pytest

from common import i18n


@pytest.mark.parametrize(
    "name, code_page, expected",
    [
        ("Chinese (Traditional)_Taiwan", "950", i18n.ZH_HANT),
        ("Chinese (Traditional)_Hong Kong SAR", "950", i18n.ZH_HANT),
        ("Chinese (Traditional)_Macao SAR", "950", i18n.ZH_HANT),
        ("Chinese (Simplified)_China", "936", i18n.ZH),
        ("Chinese (Simplified)_Singapore", "936", i18n.ZH),
        ("English_United States", "1252", i18n.EN),
    ],
)
def test_detects_windows_locale_names(monkeypatch, name, code_page, expected):
    for key in ("CLOUD_DEPLOYMENT_ID", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(i18n, "_detect_from_macos", lambda: None)
    monkeypatch.setattr(locale, "getlocale", lambda *args: (name, code_page))
    assert i18n.detect_language() == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("zh_MO.UTF-8", i18n.ZH_HANT),
        ("zh_TW.UTF-8", i18n.ZH_HANT),
        ("zh_CN.UTF-8", i18n.ZH),
        ("zh-Hans-HK", i18n.ZH),
    ],
)
def test_normalizes_regional_codes(value, expected):
    assert i18n._normalize(value) == expected
