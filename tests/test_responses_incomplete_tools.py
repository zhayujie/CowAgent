from models.openai.responses_adapter import responses_to_chat_completion, responses_stream_to_chat_chunks


def test_nonstream_truncated_tool_call_reports_length():
    result = responses_to_chat_completion(
        {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [{"type": "function_call", "call_id": "c", "name": "read", "arguments": "{"}],
        }
    )
    assert result["choices"][0]["finish_reason"] == "length"


def test_stream_truncated_tool_call_reports_length():
    events = [
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {"type": "function_call", "call_id": "c", "name": "read"},
        },
        {
            "type": "response.incomplete",
            "response": {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
        },
    ]
    assert list(responses_stream_to_chat_chunks(iter(events)))[-1]["choices"][0]["finish_reason"] == "length"


def test_completed_tool_call_unchanged():
    result = responses_to_chat_completion(
        {"status": "completed", "output": [{"type": "function_call", "name": "read", "arguments": "{}"}]}
    )
    assert result["choices"][0]["finish_reason"] == "tool_calls"


def test_stream_eof_with_one_cut_off_call_keeps_finish_reason_unset():
    # The closing brace is inside the file content. A synthetic finish reason
    # would let json-repair turn this prefix into a runnable write.
    events = [
        {"type": "response.output_item.added", "output_index": 1,
         "item": {"type": "function_call", "call_id": "a", "name": "write"}},
        {"type": "response.function_call_arguments.delta", "output_index": 1,
         "delta": '{"path":"billing.py","content":"RATES = {}'},
        {"type": "response.function_call_arguments.delta", "output_index": 2,
         "delta": '{"path":"notes.txt"}'},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert all(chunk["choices"][0]["finish_reason"] is None for chunk in chunks)


def test_stream_eof_with_complete_interleaved_arguments_reports_tool_calls():
    events = [
        {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '{"path":'},
        {"type": "response.function_call_arguments.delta", "output_index": 2, "delta": '{}'},
        {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '"notes.txt"}'},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_text_stream_eof_still_reports_stop():
    events = [{"type": "response.output_text.delta", "delta": "hello"}]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
