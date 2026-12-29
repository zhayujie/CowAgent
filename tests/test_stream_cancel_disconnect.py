"""Cancelling a running model call must close its provider connection."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.cancel import AgentCancelledError
from models.openai.openai_http_client import OpenAIHTTPClient


class _StreamModel:
    def __init__(self, api_base):
        self.model = "test"
        self.client = OpenAIHTTPClient(api_base=api_base, timeout=5)

    def call_stream(self, request):
        return self.client.chat_completions(model=self.model, stream=True)


def _check_provider_disconnect(monkeypatch, streaming):
    ready, closed, cancel, saw_chunk = (threading.Event() for _ in range(4))
    errors = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.connection.settimeout(4)
            if streaming:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(
                    b'data: {"choices": [{"delta": {"content": "hello"}}]}\n\n'
                    b": padding" + b" " * 4096 + b"\n\n"
                )
                self.wfile.flush()
            ready.set()
            try:
                if self.connection.recv(1) == b"":
                    closed.set()
            except OSError:
                closed.set()

    server = HTTPServer(("127.0.0.1", 0), Provider)
    server.timeout = 5
    worker = threading.Thread(target=server.handle_request)
    worker.start()
    runner = None
    try:
        monkeypatch.setattr("agent.tools.ToolManager", lambda: None)
        monkeypatch.setattr("agent.plugin.sync_tools_into_agent", lambda *a, **k: None)

        def on_event(event):
            if (
                event.get("type") == "message_update"
                and event["data"].get("delta") == "hello"
            ):
                saw_chunk.set()

        executor = AgentStreamExecutor(
            agent=None,
            model=_StreamModel(f"http://127.0.0.1:{server.server_port}"),
            system_prompt="",
            tools=[],
            cancel_event=cancel,
            on_event=on_event,
        )

        def run():
            try:
                executor._call_llm_stream(retry_on_empty=False)
            except BaseException as exc:
                errors.append(exc)

        runner = threading.Thread(target=run)
        runner.start()
        try:
            assert ready.wait(3)
            if streaming:
                assert saw_chunk.wait(3)
            assert not closed.is_set()
            cancel.set()
            assert closed.wait(2)
            runner.join(3)
            assert not runner.is_alive()
            assert len(errors) == 1 and isinstance(errors[0], AgentCancelledError)
            if streaming:
                assert "hello" in str(executor.messages)
        finally:
            cancel.set()
            runner.join(3)
    finally:
        if runner is not None:
            cancel.set()
            runner.join(3)
        worker.join(5)
        server.server_close()
    assert not worker.is_alive()


def test_cancel_before_response_headers_closes_provider_socket(monkeypatch):
    _check_provider_disconnect(monkeypatch, streaming=False)


def test_cancel_midstream_closes_provider_socket(monkeypatch):
    _check_provider_disconnect(monkeypatch, streaming=True)
