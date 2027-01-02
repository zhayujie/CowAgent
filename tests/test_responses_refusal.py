from models.openai.responses_adapter import responses_to_chat_completion


def test_refusal_survives_response_translation():
    result = responses_to_chat_completion(
        {
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "refusal", "refusal": "Cannot assist with this request."}]}
            ],
        }
    )
    assert result["choices"][0]["message"]["content"] == "Cannot assist with this request."


def test_normal_text_unchanged():
    result = responses_to_chat_completion(
        {"output": [{"type": "message", "content": [{"type": "output_text", "text": "hello"}]}]}
    )
    assert result["choices"][0]["message"]["content"] == "hello"


def test_stream_refusal_survives_translation():
    from models.openai.responses_adapter import responses_stream_to_chat_chunks

    events = [
        {"type": "response.refusal.delta", "delta": "Cannot assist."},
        {"type": "response.completed", "response": {"status": "completed"}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert chunks[0]["choices"][0]["delta"]["content"] == "Cannot assist."


def test_stream_keeps_done_only_content_without_replaying_streamed_parts():
    from models.openai.responses_adapter import responses_stream_to_chat_chunks

    events = [
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": "First"},
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "delta": " part."},
        {"type": "response.output_text.done", "output_index": 0, "content_index": 0, "text": "First part."},
        {"type": "response.output_text.done", "output_index": 0, "content_index": 1, "text": " Second part."},
        {"type": "response.refusal.done", "output_index": 1, "content_index": 0, "refusal": " Cannot assist."},
        {"type": "response.completed", "response": {"status": "completed"}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert [c["choices"][0]["delta"]["content"] for c in chunks[:-1]] == [
        "First", " part.", " Second part.", " Cannot assist."
    ]
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
