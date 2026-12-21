"""Ephemeral progress for foreground Weixin runs. Never retain tool payloads."""

from threading import Lock, Timer
from time import monotonic

from common.i18n import t
from common.log import logger

MAX_REMINDERS = 3


def _scope(context):
    sender = getattr(context.get("msg"), "from_user_id", None)
    if not sender or sender != context.get("receiver") or context.get("isgroup"):
        return None
    if not context.get("session_id") or not context.get("agent_id"):
        return None
    return (context.get("instance_id"), context["agent_id"], context["session_id"], sender)


class Progress:
    """One registry per channel instance. Never hold its lock during delivery."""

    def __init__(self):
        self._lock = Lock()
        self._runs = {}

    def start(self, context, cancel, budget):
        key = _scope(context)
        if not key or any(context.get(k) for k in (
            "on_event", "is_scheduled_task", "is_task", "is_delegated_task"
        )):
            return None
        run = Run(key, context, cancel, budget)
        with self._lock:
            self._runs.setdefault(key, []).append(run)
        with run.lock:
            run.schedule()
        return run

    def finish(self, run):
        run.stop()
        with self._lock:
            runs = self._runs.get(run.key)
            if runs and run in runs:
                runs.remove(run)
                if not runs:
                    del self._runs[run.key]

    def query(self, channel, context):
        with self._lock:
            runs = list(self._runs.get(_scope(context), ()))
        for run in runs:
            if run.answer(context):
                return
        channel.send_progress(context, t("当前没有运行中的任务。", "No active task."))


class Run:
    def __init__(self, key, context, cancel, budget):
        self.key = key
        self.context = context
        self.channel = context["channel"]
        self.cancel = cancel
        self.lock = Lock()
        self.stopped = False
        self.timer = None
        self.tools = set()
        self.started = self.visible = monotonic()
        self.last_tool = None
        self.remaining = budget
        self.reminders = 0
        seconds = self.channel.cfg("weixin_progress_interval", 0)
        self.interval = max(30, seconds) if type(seconds) is int and 0 < seconds <= 86400 else 0

    def active(self):
        return not (self.stopped or self.cancel.is_set() or self.channel._stop_event.is_set())

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.timer:
                self.timer.cancel()
                self.timer = None

    def tool_event(self, kind, call_id):
        with self.lock:
            self.last_tool = monotonic()
            if kind == "tool_execution_start":
                self.tools.add(call_id)
            elif kind == "tool_execution_end":
                self.tools.discard(call_id)

    def reserve_text(self, message):
        count = self.channel.text_bubbles(message)
        with self.lock:
            if not self.active() or self.remaining < count:
                return False
            self.remaining -= count
            self.visible = monotonic()
            return True

    def status(self):
        now = monotonic()
        elapsed = int(now - self.started)
        parts = [t(f"已运行 {elapsed} 秒", f"Running for {elapsed}s")]
        if self.tools:
            parts.append(t("等待工具返回", "Waiting for a tool"))
        if self.last_tool is not None:
            age = int(now - self.last_tool)
            parts.append(t(f"上次工具活动在 {age} 秒前", f"Last tool event {age}s ago"))
        return " · ".join(parts)

    def answer(self, context):
        # Reply using the query's own context token. Serialize only this run's
        # short, single-attempt sends with stop so they cannot follow the final.
        with self.lock:
            if not self.active():
                return False
            if self.channel.send_progress(context, self.status()):
                self.visible = monotonic()
            return True

    def schedule(self):
        if not self.interval or not self.remaining or self.reminders >= MAX_REMINDERS:
            return
        delay = max(0, self.interval - (monotonic() - self.visible))
        self.timer = Timer(delay, self.tick)
        self.timer.daemon = True
        try:
            self.timer.start()
        except RuntimeError:
            logger.warning("[Weixin] Could not start progress timer")

    def tick(self):
        with self.lock:
            if not self.active() or not self.remaining:
                return
            if monotonic() - self.visible >= self.interval:
                self.remaining -= 1
                self.reminders += 1
                if not self.channel.send_progress(self.context, self.status()):
                    return
                self.visible = monotonic()
            self.schedule()
