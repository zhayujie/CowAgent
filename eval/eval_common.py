"""Shared helpers for the evaluation scripts: paths, datasets, API settings, embedding cache."""
import hashlib
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
from array import array
from datetime import datetime
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
COWAGENT_DIR = Path(os.environ.get("COWAGENT_DIR", EVAL_DIR.parent)).resolve()
DATA_DIR = Path(os.environ.get("EVAL_DATA_DIR", EVAL_DIR / ".data"))
OUTPUT_DIR = Path(os.environ.get("EVAL_OUTPUT_DIR", EVAL_DIR / "output"))

API_KEY = os.environ.get("OPENAI_API_KEY", "")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
EMBEDDING_MODEL = os.environ.get("EVAL_EMBEDDING_MODEL", "text-embedding-3-small")

DATASETS = {
    "locomo10.json": "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json",
    "longmemeval_s_cleaned.json":
        "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json",
}


def dataset(name: str) -> Path:
    """Path to a public dataset file, downloaded on first use."""
    path = DATA_DIR / name
    if not path.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        print(f"downloading {name} ...", file=sys.stderr, flush=True)
        tmp = path.with_suffix(".part")
        urllib.request.urlretrieve(DATASETS[name], tmp)
        tmp.rename(path)
    return path


def output_dir(*parts: str) -> Path:
    path = OUTPUT_DIR.joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def use_cowagent():
    """Make the CowAgent checkout under test importable."""
    if str(COWAGENT_DIR) not in sys.path:
        sys.path.insert(0, str(COWAGENT_DIR))


def openai_client():
    from openai import OpenAI
    return OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=120, max_retries=2)


def chat(client, model: str, content: str, system: str = None, **kw) -> str:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
    for attempt in range(6):
        try:
            r = client.chat.completions.create(model=model, messages=messages, **kw)
            return r.choices[0].message.content or ""
        except Exception:
            if attempt == 5:
                raise
            time.sleep(2 ** attempt)


# ---------------------------------------------------------------------------
# Embeddings, cached by text hash so repeated runs and configurations share vectors
# ---------------------------------------------------------------------------

class CachedEmbedder:
    """Embedding provider with the interface MemoryManager expects, backed by a sqlite cache."""

    def __init__(self, model: str = EMBEDDING_MODEL, cache: Path = None):
        self.model = model
        self.client = openai_client()
        self.db = sqlite3.connect(cache or output_dir() / f"embeddings-{model}.sqlite",
                                  timeout=60, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS emb (h TEXT PRIMARY KEY, v BLOB)")
        self.lock = threading.Lock()

    @property
    def dimensions(self):
        return 1536

    @staticmethod
    def _key(text):
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _batches(items, max_input=8000, max_request=250_000, max_n=128):
        """The embeddings API caps one input at 8191 tokens and one request at 300k tokens."""
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        batch, total = [], 0
        for key, text in items:
            # One LongMemEval session quotes this special token literally; some endpoints reject it.
            text = text.replace("<|endoftext|>", "<|endoftext |>")
            ids = enc.encode(text, disallowed_special=())
            if len(ids) > max_input:
                ids = ids[:max_input]
                text = enc.decode(ids)
            if batch and (total + len(ids) > max_request or len(batch) >= max_n):
                yield batch
                batch, total = [], 0
            batch.append((key, text))
            total += len(ids)
        if batch:
            yield batch

    def embed_batch(self, texts):
        keys = [self._key(t) for t in texts]
        got = {}
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            q = "SELECT h, v FROM emb WHERE h IN (%s)" % ",".join("?" * len(part))
            for h, v in self.db.execute(q, part):
                vec = array("f")
                vec.frombytes(v)
                got[h] = vec.tolist()
        missing = [(k, t) for k, t in zip(keys, texts) if k not in got]
        for chunk in self._batches(missing):
            for attempt in range(6):
                try:
                    r = self.client.embeddings.create(model=self.model, input=[t for _, t in chunk])
                    break
                except Exception:
                    if attempt == 5:
                        raise
                    time.sleep(2 ** attempt)
            rows = [(k, array("f", d.embedding).tobytes()) for (k, _), d in zip(chunk, r.data)]
            with self.lock:
                self.db.executemany("INSERT OR REPLACE INTO emb VALUES (?, ?)", rows)
                self.db.commit()
            got.update({k: d.embedding for (k, _), d in zip(chunk, r.data)})
        return [got[k] for k in keys]

    def embed_query(self, text):
        return self.embed_batch([text])[0]

    embed = embed_query


# ---------------------------------------------------------------------------
# LoCoMo
# ---------------------------------------------------------------------------

# Categories 1-4 (1540 questions); category 5 (adversarial) is excluded, as in Mem0's protocol.
LOCOMO_CATEGORIES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop"}


def parse_locomo_time(text: str):
    for fmt in ("%I:%M %p on %d %B, %Y", "%I:%M %p on %d %b, %Y"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            pass
    return None


def locomo_line(m: dict) -> str:
    line = f"{m.get('speaker', 'unknown')}: {m.get('text', '')}"
    urls = m.get("img_url") or []
    urls = [urls] if isinstance(urls, str) else urls
    caption = m.get("blip_caption", "")
    if urls:
        for u in urls:
            line += f"\n{u}" + (f": {caption}" if caption else "")
    elif caption:
        line += f"\n({caption})"
    return line


def locomo_sessions(conv: dict):
    """[(session_key, date_time_text, ingest_message)] in order.

    The message format follows OpenViking's open-source OpenClaw LoCoMo harness.
    """
    keys = sorted((k for k in conv if re.fullmatch(r"session_\d+", k)), key=lambda k: int(k.split("_")[1]))
    out = []
    for k in keys:
        when = conv.get(f"{k}_date_time", "")
        parts = [f"Remember to your memory, [group chat conversation: {when}]"] + [locomo_line(m) for m in conv[k]]
        out.append((k, when, "\n\n".join(parts)))
    return out


def locomo_questions(item: dict):
    """[(index, qa)] for categories 1-4."""
    return [(j, q) for j, q in enumerate(item["qa"]) if int(q.get("category", 0)) in LOCOMO_CATEGORIES]


def locomo_question_date(conv: dict) -> datetime:
    """Questions are asked as of the last session's date."""
    return max(d for d in (parse_locomo_time(w) for _, w, _ in locomo_sessions(conv)) if d)
