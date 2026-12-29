"""A link that ends like a file can answer with a page about it, as on GitHub."""

import http.server
import threading

import pytest

from agent.tools.web_fetch.web_fetch import WebFetch

PAGE = (
    "\n\n<!-- viewer -->\n<!DOCTYPE html>\n<html><head><title>README.md at main</title>"
    "<script>var theme = 1;</script></head>"
    "<body><article><h1>Install</h1><p>Run &amp; enjoy</p></article></body></html>"
)
MARKDOWN = "# Install\n\n    pip install <package>\n"
RESPONSES = {
    "/blob/main/README.md": ("text/html; charset=utf-8", PAGE),
    "/blob/main/report.pdf": ("text/html; charset=utf-8", PAGE),
    "/raw/README.md": ("text/plain; charset=utf-8", MARKDOWN),
    "/mislabelled/README.md": ("text/html", MARKDOWN),
    "/raw/page-source.txt": ("text/plain", PAGE),
}


@pytest.fixture(scope="module")
def base_url():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            content_type, body = RESPONSES[self.path]
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _fetch(base_url, path, tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_SECURITY_SSRF_PROTECTION", "false")
    result = WebFetch({"cwd": str(tmp_path)}).execute({"url": base_url + path})
    assert result.status == "success", result.result
    return result.result


@pytest.mark.parametrize("path", ["/blob/main/README.md", "/blob/main/report.pdf"])
def test_a_page_about_a_file_is_read_as_a_page(base_url, tmp_path, monkeypatch, path):
    text = _fetch(base_url, path, tmp_path, monkeypatch)
    assert text.startswith("Title: README.md at main")
    assert "Install" in text and "Run & enjoy" in text
    assert "<" not in text and "theme" not in text
    # The page is not left behind as if it were the file.
    assert not list((tmp_path / "tmp").iterdir())


@pytest.mark.parametrize("path", ["/raw/README.md", "/mislabelled/README.md"])
def test_the_file_itself_keeps_its_text(base_url, tmp_path, monkeypatch, path):
    assert _fetch(base_url, path, tmp_path, monkeypatch).endswith(MARKDOWN)


def test_a_text_file_with_html_source_stays_source(base_url, tmp_path, monkeypatch):
    assert "<h1>Install</h1>" in _fetch(base_url, "/raw/page-source.txt", tmp_path, monkeypatch)
