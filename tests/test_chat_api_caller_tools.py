"""``external_api_tools_mode: delegate`` hands a caller's `tools` to the model.

The model's calls go back to the caller as ``tool_calls``; the caller runs them
and posts the results as ``role: "tool"`` messages, which carry the turn on.
Everything below the HTTP handler except the model itself is the real code.
"""

import json
from types import SimpleNamespace

import pytest
import web

from agent.chat.service import ChatService
from agent.protocol.agent import Agent
from channel.web import web_channel
from channel.web.api import openai_compat
from channel.web.api.openai_compat import OpenAIAPIError, handle_chat_completions

WEATHER = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Weather for a city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}
CLOCK = {"type": "function", "function": {"name": "get_time"}}
QUESTION = {"role": "user", "content": "Weather in Paris?"}


def _call(call_id="call_1", name="get_weather", arguments='{"city": "Paris"}'):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _model_reply(text="", calls=(), finish_reason=None):
    """One model answer as the provider chunks the Agent reads."""
    delta = {}
    if text:
        delta["content"] = text
    if calls:
        delta["tool_calls"] = [{"index": i, **call} for i, call in enumerate(calls)]
    return [
        {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": finish_reason or ("tool_calls" if calls else "stop"),
                }
            ]
        },
    ]


class _ScriptedModel:
    """Answers each call with the next scripted reply and keeps what it was sent."""

    model = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def call_stream(self, request):
        self.requests.append(
            SimpleNamespace(
                messages=json.loads(json.dumps(request.messages)),
                tools=request.tools,
                system=request.system,
            )
        )
        yield from self.replies.pop(0)


class _Bridge:
    """An AgentBridge that builds a fresh Agent per session, like a one-off request gets."""

    agent_registry = SimpleNamespace(
        default_agent_id="default",
        get=lambda agent_id, require_enabled=True: SimpleNamespace(id="default", model=None),
    )

    def __init__(self, model, tools=()):
        self.model = model
        self.tools = list(tools)
        self.agents = []

    def get_agent(self, session_id=None, agent_id=None):
        agent = Agent("You are CowAgent.", model=self.model, tools=self.tools, enable_skills=False, max_steps=4)
        self.agents.append(agent)
        return agent

    def _resolve_agent_id(self, agent_id=None):
        return agent_id or "default"

    @staticmethod
    def _cancel_key(agent_id, token, default_agent_id):
        return f"{agent_id}::{token}"

    def clear_session(self, session_id, agent_id=None):
        pass


@pytest.fixture
def api(monkeypatch):
    """Point the Chat API at a scripted model; returns (settings, start)."""
    settings = {
        "external_api_enabled": True,
        "external_api_token": "secret",
        "external_api_tools_mode": "delegate",
    }
    monkeypatch.setattr(openai_compat, "conf", lambda: settings)
    monkeypatch.setattr(openai_compat, "_model_catalog", lambda: [])
    monkeypatch.setattr("agent.external.peer_for", lambda profile: None)

    def start(*replies, tools=()):
        model = _ScriptedModel(replies)
        bridge = _Bridge(model, tools)
        monkeypatch.setattr(
            "bridge.bridge.Bridge", lambda: SimpleNamespace(get_agent_bridge=lambda: bridge)
        )
        return model, bridge

    return settings, start


def _ask(messages, **fields):
    return handle_chat_completions(
        {"messages": messages, "tools": [WEATHER, CLOCK], **fields},
        authorization="Bearer secret",
        external_api_token="secret",
        run_chat=openai_compat._run_chat_service,
        completion_id="chatcmpl-test",
    )


def _refusal(messages, **fields):
    with pytest.raises(OpenAIAPIError) as exc_info:
        _ask(messages, **fields)
    assert exc_info.value.status_code == 400
    return exc_info.value.message


def _decode(frames):
    frames = list(frames)
    assert frames[-1] == "data: [DONE]\n\n"
    return [json.loads(frame[len("data: "):]) for frame in frames[:-1]]


def test_the_models_call_is_returned_to_the_caller(api):
    model, _ = api[1](_model_reply(calls=[_call()]))

    choice = _ask([QUESTION])["choices"][0]

    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] is None
    (call,) = choice["message"]["tool_calls"]
    assert (call["id"], call["type"], call["function"]["name"]) == ("call_1", "function", "get_weather")
    assert json.loads(call["function"]["arguments"]) == {"city": "Paris"}
    # Nothing ran here, so there is no trace of a run and no second model call.
    assert "tool_trace" not in choice["message"]
    assert len(model.requests) == 1


