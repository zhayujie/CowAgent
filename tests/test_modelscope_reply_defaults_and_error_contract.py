# encoding:utf-8
"""ModelScope defaults and sync error propagation."""

import json

from unittest.mock import MagicMock, Mock, patch
from types import SimpleNamespace

from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from models.modelscope.modelscope_bot import ModelScopeBot
from tests.sleep_stub import stub_sleep


def _bot():
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.api_key = "test-key"
    bot.base_url = "https://api.example.test/v1"
    bot.args = {
        "model": "Qwen/Qwen3-8B",
        "temperature": 0.3,
        "top_p": 1.0,
    }
    return bot


def _error_response(status_code=400):
    response = Mock(status_code=status_code)
    response.json.return_value = {"error": {"message": "Invalid model id: "}}
    return response


def test_reply_text_without_args_uses_configured_default_model():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    post = Mock(return_value=_error_response())

    with patch("models.modelscope.modelscope_bot.requests.post", post):
        result = bot.reply_text(session)

    body = post.call_args.kwargs["json"]
    assert body["model"] == "Qwen/Qwen3-8B"
    assert body["temperature"] == 0.3
    assert body["top_p"] == 1.0
    assert post.call_count == 1
    assert result["error"] is True
    assert result["status_code"] == 400


def test_reply_text_args_still_override_defaults():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    post = Mock(return_value=_error_response())

    with patch("models.modelscope.modelscope_bot.requests.post", post):
        bot.reply_text(session, args={"model": "custom-model"})

    body = post.call_args.kwargs["json"]
    assert body["model"] == "custom-model"
    assert "temperature" not in body
    assert "top_p" not in body


def test_reply_text_stream_args_are_not_merged_with_defaults():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])

    def lines():
        yield b"data: [DONE]"

    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = lines
    post = Mock(return_value=response)

    with patch("models.modelscope.modelscope_bot.requests.post", post):
        bot.reply_text_stream(session, args={"model": "custom-model"})

    body = post.call_args.kwargs["json"]
    assert body["model"] == "custom-model"
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert "temperature" not in body
    assert "top_p" not in body


def test_reply_text_stream_failure_paths_carry_error_contract():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])

    response = Mock(status_code=401)
    response.json.return_value = {"error": {"message": "invalid key"}}
    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        result = bot.reply_text_stream(session, args={"model": "m"})
    assert result["error"] is True
    assert result["status_code"] == 401
    assert result["completion_tokens"] == 0
    assert "API Key" in result["content"]

    with patch("models.modelscope.modelscope_bot.requests.post", side_effect=RuntimeError("boom")):
        result = bot.reply_text_stream(session, args={"model": "m"})
    assert result["error"] is True
    assert result["status_code"] == 500
    assert result["completion_tokens"] == 0


def test_reply_marks_empty_completion_reply_as_error():
    bot = _bot()
    bot.sessions = MagicMock()
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    bot.sessions.session_query.return_value = session
    context = Context(
        ContextType.TEXT,
        "hi",
        {"session_id": "s1"},
    )

    with patch.object(bot, "reply_text", return_value={
        "completion_tokens": 0,
        "content": "提问太快啦，请休息一下再问我吧",
        "error": True,
        "status_code": 400,
    }):
        reply = bot.reply("hi", context)

    assert reply.type == ReplyType.ERROR
    assert reply.content == "提问太快啦，请休息一下再问我吧"


def test_reply_respects_global_thinking_toggle():
    bot = _bot()
    bot.args["model"] = "Qwen/Qwen3.8-27B"
    bot.sessions = MagicMock()
    session = MagicMock(messages=[{"role": "user", "content": "hi"}])
    bot.sessions.session_query.return_value = session

    for enabled in (False, True):
        context = Context(ContextType.TEXT, "hi", {"session_id": "s1"})
        with patch("models.modelscope.modelscope_bot.conf", return_value={
            "enable_thinking": enabled,
        }), patch.object(bot, "reply_text_stream", return_value={
            "completion_tokens": 1,
            "content": "ok",
            "total_tokens": 2,
        }) as reply_text_stream:
            bot.reply("hi", context)

        assert reply_text_stream.call_args.kwargs["args"]["enable_thinking"] is enabled


def test_non_json_error_body_preserves_status_code():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    response = MagicMock(status_code=401, text="<html>401</html>")
    response.json.side_effect = ValueError("not json")

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response) as post:
        result = bot.reply_text(session)

    assert post.call_count == 1
    assert result == {
        "completion_tokens": 0,
        "content": "授权失败，请检查 API Key 是否正确",
        "error": True,
        "status_code": 401,
    }


