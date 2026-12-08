"""Regression tests for timezone-aware daily memory dates (#4291 / #3145).

Verifies that daily memory file naming, summary section timestamps, Deep Dream
lookback/dedup/diary dates, prompt builder memory/runtime date alignment, and
the current_time helper all respect an explicit or configured IANA timezone
while preserving server-local fallback when no timezone is configured.
"""

import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.summarizer import MemoryFlushManager, ensure_daily_memory_file
from agent.prompt.builder import (
    PromptBuilder,
    _build_memory_section,
    _build_runtime_section,
    build_agent_system_prompt,
)
from agent.tools.current_time.current_time import current_time_info
from common import timezone as tz_utils
from config import conf


UTC = timezone.utc


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=UTC)


def _freeze_utc(monkeypatch, instant: datetime):
    """Pin common.timezone.datetime.now() to a fixed UTC instant.

    Avoids depending on the test host's OS timezone so every test gives the
    same result on UTC CI runners and non-UTC developer workstations.
    """
    assert instant.tzinfo is not None

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return instant.astimezone().replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr(tz_utils, "datetime", _FrozenDateTime)


@pytest.fixture(autouse=True)
def _clean_configured_timezone(monkeypatch):
    """Ensure tests start with no ambient configured timezone."""
    monkeypatch.delitem(conf(), "timezone", raising=False)


# ---------------------------------------------------------------------------
# common.timezone helpers
# ---------------------------------------------------------------------------


def test_resolve_timezone_accepts_iana_and_rejects_invalid():
    assert tz_utils.resolve_timezone("Asia/Shanghai") == ZoneInfo("Asia/Shanghai")
    assert tz_utils.resolve_timezone("  Australia/Melbourne  ") == ZoneInfo("Australia/Melbourne")
    assert tz_utils.resolve_timezone(None) is not None

    with pytest.raises(ValueError):
        tz_utils.resolve_timezone("")
    with pytest.raises(ValueError):
        tz_utils.resolve_timezone("   ")
    with pytest.raises(ValueError):
        tz_utils.resolve_timezone(123)
    with pytest.raises(ZoneInfoNotFoundError):
        tz_utils.resolve_timezone("Not/A_Zone")


def test_now_in_timezone_cross_midnight_and_half_hour_offset():
    # 2026-12-07 20:00:00Z is already Dec 8 in east-of-UTC zones, still Dec 7 in UTC / US.
    instant = _utc("2026-12-07T20:00:00")

    shanghai = tz_utils.now_in_timezone("Asia/Shanghai", now=instant)
    melbourne = tz_utils.now_in_timezone("Australia/Melbourne", now=instant)
    chatham = tz_utils.now_in_timezone("Pacific/Chatham", now=instant)
    new_york = tz_utils.now_in_timezone("America/New_York", now=instant)

    assert shanghai.strftime("%Y-%m-%d %H:%M") == "2026-12-08 04:00"
    assert melbourne.strftime("%Y-%m-%d %H:%M") == "2026-12-08 07:00"  # AEDT (+11)
    assert chatham.strftime("%Y-%m-%d %H:%M") == "2026-12-08 09:45"    # +13:45
    assert new_york.strftime("%Y-%m-%d %H:%M") == "2026-12-07 15:00"   # EST (-05)


def test_now_in_timezone_respects_dst_transitions():
    # Spring-forward: Australia/Melbourne +10 before Oct 4 2026 DST start, +11 after.
    before_dst = tz_utils.now_in_timezone("Australia/Melbourne", now=_utc("2026-10-02T13:30:00"))
    after_dst = tz_utils.now_in_timezone("Australia/Melbourne", now=_utc("2026-10-05T13:30:00"))
    assert before_dst.strftime("%Y-%m-%d %H:%M") == "2026-10-02 23:30"
    assert after_dst.strftime("%Y-%m-%d %H:%M") == "2026-10-06 00:30"

    # Fall-back: America/New_York EDT (-04) -> EST (-05) on Nov 1 2026.
    before_fallback = tz_utils.now_in_timezone("America/New_York", now=_utc("2026-10-31T04:30:00"))
    after_fallback = tz_utils.now_in_timezone("America/New_York", now=_utc("2026-11-02T04:30:00"))
    assert before_fallback.strftime("%Y-%m-%d %H:%M") == "2026-10-31 00:30"
    assert after_fallback.strftime("%Y-%m-%d %H:%M") == "2026-11-01 23:30"

    # Fall-back: Australia/Melbourne AEDT (+11) -> AEST (+10) on Apr 4 2027.
    mel_before_fb = tz_utils.now_in_timezone("Australia/Melbourne", now=_utc("2027-04-03T13:30:00"))
    mel_after_fb = tz_utils.now_in_timezone("Australia/Melbourne", now=_utc("2027-04-05T13:30:00"))
    assert mel_before_fb.strftime("%Y-%m-%d %H:%M") == "2027-04-04 00:30"
    assert mel_after_fb.strftime("%Y-%m-%d %H:%M") == "2027-04-05 23:30"


