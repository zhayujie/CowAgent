"""Two ways to keep core memory over many days: CowAgent's nightly Deep Dream, or plain appending."""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

MODEL = "gpt-4.1-mini"
client = common.openai_client()

# Baseline without consolidation: the same model extracts each day's facts and they are appended.
APPEND_PROMPT = """Below are today's conversation notes. Extract the facts about the user worth
remembering long-term (preferences, decisions, personal facts, numbers), one bullet per line.
Output bullets only.

{daily}"""


class _Model:
    """The ``call(request)`` interface MemoryFlushManager uses, backed by MODEL."""

    error = None  # set while the last call has failed: MemoryFlushManager only logs it, and may call again

    def call(self, req):
        messages = ([{"role": "system", "content": req.system}] if getattr(req, "system", None) else [])
        messages += list(req.messages)
        for attempt in range(6):
            try:
                response = client.chat.completions.create(model=MODEL, messages=messages,
                                                          temperature=getattr(req, "temperature", 0.3))
                self.error = None
                return response
            except Exception as e:
                if attempt == 5:
                    self.error = e
                    raise
                time.sleep(2 ** attempt)


def dream_replay(days, on_day=None):
    """Run the real Deep Dream once per day over [(date, notes)]; returns the final MEMORY.md.

    Raises when the model cannot be reached, as append_replay does: the memory would miss that day.
    """
    common.use_cowagent()
    from common import i18n
    i18n.set_language("en")
    from agent.memory.summarizer import MemoryFlushManager

    model = _Model()
    fm = MemoryFlushManager(workspace_dir=Path(tempfile.mkdtemp(prefix="cow_dream_")), llm_model=model)
    path = fm.get_main_memory_file()
    for day, notes in days:
        # Feed the day's notes directly instead of reading daily files from disk.
        fm._read_recent_dailies = (lambda user_id=None, lookback_days=1, today=None, n=notes, d=day:
                                   (f"### {d}\n\n{n}", True))
        fm.deep_dream(lookback_days=1, force=True)
        if model.error:
            raise model.error
        if on_day:
            on_day(path.read_text(encoding="utf-8") if path.exists() else "")
    return path.read_text(encoding="utf-8") if path.exists() else ""


def append_replay(days, on_day=None):
    memory = []
    for day, notes in days:
        facts = common.chat(client, MODEL, APPEND_PROMPT.format(daily=notes), temperature=0.3).strip()
        memory.append(f"## {day}\n{facts}")
        if on_day:
            on_day("\n\n".join(memory))
    return "\n\n".join(memory)