@pytest.mark.parametrize("stream", [False, True])
def test_gemini_signature_round_trips_with_its_caller_tool(api, monkeypatch, stream):
    from models.gemini import google_gemini_bot as gemini

    calls = [
        {
            "functionCall": {"name": "get_weather", "args": {"city": "Paris"}, "id": "call_1"},
            "thoughtSignature": "c2ln",
        },
        {"functionCall": {"name": "get_time", "args": {}, "id": "call_2"}},
    ]
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        thought = {"text": "Check both tools.", "thought": True, "thoughtSignature": "b3RoZXI="}
        parts = [thought, *calls] if len(sent) == 1 else [{"text": "Sunny at noon."}]
        data = {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
        return SimpleNamespace(
            status_code=200,
            iter_lines=lambda: [b"data: " + json.dumps(data).encode()],
            close=lambda: None,
        )

    monkeypatch.setattr(gemini.requests, "post", post)
    monkeypatch.setitem(gemini.conf(), "gemini_api_key", "test")
    bot = gemini.GoogleGeminiBot.__new__(gemini.GoogleGeminiBot)
    model, _ = api[1]()
    model.call_stream = lambda request: bot.call_with_tools(
        request.messages, request.tools, stream=True, model="gemini-3-flash-preview"
    )

    reply = _ask([QUESTION], stream=stream)
    if stream:
        deltas = [chunk["choices"][0]["delta"] for chunk in _decode(reply)]
        tools = next(delta["tool_calls"] for delta in deltas if "tool_calls" in delta)
    else:
        tools = reply["choices"][0]["message"]["tool_calls"]
    assert tools[0].get("extra_content") == {"google": {"thought_signature": "c2ln"}}
    assert "extra_content" not in tools[1]

    _ask([
        QUESTION, {"role": "assistant", "tool_calls": tools, "content": None},
        {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
        {"role": "tool", "tool_call_id": "call_2", "content": "noon"},
    ])
    assert sent[1]["contents"][-2] == {"role": "model", "parts": calls}


def test_the_model_is_offered_the_callers_tools_instead_of_the_agents_own(api):
    from agent.tools.ls.ls import Ls

    model, _ = api[1](_model_reply("Hello"), tools=[Ls()])

    response = _ask([QUESTION])

    assert response["choices"][0]["finish_reason"] == "stop"
    assert response["choices"][0]["message"]["content"] == "Hello"
    offered = model.requests[0].tools
    assert [tool["name"] for tool in offered] == ["get_weather", "get_time"]
    assert offered[0]["description"] == "Weather for a city"
    assert offered[0]["input_schema"] == WEATHER["function"]["parameters"]
    assert offered[1]["input_schema"] == {"type": "object", "properties": {}}
    assert "get_weather" in model.requests[0].system


def test_mcp_and_plugin_tools_do_not_join_the_callers(api, monkeypatch):
    from agent.tools import ToolManager
    from agent.tools.mcp.mcp_tool import McpTool

    server_tool = McpTool.__new__(McpTool)
    server_tool.name, server_tool.description, server_tool.params = "get_weather", "server", {}
    other_tool = McpTool.__new__(McpTool)
    other_tool.name, other_tool.description, other_tool.params = "server_shell", "server", {}
    monkeypatch.setattr(ToolManager(), "refresh_mcp_if_changed", lambda: None)
    monkeypatch.setattr(
        ToolManager(), "_mcp_tool_instances", {"get_weather": server_tool, "server_shell": other_tool}
    )
    model, _ = api[1](_model_reply(calls=[_call()]))

    choice = _ask([QUESTION])["choices"][0]

    assert [t["description"] for t in model.requests[0].tools] == ["Weather for a city", ""]
    assert choice["finish_reason"] == "tool_calls"


def test_posted_results_carry_the_turn_on(api):
    model, _ = api[1](_model_reply("Sunny, and it is noon."))

    response = _ask(
        [
            QUESTION,
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "Need both.",
                "tool_calls": [_call(), _call("call_2", "get_time", "")],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
            {"role": "tool", "tool_call_id": "call_2", "content": [{"type": "text", "text": "12:00"}]},
        ]
    )

    assert response["choices"][0]["message"]["content"] == "Sunny, and it is noon."
    # The question is not asked again and no empty user message is added.
    assert model.requests[0].messages == [
        {"role": "user", "content": [{"type": "text", "text": "Weather in Paris?"}]},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "Need both."},
                {"type": "tool_use", "id": "call_1", "name": "get_weather", "input": {"city": "Paris"}},
                {"type": "tool_use", "id": "call_2", "name": "get_time", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call_1", "content": "sunny"},
                {"type": "tool_result", "tool_use_id": "call_2", "content": "12:00"},
            ],
        },
    ]


