"""Named IM conversations. The delivery address and the principal never change."""

import json
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from common import i18n
from config import get_appdata_dir

_COMMAND = re.compile(r"^/session(?:\s|$)", re.I)
_TOPIC = re.compile(r'(?:^|")im-topic-([0-9]{1,2})-[0-9a-f]{32}(?:$|"\]$)')
_LIMIT = 30
LABEL_WIDTH = len(f"[#{_LIMIT}] ")


def is_command(text):
    return bool(_COMMAND.match((text or "").strip()))


def number(session_id):
    match = _TOPIC.search(str(session_id or ""))
    return int(match[1]) if match else 1


def select(scope, command=""):
    """Resolve once, before downloads. A switch commits before its acknowledgement.

    Store only the directory and cursor. The existing transcript, queue and task
    stores continue to own their data. No row or migration is needed for #1.
    """
    key = json.dumps(scope, ensure_ascii=True)
    path = Path(get_appdata_dir()) / "im_sessions.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS topics (
            owner TEXT NOT NULL, n INTEGER NOT NULL, title TEXT NOT NULL,
            sid TEXT NOT NULL, selected INTEGER NOT NULL,
            PRIMARY KEY(owner, n), UNIQUE(owner, title))""")
        if command:
            db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT n,title,sid,selected FROM topics WHERE owner=? ORDER BY n",
                          (key,)).fetchall()
        active = next((n for n, _, _, selected in rows if selected), 1)
        topics = {1: (i18n.t("原会话", "Original"), "")}
        topics.update({n: (title, sid) for n, title, sid, _ in rows})
        sid = topics[active][1]
        if not command:
            return sid, None

        parts = command.strip().split(maxsplit=2)
        verb = parts[1].lower() if len(parts) > 1 else "list"
        arg = parts[2] if len(parts) > 2 else ""
        usage = "/session list · /session new <title> · /session use <number>"
        if verb == "list" and not arg:
            listing = [f"{'*' if n == active else ' '} #{n} {title}"
                       for n, (title, _) in topics.items()]
            return sid, "\n".join(listing + [usage])
        if verb == "new" and arg:
            if len(arg) > 40 or not arg.isprintable():
                return sid, i18n.t("标题限 40 个可见字符。", "Use up to 40 printable characters.")
            if len(topics) >= _LIMIT:
                return sid, i18n.t("会话数量已达上限。", "Session limit reached.")
            if any(arg.casefold() == title.casefold() for title, _ in topics.values()):
                return sid, i18n.t("标题重复。", "Title already in use.")
            target = max(topics) + 1
            topics[target] = (arg, f"im-topic-{target}-{uuid.uuid4().hex}")
            db.execute("INSERT INTO topics VALUES (?,?,?,?,0)", (key, target, *topics[target]))
        elif verb == "use" and re.fullmatch("[1-9][0-9]?", arg):
            target = int(arg)
            if target not in topics:
                return sid, i18n.t("会话不存在。", "Unknown session.")
        else:
            return sid, usage
        db.execute("UPDATE topics SET selected=(n=?) WHERE owner=?", (target, key))
        title, sid = topics[target]
        return sid, i18n.t(f"当前会话 #{target} {title}", f"Current session #{target} {title}")