def test_text_stays_on_model_and_explicit_image_create_uses_image_generation():
    bot = _bot()
    session = Mock(messages=[])
    bot.sessions = Mock()
    bot.sessions.session_query.return_value = session
    create_img = Mock()
    reply_text = Mock(return_value={
        "total_tokens": 18,
        "completion_tokens": 8,
        "content": "a description",
    })

    with patch.object(bot, "create_img", create_img), \
            patch.object(bot, "reply_text", reply_text):
        result = bot.call_with_tools(
            [{"role": "user", "content": "描述 https://example.test/images/photo.png"}],
            tools=None,
            stream=False,
            session_id="s1",
        )

    create_img.assert_not_called()
    assert result["choices"][0]["message"]["content"] == "a description"

    bot._last_context = SimpleNamespace(
        type=ContextType.IMAGE_CREATE,
        content="画一只猫",
    )
    create_img.reset_mock()
    create_img.return_value = (True, "https://example.test/cat.png")

    with patch.object(bot, "create_img", create_img):
        result = bot.call_with_tools([], tools=None, stream=False)

    create_img.assert_called_once_with("画一只猫")
    assert "https://example.test/cat.png" in result["choices"][0]["message"]["content"]


def test_call_with_tools_builds_request_and_respects_disabled_thinking():
    bot = _bot()
    session = Mock(messages=[])
    bot.sessions = Mock()
    bot.sessions.session_query.return_value = session

    def lines():
        yield b"data: [DONE]"

    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = lines
    post = Mock(return_value=response)

    with patch("models.modelscope.modelscope_bot.requests.post", post):
        list(bot.call_with_tools(
            [{"role": "user", "content": "hi"}],
            tools=None,
            stream=True,
            model="Qwen/Qwen3.8-27B",
            system="You are a helpful assistant.",
            session_id="session-1",
            channel_type="web",
            thinking={"type": "disabled"},
        ))

    body = post.call_args.kwargs["json"]
    assert body["messages"][0] == {
        "role": "system",
        "content": "You are a helpful assistant.",
    }
    assert body["messages"][1] == {"role": "user", "content": "hi"}
    assert "system" not in body
    assert "session_id" not in body
    assert "channel_type" not in body
    assert "thinking" not in body
    assert body["enable_thinking"] is False

    with patch("models.modelscope.modelscope_bot.requests.post", post):
        list(bot.call_with_tools(
            [{"role": "user", "content": "hi"}],
            tools=None,
            stream=True,
            model="Qwen/Qwen3.8-27B",
            thinking={"type": "enabled"},
            reasoning_effort="low",
            thinking_budget=64,
        ))

    body = post.call_args.kwargs["json"]
    assert body["enable_thinking"] is True
    assert body["reasoning_effort"] == "low"
    assert "thinking_budget" not in body

    # Only an explicit "enabled" turns thinking on; unknown types stay off.
    with patch("models.modelscope.modelscope_bot.requests.post", post):
        list(bot.call_with_tools(
            [{"role": "user", "content": "hi"}],
            tools=None,
            stream=True,
            model="Qwen/Qwen3.8-27B",
            thinking={"type": "adaptive"},
        ))

    body = post.call_args.kwargs["json"]
    assert body["enable_thinking"] is False


def test_tool_history_with_a_mixed_user_message_is_split():
    # Upstream's test_modelscope_tool_call_history.py covers tool_use -> tool_calls
    # and tool_result -> a tool message. This covers a user message that mixes a
    # tool_result with plain text, which must come out as two messages.
    bot = _bot()
    messages = [
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "call-1", "name": "read", "input": {"path": "a.txt"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "call-1", "content": "file content"},
            {"type": "text", "text": "Please continue."},
        ]},
    ]

    converted = bot._convert_messages_for_modelscope(messages)

    assert converted[1:] == [
        {"role": "tool", "tool_call_id": "call-1", "content": "file content"},
        {"role": "user", "content": "Please continue."},
    ]


def test_sync_response_forwards_prompt_tokens_into_usage():
    # Upstream's sync tests cover tool_calls and finish_reason on this path, but
    # their payloads carry no prompt_tokens. reply_text parses it and
    # _handle_sync_response forwards it into usage; a hardcoded 0 here would
    # silently break the agent's context indicator for ModelScope.
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{
            "message": {"role": "assistant", "content": "hello"},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        result = bot._handle_sync_response(session, bot.args)

    assert result["usage"] == {
        "prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7,
    }


def test_sync_tool_call_with_null_content_reads_as_empty_text():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "ls", "arguments": "{}"},
                }],
            },
            "finish_reason": "tool_calls",
        }],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
    }

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        result = bot.reply_text(session, args=dict(bot.args))

    assert result["content"] == ""
    assert result["tool_calls"][0]["id"] == "call-1"
    assert result["finish_reason"] == "tool_calls"