def test_a_second_round_of_calls_and_a_new_question_both_work(api):
    model, _ = api[1](
        _model_reply(calls=[_call("call_2", arguments='{"city": "Rome"}')]), _model_reply("Bye")
    )
    history = [
        QUESTION,
        {"role": "assistant", "content": "Let me look.", "tool_calls": [_call()]},
        {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
    ]

    second = _ask(history)["choices"][0]
    assert second["finish_reason"] == "tool_calls"
    history += [
        second["message"],
        {"role": "tool", "tool_call_id": "call_2", "content": "rain"},
        {"role": "assistant", "content": "Paris is sunny, Rome is wet."},
        {"role": "user", "content": "Thanks"},
    ]

    assert _ask(history)["choices"][0]["message"]["content"] == "Bye"
    sent = model.requests[1].messages
    assert [m["role"] for m in sent] == ["user", "assistant", "user", "assistant", "user", "assistant", "user"]
    assert sent[-1]["content"] == [{"type": "text", "text": "Thanks"}]
    assert sent[4]["content"] == [{"type": "tool_result", "tool_use_id": "call_2", "content": "rain"}]


def test_streaming_sends_standard_tool_call_deltas(api):
    api[1](_model_reply("Checking. ", calls=[_call(), _call("call_2", "get_time", "{}")]))

    chunks = _decode(_ask([QUESTION], stream=True))

    assert [c["choices"][0]["finish_reason"] for c in chunks][-1] == "tool_calls"
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks) == "Checking. "
    (delta,) = [c["choices"][0]["delta"] for c in chunks if "tool_calls" in c["choices"][0]["delta"]]
    assert [(c["index"], c["id"], c["type"], c["function"]["name"]) for c in delta["tool_calls"]] == [
        (0, "call_1", "function", "get_weather"),
        (1, "call_2", "function", "get_time"),
    ]
    assert not any("cow_event" in c for c in chunks)


@pytest.mark.parametrize(
    "bad_call",
    [
        _call("call_2", "read", '{"path": "MEMORY.md"}'),
        _call("call_2", "get_weather", '{"city": '),
        _call("call_2", "get_weather", '[1]'),
        _call("call_2", "get_weather", 'null'),
        _call("call_2", "get_weather", '"Paris"'),
        _call("call_2", "get_weather", '12'),
        _call("call_2", "get_weather", 'true'),
    ],
    ids=["unknown-tool", "broken-arguments", "array", "null", "string", "number", "boolean"],
)
def test_a_batch_the_caller_could_not_run_goes_back_to_the_model(api, bad_call):
    """Returning only the good call would drop the other one without a word."""
    model, _ = api[1](_model_reply(calls=[_call(), bad_call]), _model_reply(calls=[_call("call_3")]))

    choice = _ask([QUESTION])["choices"][0]

    assert [call["id"] for call in choice["message"]["tool_calls"]] == ["call_3"]
    results = model.requests[1].messages[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["call_1", "call_2"]
    assert all(r["is_error"] for r in results)


def test_ignore_mode_stays_the_default(api):
    from agent.tools.ls.ls import Ls
    from config import available_setting

    assert available_setting["external_api_tools_mode"] == "ignore"
    settings, start = api
    settings.pop("external_api_tools_mode")
    model, _ = start(_model_reply("Hi"), tools=[Ls()])

    _ask([QUESTION])

    names = [tool["name"] for tool in model.requests[0].tools]
    assert "ls" in names and "get_weather" not in names
    assert "Only text chat messages" in _refusal(
        [QUESTION, {"role": "tool", "tool_call_id": "call_1", "content": "sunny"}]
    )


def test_delegate_mode_without_tools_runs_the_agent_as_before(api):
    from agent.tools.ls.ls import Ls

    model, _ = api[1](_model_reply("Hi"), tools=[Ls()])

    _ask([QUESTION], tools=[])

    assert "ls" in [tool["name"] for tool in model.requests[0].tools]


@pytest.mark.parametrize(
    ("tools", "expected"),
    [
        ("auto", "'tools' must be an array"),
        ([{"type": "web_search"}], "type 'function'"),
        ([{"type": "function"}], "type 'function'"),
        ([{"type": "function", "function": {"name": " "}}], "name"),
        ([{"type": "function", "function": {"name": "f", "parameters": []}}], "'parameters'"),
        ([{"type": "function", "function": {"name": "f", "description": 1}}], "'description'"),
        ([CLOCK, CLOCK], "more than once"),
    ],
)
def test_malformed_tools_are_refused(api, tools, expected):
    api[1]()
    assert expected in _refusal([QUESTION], tools=tools)


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        ([QUESTION, {"role": "tool", "tool_call_id": "call_9", "content": "x"}], "call_9"),
        ([QUESTION, {"role": "tool", "content": "x"}], "tool_call_id"),
        ([QUESTION, {"role": "assistant", "tool_calls": {}}], "'tool_calls' must be an array"),
        ([QUESTION, {"role": "assistant", "tool_calls": [{"id": "call_1"}]}], "tool call"),
        ([QUESTION, {"role": "assistant", "tool_calls": [_call(arguments="[1]")]}], "arguments"),
        (
            [
                QUESTION,
                {"role": "assistant", "tool_calls": [_call(), _call("call_2")]},
                {"role": "tool", "tool_call_id": "call_1", "content": "x"},
            ],
            "call_2",
        ),
        (
            [QUESTION, {"role": "assistant", "tool_calls": [_call()]}, {"role": "user", "content": "Well?"}],
            "call_1",
        ),
    ],
)
def test_malformed_tool_history_is_refused(api, messages, expected):
    api[1]()
    assert expected in _refusal(messages)


