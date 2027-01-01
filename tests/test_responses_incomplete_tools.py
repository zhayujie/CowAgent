from models.openai.responses_adapter import responses_to_chat_completion, responses_stream_to_chat_chunks


def test_filtered_response_reports_content_filter():
    response = {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}
    assert responses_to_chat_completion(response)["choices"][0]["finish_reason"] == "content_filter"


def test_filtered_stream_reports_content_filter_after_partial_text():
    events = [
        {"type": "response.output_text.delta", "delta": "Partial"},
        {"type": "response.incomplete",
         "response": {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert chunks[0]["choices"][0]["delta"]["content"] == "Partial"
    assert chunks[-1]["choices"][0]["finish_reason"] == "content_filter"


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


def test_parallel_calls_get_arguments_once_even_when_only_one_streams_deltas():
    events = [
        {"type": "response.output_item.added", "output_index": 1,
         "item": {"type": "function_call", "call_id": "a", "name": "read"}},
        {"type": "response.output_item.added", "output_index": 3,
         "item": {"type": "function_call", "call_id": "b", "name": "read"}},
        {"type": "response.function_call_arguments.delta", "output_index": 3, "delta": '{"path":"b"}'},
        {"type": "response.function_call_arguments.done", "output_index": 3, "arguments": '{"path":"b"}'},
        {"type": "response.function_call_arguments.done", "output_index": 1, "arguments": '{"path":"a"}'},
        {"type": "response.output_item.done", "output_index": 1,
         "item": {"type": "function_call", "call_id": "a", "status": "completed", "arguments": '{"path":"a"}'}},
        {"type": "response.completed", "response": {"status": "completed"}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    arguments = ["", ""]
    for chunk in chunks:
        for call in chunk["choices"][0]["delta"].get("tool_calls", []):
            arguments[call["index"]] += call["function"]["arguments"]
    assert arguments == ['{"path":"a"}', '{"path":"b"}']
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_completed_output_item_can_supply_arguments_without_a_separate_arguments_event():
    item = {"type": "function_call", "call_id": "a", "name": "read"}
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.output_item.done", "output_index": 0,
         "item": {**item, "status": "completed", "arguments": '{"path":"a"}'}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    calls = [tc for chunk in chunks for tc in chunk["choices"][0]["delta"].get("tool_calls", [])]
    assert "".join(tc["function"]["arguments"] for tc in calls) == '{"path":"a"}'
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_unmatched_or_incomplete_done_events_do_not_fill_another_call():
    item = {"type": "function_call", "call_id": "a", "name": "read"}
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.function_call_arguments.done", "output_index": 1, "arguments": "{}"},
        {"type": "response.output_item.done", "output_index": 0,
         "item": {**item, "status": "incomplete", "arguments": '{"path":'}},
        {"type": "response.incomplete",
         "response": {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}},
    ]
    chunks = list(responses_stream_to_chat_chunks(iter(events)))
    assert len(chunks) == 2
    assert chunks[-1]["choices"][0]["finish_reason"] == "length"