def test_sync_response_with_null_usage_keeps_the_answer():
    bot = _bot()
    session = Mock(messages=[{"role": "user", "content": "hi"}])
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{
            "message": {"role": "assistant", "content": "hello"},
            "finish_reason": "stop",
        }],
        "usage": None,
    }

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response) as post:
        result = bot.reply_text(session, args=dict(bot.args))

    assert result["content"] == "hello"
    assert result["completion_tokens"] == 0
    assert "error" not in result
    assert post.call_count == 1


def test_sync_call_with_tools_error_returns_dict():
    bot = _bot()
    bot.sessions = Mock()
    bot.sessions.session_query.side_effect = RuntimeError("session failed")

    result = bot.call_with_tools(
        [{"role": "user", "content": "hi"}],
        tools=None,
        stream=False,
    )

    assert result == {
        "error": True,
        "message": "session failed",
        "status_code": 500,
    }


def test_call_vision_posts_openai_compatible_image_payload():
    bot = _bot()
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{"message": {"content": "a cat wearing a hat"}}],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 6,
            "total_tokens": 16,
        },
    }

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response) as post:
        result = bot.call_vision(
            "https://example.test/photo.png",
            "描述这张图片",
            max_tokens=256,
        )

    assert post.call_args.args[0] == "https://api.example.test/v1/chat/completions"
    payload = post.call_args.kwargs["json"]
    assert payload["model"] == "Qwen/Qwen3-8B"
    assert payload["max_tokens"] == 256
    assert payload["messages"] == [{
        "role": "user",
        "content": [
            {"type": "text", "text": "描述这张图片"},
            {"type": "image_url", "image_url": {"url": "https://example.test/photo.png"}},
        ],
    }]
    assert result["content"] == "a cat wearing a hat"
    assert result["usage"]["total_tokens"] == 16
    # Non-thinking models must not receive the enable_thinking parameter.
    assert "enable_thinking" not in payload


def test_call_vision_disables_thinking_pass_on_hybrid_models():
    bot = _bot()
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{"message": {"content": "red"}}],
        "usage": {},
    }

    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response) as post:
        bot.call_vision(
            "https://example.test/photo.png",
            "什么颜色",
            model="Qwen/Qwen3.8-27B",
        )

    payload = post.call_args.kwargs["json"]
    assert payload["enable_thinking"] is False


def test_modelscope_vision_catalog_is_curated_to_chat_vision_families():
    from common import const

    assert ModelScopeBot.model_supports_vision("Qwen/Qwen3.8-27B")
    assert ModelScopeBot.model_supports_vision("Qwen/Qwen3.8-Flash-Next")
    assert ModelScopeBot.model_supports_vision("Qwen/Qwen4-35B-A3B")
    assert ModelScopeBot.model_supports_vision("Qwen/Qwen3.5-27B")
    assert ModelScopeBot.model_supports_vision("deepseek-ai/DeepSeek-V4.1-Flash-1017")
    assert not ModelScopeBot.model_supports_vision("Qwen/Qwen-Image-Edit")
    assert not ModelScopeBot.model_supports_vision("XGenerationLab/XiYanSQL-QwenCoder-32B-2412")
    assert not ModelScopeBot.model_supports_vision("ZhipuAI/GLM-5.2")
    assert not ModelScopeBot.model_supports_vision("MiniMax/MiniMax-M3")
    assert not ModelScopeBot.model_supports_vision("meituan-longcat/LongCat-Flash-Lite")

    allowed_prefixes = (
        "deepseek-ai/DeepSeek-V4-Pro-0813",
        "deepseek-ai/DeepSeek-V4.1-Flash-1017",
        "Qwen/Qwen3.5-",
        "Qwen/Qwen3.8-",
        "Qwen/Qwen4-",
    )
    forbidden_markers = ("Image-Edit", "QwenCoder", "SQL", "-PT")

    assert const.MODELSCOPE_MODEL_LIST
    assert all(
        model.startswith(allowed_prefixes)
        for model in const.MODELSCOPE_MODEL_LIST
    )
    assert not any(
        any(marker in model for marker in forbidden_markers)
        for model in const.MODELSCOPE_MODEL_LIST
    )