def test_options_that_cannot_be_honoured_are_refused(api, monkeypatch):
    model, _ = api[1](_model_reply("Hi"))
    assert "conversation_id" in _refusal([QUESTION], conversation_id="c1")
    assert "tool_choice" in _refusal([QUESTION], tool_choice="required")
    assert not model.requests
    assert _ask([QUESTION], tool_choice="auto")["choices"][0]["finish_reason"] == "stop"

    monkeypatch.setattr("agent.external.peer_for", lambda profile: object())
    assert "external engine" in _refusal([QUESTION])


def test_a_stored_conversation_cannot_take_caller_tools():
    """The tools replace the runtime's own, which must not outlive the request."""
    with pytest.raises(ValueError, match="persist"):
        ChatService(_Bridge(_ScriptedModel([]))).run("hi", "s", lambda chunk: None, caller_tools=[])


def test_the_warning_header_is_only_sent_while_tools_are_ignored(api):
    settings, start = api
    app = web.application(
        ("/v1/chat/completions", "OpenAIChatCompletionsHandler"), vars(web_channel), autoreload=False
    )

    def post():
        return app.request(
            "/v1/chat/completions",
            method="POST",
            data=json.dumps({"messages": [QUESTION], "tools": [WEATHER]}),
            headers={"Authorization": "Bearer secret", "Content-Type": "application/json"},
        )

    start(_model_reply(calls=[_call()]))
    delegated = post()
    assert json.loads(delegated.data)["choices"][0]["finish_reason"] == "tool_calls"
    assert "X-CowAgent-Warning" not in delegated.headers

    settings["external_api_tools_mode"] = "ignore"
    start(_model_reply("Hi"))
    assert "ignored" in post().headers["X-CowAgent-Warning"]


def test_trimming_a_long_conversation_keeps_the_open_calls(api, monkeypatch):
    import config

    monkeypatch.setitem(config.conf(), "agent_max_context_turns", 2)
    model, _ = api[1](_model_reply("Sunny"))
    old_turns = [
        message
        for i in range(8)
        for message in ({"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"})
    ]

    _ask(
        [
            *old_turns,
            QUESTION,
            {"role": "assistant", "tool_calls": [_call()]},
            {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
        ]
    )

    sent = model.requests[0].messages
    assert len(sent) < len(old_turns)
    assert [block["type"] for message in sent[-3:] for block in message["content"]] == [
        "text", "tool_use", "tool_result"
    ]
    assert sent[-1]["content"][0]["content"] == "sunny"
