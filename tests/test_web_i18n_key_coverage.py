# encoding:utf-8
"""Every translation key the console asks for must exist in every locale.

`t()` falls back to the key itself, so a missing entry is not an error — the
view just renders `delete` (or `artifacts_title`) instead of the label. That is
invisible in one language and wrong in the other two, which is why it survives
review. `models.js` asked for `t('delete')` as a button tooltip and no locale
defined it.

Keys built by concatenation (`t('board_lane_empty_' + lane)`) end with `_` and
are checked no further here: their composed names are enumerated in the view
and asserted below for the two families that use them.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..", "channel", "web")
I18N = os.path.join(ROOT, "static", "js", "core", "i18n.js")

# `t('key')` / `t("key")` and the data-i18n attributes the templates use.
_USED_RE = re.compile(r"""\bt\(\s*['"]([A-Za-z_]\w*)['"]""")
_ATTR_RE = re.compile(r'data-i18n(?:-\w+)?="([A-Za-z_]\w*)"')


def _locale_blocks():
    src = open(I18N, encoding="utf-8").read()
    starts = [(m.start(), m.group(1)) for m in
              re.finditer(r"^\s{4}'?([\w-]+)'?:\s*\{\s*$", src, re.M)]
    starts.append((len(src), None))
    blocks = {}
    for i, (pos, name) in enumerate(starts[:-1]):
        body = src[pos:starts[i + 1][0]]
        # Several keys share a line in this file, so match every `key: '...'`.
        blocks[name] = set(re.findall(r"([A-Za-z_]\w*)\s*:\s*['\"]", body))
    return blocks


def _used_keys():
    used = {}
    for dirpath, _dirs, files in os.walk(ROOT):
        if os.sep + "vendor" + os.sep in dirpath + os.sep:
            continue
        for fn in files:
            if fn == "i18n.js" or not fn.endswith((".js", ".html")):
                continue
            path = os.path.join(dirpath, fn)
            src = open(path, encoding="utf-8", errors="replace").read()
            for key in _USED_RE.findall(src) + _ATTR_RE.findall(src):
                # A key assembled at runtime ends with the prefix separator.
                if key.endswith("_"):
                    continue
                used.setdefault(key, set()).add(os.path.relpath(path, ROOT))
    return used


def test_every_used_key_exists_in_every_locale():
    blocks = _locale_blocks()
    assert {"zh", "zh-Hant", "en"} <= set(blocks), f"locales found: {sorted(blocks)}"
    used = _used_keys()
    assert len(used) > 500, "the scanner probably broke: too few keys found"

    missing = {}
    for locale, defined in blocks.items():
        gap = sorted(key for key in used if key not in defined)
        if gap:
            missing[locale] = {key: sorted(used[key])[:2] for key in gap}

    assert not missing, "keys used by the console but not defined:\n" + "\n".join(
        f"  {locale}: " + ", ".join(f"{k} ({v[0] if v else '?'})" for k, v in gap.items())
        for locale, gap in missing.items()
    )


@pytest.mark.parametrize("prefix,suffixes", [
    ("board_lane_empty_", ["queued", "running", "waiting", "done", "failed"]),
    ("cal_status_", ["scheduled", "waiting", "running", "done", "failed", "skipped", "missed", "cancelled"]),
])
def test_the_composed_keys_the_views_build_also_exist(prefix, suffixes):
    blocks = _locale_blocks()
    for locale, defined in blocks.items():
        gap = [s for s in suffixes if prefix + s not in defined]
        assert not gap, f"{locale} is missing {[prefix + g for g in gap]}"