def test_now_in_timezone_converts_naive_reference_datetime():
    naive_local = datetime(2026, 12, 7, 12, 0, 0)
    expected = naive_local.astimezone().astimezone(ZoneInfo("Asia/Shanghai"))
    converted = tz_utils.now_in_timezone("Asia/Shanghai", now=naive_local)
    assert converted == expected
    assert converted.tzinfo == ZoneInfo("Asia/Shanghai")


def test_now_in_timezone_uses_config_and_falls_back_on_invalid_config(monkeypatch):
    instant = _utc("2026-12-07T20:00:00")
    _freeze_utc(monkeypatch, instant)

    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    assert tz_utils.now_in_timezone().strftime("%Y-%m-%d") == "2026-12-08"

    # Explicit timezone overrides configured timezone.
    assert tz_utils.now_in_timezone("America/New_York").strftime("%Y-%m-%d") == "2026-12-07"

    # An invalid config value warns and falls back to server-local aware time instead of crashing.
    monkeypatch.setitem(conf(), "timezone", "Invalid/Zone")
    fallback = tz_utils.now_in_timezone()
    assert fallback.tzinfo is not None
    assert fallback.astimezone(UTC) == instant


def test_now_in_timezone_legacy_fallback_without_config(monkeypatch):
    instant = _utc("2026-12-07T20:00:00")
    _freeze_utc(monkeypatch, instant)

    local_now = tz_utils.now_in_timezone()
    assert local_now.tzinfo is not None
    assert local_now == instant.astimezone()


# ---------------------------------------------------------------------------
# agent.memory.summarizer
# ---------------------------------------------------------------------------


