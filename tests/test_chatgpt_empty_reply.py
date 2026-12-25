# encoding:utf-8
"""ChatGPT must not treat an answer without text as a normal reply.

A reasoning model that spends the whole ``max_completion_tokens`` budget on
reasoning answers with ``finish_reason: "length"``, a non-zero
``completion_tokens`` and an empty ``content``. ``reply()`` only looked at
``completion_tokens``, so it stored ``{"role": "assistant", "content": ""}``
in the session and returned an empty TEXT reply, which the channel drops --
the user got no answer at all.
"""
import models.chatgpt.chat_gpt_bot as chatgpt_module
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.chatgpt.chat_gpt_session import ChatGPTSession
from models.session_manager import SessionManager


class _EmptyAnswerClient:
    def __init__(self):
        self.requests = []

    def chat_completions(self, **kwargs):
        # The bot passes session.messages itself; copy it before it is mutated.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return {
            "choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 1000, "total_tokens": 1020},
        }


def _bot(monkeypatch):
    monkeypatch.setattr(chatgpt_module, "conf", lambda: {})
    bot = chatgpt_module.ChatGPTBot.__new__(chatgpt_module.ChatGPTBot)
    bot._bot_type = ""
    bot._http_client = _EmptyAnswerClient()
    bot._use_responses_for_plain_calls = lambda: False
    bot.args = {"model": "o4-mini"}
    bot.sessions = SessionManager(ChatGPTSession, model="o4-mini")
    return bot


def _context(session_id="u1"):
    context = Context(ContextType.TEXT, "hello")
    context["session_id"] = session_id
    return context


def test_empty_answer_is_an_error_reply(monkeypatch):
    reply = _bot(monkeypatch).reply("hello", _context())

    assert reply.type == ReplyType.ERROR
    assert reply.content


def test_empty_answer_is_not_kept_in_the_session(monkeypatch):
    bot = _bot(monkeypatch)
    bot.reply("hello", _context())
    bot.reply("second question", _context())

    sent = [(m["role"], m["content"]) for m in bot._http_client.requests[-1]["messages"] if m["role"] != "system"]
    assert sent == [("user", "second question")]