def test_create_img_rejects_missing_modelscope_image_model():
    bot = _bot()

    with patch("models.modelscope.modelscope_bot.conf", return_value={}), \
            patch("models.modelscope.modelscope_bot.requests.post") as post:
        result = bot.create_img("a cat")

    post.assert_not_called()
    assert result == (False, "ModelScope text_to_image is not configured")


def test_vision_tool_discovers_modelscope_provider():
    from agent.tools.vision.vision import Vision
    from common import const

    fake_conf = Mock()
    fake_conf.get.side_effect = lambda key, default=None: {
        "modelscope_api_key": "test-key",
        "use_linkai": False,
        "tools": {},
    }.get(key, default)
    fake_bot = Mock()
    fake_bot.call_vision = Mock()

    with patch("agent.tools.vision.vision.conf", return_value=fake_conf), \
            patch("models.bot_factory.create_bot", return_value=fake_bot) as create_bot:
        providers = Vision()._resolve_providers()

    create_bot.assert_called_with(const.MODELSCOPE)
    assert providers[0].name == "ModelScope"
    assert providers[0].model_override == const.MODELSCOPE_QWEN38_27B
    assert providers[0].use_bot is True


def test_create_img_uses_configured_model_and_polls_async_task(monkeypatch):
    bot = _bot()
    create_response = Mock(status_code=200)
    create_response.json.return_value = {"task_id": "task-1"}
    task_response = Mock(status_code=200)
    task_response.json.return_value = {
        "task_status": "SUCCEED",
        "output_images": ["https://example.test/generated.png"],
    }
    # Only this thread's sleeps are recorded; patching time.sleep directly would
    # also capture the consumer loops earlier tests leave in the background.
    sleeps = stub_sleep(monkeypatch)

    with patch("models.modelscope.modelscope_bot.conf", return_value={
        "text_to_image": "Qwen/Qwen-Image-2.1-Turbo",
    }), patch("models.modelscope.modelscope_bot.requests.post", return_value=create_response) as post, \
            patch("models.modelscope.modelscope_bot.requests.get", return_value=task_response) as get:
        ok, image_url = bot.create_img("画一只猫")

    assert (ok, image_url) == (True, "https://example.test/generated.png")
    assert post.call_args.args[0] == "https://api.example.test/v1/images/generations"
    assert post.call_args.kwargs["headers"]["X-ModelScope-Async-Mode"] == "true"
    payload = json.loads(post.call_args.kwargs["data"])
    assert payload == {
        "model": "Qwen/Qwen-Image-2.1-Turbo",
        "prompt": "画一只猫",
        "n": 1,
    }
    assert get.call_args.args[0] == "https://api.example.test/v1/tasks/task-1"
    assert get.call_args.kwargs["headers"]["X-ModelScope-Task-Type"] == "image_generation"
    assert sleeps == [5]


def test_tool_calls_are_left_for_agent_execution_in_sync_and_stream():
    bot = _bot()
    session = Mock(messages=[])
    bot.sessions = Mock()
    bot.sessions.session_query.return_value = session
    create_img = Mock()
    tool_call = {
        "id": "call-1",
        "type": "function",
        "function": {
            "name": "generate_image",
            "arguments": json.dumps({"prompt": "a cat"}),
        },
    }

    with patch.object(bot, "create_img", create_img), \
            patch.object(bot, "reply_text", return_value={
                "completion_tokens": 1,
                "content": "",
                "tool_calls": [tool_call],
            }):
        sync_result = bot._handle_sync_response(session, bot.args)

    create_img.assert_not_called()
    assert sync_result["choices"][0]["message"]["tool_calls"] == [tool_call]

    def lines():
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call-1","function":{"name":"generate_image","arguments":"{\\"prompt\\":\\"a cat\\"}"}}]}}]}'
        yield b'data: [DONE]'

    response = MagicMock(status_code=200, text="")
    response.iter_lines.side_effect = lines
    create_img.reset_mock()

    with patch.object(bot, "create_img", create_img), \
            patch("models.modelscope.modelscope_bot.requests.post", return_value=response):
        chunks = list(bot._handle_stream_response(session, bot.args))

    create_img.assert_not_called()
    stream_tool_calls = [
        chunk["choices"][0]["delta"]["tool_calls"]
        for chunk in chunks
        if chunk.get("choices")
        and chunk["choices"][0].get("delta", {}).get("tool_calls")
    ]
    assert stream_tool_calls[0][0]["function"]["name"] == "generate_image"