def test_summarizer_timezone_constructor_validation_and_shapes(tmp_path, monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:30:00"))
    with pytest.raises(ZoneInfoNotFoundError):
        MemoryFlushManager(tmp_path, timezone="Not/A_Zone")
    with pytest.raises(ValueError):
        MemoryFlushManager(tmp_path, timezone=123)

    # Blank strings behave like None (dynamic config fallback), while ZoneInfo is pinned.
    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    assert MemoryFlushManager(tmp_path / "empty", timezone="").get_today_memory_file().name == "2026-12-08.md"
    assert MemoryFlushManager(tmp_path / "blank", timezone="   ").get_today_memory_file().name == "2026-12-08.md"
    assert (
        MemoryFlushManager(tmp_path / "zi", timezone=ZoneInfo("America/New_York"))
        .get_today_memory_file()
        .name
        == "2026-12-07.md"
    )


def test_daily_memory_filenames_follow_user_timezone_across_utc_midnight(tmp_path, monkeypatch):
    # 2026-12-07 20:30 UTC -> 2026-12-08 04:30 in Asia/Shanghai, 2026-12-07 15:30 in America/New_York
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:30:00"))

    sh_mgr = MemoryFlushManager(tmp_path / "sh", timezone="Asia/Shanghai")
    ny_mgr = MemoryFlushManager(tmp_path / "ny", timezone="America/New_York")

    assert sh_mgr.get_today_memory_file().name == "2026-12-08.md"
    assert ny_mgr.get_today_memory_file().name == "2026-12-07.md"
    assert sh_mgr.get_today_memory_file(user_id="u1").as_posix().endswith("memory/users/u1/2026-12-08.md")

    ensured_sh = ensure_daily_memory_file(tmp_path / "sh", timezone="Asia/Shanghai")
    ensured_ny = ensure_daily_memory_file(tmp_path / "ny", timezone="America/New_York")
    assert ensured_sh.name == "2026-12-08.md"
    assert ensured_ny.name == "2026-12-07.md"
    assert "# Daily Memory: 2026-12-08" in ensured_sh.read_text(encoding="utf-8")
    assert "# Daily Memory: 2026-12-07" in ensured_ny.read_text(encoding="utf-8")


def test_write_daily_summary_uses_user_timezone_for_file_header_and_timestamp(tmp_path, monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:35:00"))

    mgr = MemoryFlushManager(tmp_path, timezone="Asia/Shanghai")
    assert mgr.write_daily_summary("- decided on rollout plan", reason="trim") is True
    assert mgr.write_daily_summary("- recovered context", reason="overflow") is True
    assert mgr.write_daily_summary("- end of day note", reason="daily_summary") is True
    assert mgr.write_daily_summary("- misc note", reason="other") is True

    daily_file = tmp_path / "memory" / "2026-12-08.md"
    assert daily_file.exists()
    content = daily_file.read_text(encoding="utf-8")
    assert "## Trimmed Context (04:35)" in content
    assert "## Context Overflow Recovery (04:35)" in content
    assert "## Daily Summary (04:35)" in content
    assert "## Session Notes (04:35)" in content
    assert mgr.last_flush_timestamp is not None
    assert mgr.last_flush_timestamp.tzinfo is not None
    assert mgr.last_flush_timestamp.strftime("%Y-%m-%d %H:%M") == "2026-12-08 04:35"


def test_summarizer_follows_configured_timezone_dynamically(tmp_path, monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:30:00"))
    mgr = MemoryFlushManager(tmp_path)

    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    assert mgr.get_today_memory_file().name == "2026-12-08.md"
    assert ensure_daily_memory_file(tmp_path).name == "2026-12-08.md"

    monkeypatch.setitem(conf(), "timezone", "America/New_York")
    assert mgr.get_today_memory_file().name == "2026-12-07.md"


def test_deep_dream_reads_dedups_and_writes_diary_in_user_timezone(tmp_path, monkeypatch):
    # 2026-12-07 20:00 UTC -> 2026-12-08 04:00 in Asia/Shanghai
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-12-08.md").write_text("- shanghai morning event\n", encoding="utf-8")
    (tmp_path / "memory" / "2026-12-07.md").write_text("- previous day event\n", encoding="utf-8")

    class _StubModel:
        def __init__(self):
            self.calls = 0

        def call(self, request):
            self.calls += 1
            return {
                "choices": [
                    {
                        "message": {
                            "content": "[MEMORY]\n- refined fact\n\n[DREAM]\nQuiet night.\n"
                        }
                    }
                ]
            }

    model = _StubModel()
    mgr = MemoryFlushManager(tmp_path, llm_model=model, timezone="Asia/Shanghai")

    # lookback_days=1 must read 2026-12-08.md (user's today), not 2026-12-07.md.
    combined, has_content = mgr._read_recent_dailies(lookback_days=1)
    assert has_content is True
    assert "### 2026-12-08" in combined
    assert "shanghai morning event" in combined
    assert "### 2026-12-07" not in combined

    assert mgr.deep_dream(lookback_days=1) is True
    assert mgr._last_dream_input_hash.startswith("2026-12-08:")
    diary = tmp_path / "memory" / "dreams" / "2026-12-08.md"
    assert diary.exists()
    assert "# Dream Diary: 2026-12-08" in diary.read_text(encoding="utf-8")

    # Second run on the same user day with unchanged content is deduplicated.
    assert mgr.deep_dream(lookback_days=1) is False
    assert model.calls == 1


def test_deep_dream_keeps_single_date_when_llm_crosses_local_midnight(tmp_path, monkeypatch):
    # Starts at 2026-12-07 23:59:50 Asia/Shanghai (15:59:50Z), finishes at 00:00:10 next day.
    _freeze_utc(monkeypatch, _utc("2026-12-07T15:59:50"))
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-12-07.md").write_text("- late night thought\n", encoding="utf-8")

    class _CrossingMidnightModel:
        def call(self, request):
            _freeze_utc(monkeypatch, _utc("2026-12-07T16:00:10"))
            return {
                "choices": [
                    {
                        "message": {
                            "content": "[MEMORY]\n- kept fact\n\n[DREAM]\nCrossed midnight.\n"
                        }
                    }
                ]
            }

    mgr = MemoryFlushManager(tmp_path, llm_model=_CrossingMidnightModel(), timezone="Asia/Shanghai")
    assert mgr.deep_dream(lookback_days=1) is True

    # Diary and dedup key stay anchored to 2026-12-07 (the day that was distilled).
    assert (tmp_path / "memory" / "dreams" / "2026-12-07.md").exists()
    assert not (tmp_path / "memory" / "dreams" / "2026-12-08.md").exists()
    assert mgr._last_dream_input_hash.startswith("2026-12-07:")


def test_deep_dream_stays_anchored_when_config_timezone_changes_mid_run(tmp_path, monkeypatch):
    # Starts on 2026-12-08 in Asia/Shanghai (2026-12-07T20:00:00Z); config flips
    # to America/New_York (where that same instant is 2026-12-07) during the LLM call.
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-12-08.md").write_text("- shanghai note\n", encoding="utf-8")

    class _FlippingConfigModel:
        def call(self, request):
            monkeypatch.setitem(conf(), "timezone", "America/New_York")
            return {
                "choices": [
                    {
                        "message": {
                            "content": "[MEMORY]\n- anchored fact\n\n[DREAM]\nStable date.\n"
                        }
                    }
                ]
            }

    mgr = MemoryFlushManager(tmp_path, llm_model=_FlippingConfigModel())
    assert mgr.deep_dream(lookback_days=1) is True
    assert (tmp_path / "memory" / "dreams" / "2026-12-08.md").exists()
    assert not (tmp_path / "memory" / "dreams" / "2026-12-07.md").exists()
    assert mgr._last_dream_input_hash.startswith("2026-12-08:")


# ---------------------------------------------------------------------------
# agent.prompt.builder
# ---------------------------------------------------------------------------


def _memory_tools():
    return [SimpleNamespace(name="memory_search"), SimpleNamespace(name="memory_get")]


@pytest.mark.parametrize("language", ["en", "zh"])
def test_prompt_memory_and_runtime_sections_always_agree_on_today(tmp_path, monkeypatch, language):
    # Pin ambient config to America/New_York (Dec 7 at 20:00Z) so this test
    # proves _get_current_time's Dec 8 wins even on UTC+8 developer hosts.
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    monkeypatch.setitem(conf(), "timezone", "America/New_York")
    calls = []

    def fake_current_time():
        calls.append(1)
        return {
            "date": "2026-12-08",
            "time": "04:00:00",
            "weekday": "Tuesday" if language == "en" else "星期二",
            "timezone": "UTC+08",
        }

    prompt = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language=language,
        tools=_memory_tools(),
        memory_manager=object(),
        runtime_info={"_get_current_time": fake_current_time, "model": "test-model"},
    )

    assert len(calls) == 1, "_get_current_time must be called once per prompt build"
    assert "2026-12-08" in prompt
    assert "memory/2026-12-08.md" in prompt
    assert "memory/2026-12-07.md" not in prompt


def test_prompt_builder_explicit_timezone_overrides_runtime_info(tmp_path, monkeypatch):
    # Ambient config is America/New_York (Dec 7), explicit timezone is Asia/Shanghai (Dec 8).
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    monkeypatch.setitem(conf(), "timezone", "America/New_York")

    # With standard current_time_info (accepts timezone kwarg)
    prompt_std = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        tools=_memory_tools(),
        memory_manager=object(),
        runtime_info={"_get_current_time": current_time_info, "model": "test-model"},
        timezone="Asia/Shanghai",
    )
    assert re.search(r"Current date: 2026-12-08 \S+ \(UTC\+08\)", prompt_std)
    assert "memory/2026-12-08.md" in prompt_std
    assert "2026-12-07" not in prompt_std

    # With a 0-arg custom _get_current_time stub
    prompt_stub = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        tools=_memory_tools(),
        memory_manager=object(),
        runtime_info={
            "_get_current_time": lambda: {
                "date": "2026-12-07",
                "time": "15:00:00",
                "weekday": "Monday",
                "timezone": "UTC-05",
            },
            "model": "test-model",
        },
        timezone="Asia/Shanghai",
    )
    assert "Current date: 2026-12-08 Tuesday (UTC+08)" in prompt_stub
    assert "memory/2026-12-08.md" in prompt_stub
    assert "2026-12-07" not in prompt_stub

    # Invalid explicit timezone fails fast even when runtime_info is present.
    with pytest.raises(ZoneInfoNotFoundError):
        build_agent_system_prompt(
            workspace_dir=str(tmp_path),
            language="en",
            tools=_memory_tools(),
            memory_manager=object(),
            runtime_info={"_get_current_time": current_time_info},
            timezone="Not/A_Zone",
        )


def test_prompt_builder_blank_timezone_falls_back_to_user_identity(tmp_path, monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    monkeypatch.setitem(conf(), "timezone", "America/New_York")

    for blank in ("", "   "):
        prompt = build_agent_system_prompt(
            workspace_dir=str(tmp_path),
            language="en",
            user_identity={"timezone": "Asia/Shanghai"},
            tools=_memory_tools(),
            memory_manager=object(),
            timezone=blank,
        )
        assert "memory/2026-12-08.md" in prompt


@pytest.mark.parametrize(
    "bad_payload",
    [
        None,
        "2026-12-08",
        {},
        {"date": "not-a-date", "weekday": "Tuesday", "timezone": "UTC+08"},
    ],
)
def test_prompt_builder_tolerates_malformed_runtime_time_payload(tmp_path, monkeypatch, bad_payload):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))
    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")

    prompt = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        tools=_memory_tools(),
        memory_manager=object(),
        runtime_info={"_get_current_time": lambda: bad_payload, "model": "test-model"},
    )
    assert "memory/2026-12-08.md" in prompt


def test_prompt_builder_fallback_when_runtime_time_missing_or_failing(tmp_path, monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))

    # 1. Explicit timezone passed to PromptBuilder.build()
    builder = PromptBuilder(workspace_dir=str(tmp_path), language="en")
    prompt_explicit = builder.build(
        tools=_memory_tools(),
        memory_manager=object(),
        timezone="Asia/Shanghai",
    )
    assert "memory/2026-12-08.md" in prompt_explicit

    # 2. Valid IANA timezone in user_identity when runtime_info is omitted
    prompt_identity = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        user_identity={"timezone": "Asia/Shanghai"},
        tools=_memory_tools(),
        memory_manager=object(),
    )
    assert "memory/2026-12-08.md" in prompt_identity

    # 3. Free-form non-IANA label in user_identity does not crash; falls back to config
    monkeypatch.setitem(conf(), "timezone", "America/New_York")
    prompt_freeform = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        user_identity={"timezone": "Beijing local time"},
        tools=_memory_tools(),
        memory_manager=object(),
    )
    assert "memory/2026-12-07.md" in prompt_freeform

    # 4. Failing _get_current_time is only invoked once and falls back cleanly
    fail_calls = []

    def broken_time():
        fail_calls.append(1)
        raise RuntimeError("clock unavailable")

    monkeypatch.setitem(conf(), "timezone", "Asia/Shanghai")
    prompt_fail = build_agent_system_prompt(
        workspace_dir=str(tmp_path),
        language="en",
        tools=_memory_tools(),
        memory_manager=object(),
        runtime_info={"_get_current_time": broken_time, "model": "test-model"},
    )
    assert len(fail_calls) == 1
    assert "memory/2026-12-08.md" in prompt_fail


def test_direct_memory_and_runtime_section_helpers_stay_compatible(monkeypatch):
    _freeze_utc(monkeypatch, _utc("2026-12-07T20:00:00"))

    mem_lines = _build_memory_section(
        object(), _memory_tools(), "en", timezone="Asia/Shanghai"
    )
    assert "memory/2026-12-08.md" in "\n".join(mem_lines)

    rt_lines = _build_runtime_section(
        {
            "_get_current_time": lambda: {
                "date": "2026-12-08",
                "time": "04:00:00",
                "weekday": "Tuesday",
                "timezone": "UTC+08",
            }
        },
        "en",
    )
    assert "Current date: 2026-12-08 Tuesday (UTC+08)" in "\n".join(rt_lines)


# ---------------------------------------------------------------------------
# agent.tools.current_time
# ---------------------------------------------------------------------------


def test_current_time_info_respects_configured_timezone_and_dst(monkeypatch):
    # 2026-10-05 13:30 UTC -> 2026-10-06 00:30 AEDT (UTC+11) in Australia/Melbourne
    _freeze_utc(monkeypatch, _utc("2026-10-05T13:30:00"))
    monkeypatch.setitem(conf(), "timezone", "Australia/Melbourne")

    info = current_time_info()
    assert info["date"] == "2026-10-06"
    assert info["time"] == "00:30:00"
    assert info["timezone"] == "UTC+11"
    assert re.fullmatch(r"UTC[+-]\d{2}(:\d{2})?", info["timezone"])

    # Half-hour / 45-minute offset keeps UTC+HH:MM shape
    chatham_info = current_time_info(timezone="Pacific/Chatham")
    assert chatham_info["timezone"] == "UTC+13:45"
    assert re.fullmatch(r"UTC[+-]\d{2}(:\d{2})?", chatham_info["timezone"])


def test_timezone_key_registered_in_config_available_setting():
    from config import available_setting

    assert "timezone" in available_setting
    assert available_setting["timezone"] == ""
