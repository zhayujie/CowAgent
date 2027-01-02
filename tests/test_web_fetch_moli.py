"""Moli backend for the web_fetch tool.

Covers provider selection, local CLI dispatch and fixed argv, URL safety
fallbacks, document priority, Markdown truncation, and CLI failure mapping.
The Moli executable is mocked except in one test that runs a fake script.
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.tools.base_tool import ToolResult
from agent.tools.utils.url_safety import strict_url_guard
from agent.tools.web_fetch import web_fetch as web_fetch_module
from agent.tools.web_fetch.web_fetch import WebFetch


URL = "https://example.com/article"
MOLI_CONFIG = {"tools": {"web_fetch": {"provider": "moli"}}}


@pytest.fixture(autouse=True)
def _ssrf_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WEB_SECURITY_SSRF_PROTECTION", raising=False)


def _execute(url=URL, cfg=None, stdout="# Article\n\nBody.", stderr="", returncode=0, run_error=None):
    cfg = cfg if cfg is not None else MOLI_CONFIG
    if isinstance(stdout, str):
        stdout = stdout.encode("utf-8")
    if isinstance(stderr, str):
        stderr = stderr.encode("utf-8")

    def fake_run(cmd, **kwargs):
        if run_error is not None:
            raise run_error
        kwargs["stdout"].write(stdout)
        kwargs["stderr"].write(stderr)
        return subprocess.CompletedProcess(cmd, returncode)

    with patch.object(web_fetch_module, "conf", lambda: cfg), \
            patch.object(web_fetch_module.subprocess, "run", side_effect=fake_run) as mock_run:
        result = WebFetch().execute({"url": url})
    return result, mock_run


class TestMoliProviderSelection:
    def test_default_provider_is_direct(self):
        with patch.object(web_fetch_module, "conf", lambda: {}):
            assert web_fetch_module._fetch_provider() == "direct"

    def test_moli_provider_opt_in(self):
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG):
            assert web_fetch_module._fetch_provider() == "moli"

    def test_unknown_provider_lists_moli(self):
        cfg = {"tools": {"web_fetch": {"provider": "scrape"}}}
        with patch.object(web_fetch_module, "conf", lambda: cfg):
            with pytest.raises(ValueError, match="moli"):
                web_fetch_module._fetch_provider()


class TestMoliFetchBackend:
    def test_success_returns_content_and_exact_argv(self):
        result, mock_run = _execute(stdout="# Article\n\nBody text.\n")

        assert result.status == "success"
        assert result.result == "Content:\n# Article\n\nBody text."
        assert mock_run.call_args.args[0] == [
            "moli", "fetch", "--dump", "markdown",
            "--block-host-file-access",
            "--wait", "networkidle",
            "--timeout-ms", str(web_fetch_module.DEFAULT_TIMEOUT * 1000),
            "--fail",
            URL,
        ]
        kwargs = mock_run.call_args.kwargs
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["timeout"] == web_fetch_module.MOLI_TIMEOUT
        assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def test_default_direct_provider_does_not_run_moli(self):
        with patch.object(web_fetch_module, "conf", lambda: {}), \
                patch.object(WebFetch, "_fetch_webpage",
                             return_value=ToolResult.success("direct result")) as direct, \
                patch.object(web_fetch_module.subprocess, "run") as mock_run:
            result = WebFetch().execute({"url": URL})

        assert result.status == "success"
        assert result.result == "direct result"
        direct.assert_called_once_with(URL)
        mock_run.assert_not_called()

    def test_blocked_url_never_reaches_moli(self):
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG), \
                patch.object(web_fetch_module, "validate_url_safe",
                             side_effect=ValueError("URL resolves to a private address")), \
                patch.object(web_fetch_module.subprocess, "run") as mock_run:
            result = WebFetch().execute({"url": "http://169.254.169.254/"})

        assert result.status == "error"
        assert "private" in result.result
        mock_run.assert_not_called()

    def test_strict_guard_with_allowlist_uses_direct_path(self):
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG), \
                patch.object(WebFetch, "_fetch_webpage",
                             return_value=ToolResult.success("direct result")) as direct, \
                patch.object(web_fetch_module.subprocess, "run") as mock_run:
            with strict_url_guard(["example.com"]):
                result = WebFetch().execute({"url": "https://docs.example.com/article"})

        assert result.status == "success"
        assert result.result == "direct result"
        direct.assert_called_once_with("https://docs.example.com/article")
        mock_run.assert_not_called()

    def test_ssrf_protection_env_uses_direct_path(self, monkeypatch):
        monkeypatch.setenv("WEB_SECURITY_SSRF_PROTECTION", "1")
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG), \
                patch.object(WebFetch, "_fetch_webpage",
                             return_value=ToolResult.success("direct result")) as direct, \
                patch.object(web_fetch_module.subprocess, "run") as mock_run:
            result = WebFetch().execute({"url": "https://93.184.216.34/article"})

        assert result.status == "success"
        assert result.result == "direct result"
        direct.assert_called_once_with("https://93.184.216.34/article")
        mock_run.assert_not_called()

    def test_document_url_is_downloaded_locally(self):
        url = "https://example.com/report.pdf"
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG), \
                patch.object(WebFetch, "_fetch_document",
                             return_value=ToolResult.success("local document")) as document, \
                patch.object(web_fetch_module.subprocess, "run") as mock_run:
            result = WebFetch().execute({"url": url})

        assert result.status == "success"
        assert result.result == "local document"
        document.assert_called_once_with(url)
        mock_run.assert_not_called()

    def test_document_url_that_is_a_page_uses_moli(self):
        url = "https://example.com/README.md"
        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG), \
                patch.object(WebFetch, "_fetch_document", return_value=None):
            result, mock_run = _execute(url=url, stdout="# README")

        assert result.status == "success"
        assert result.result == "Content:\n# README"
        mock_run.assert_called_once()

    def test_byte_truncation_uses_existing_markdown_limit(self):
        stdout = "a" * (web_fetch_module.DEFAULT_MAX_BYTES + 1000)
        result, _ = _execute(stdout=stdout)

        assert result.status == "success"
        assert "[Content truncated]" in result.result
        assert len(result.result.encode("utf-8")) <= web_fetch_module.DEFAULT_MAX_BYTES

    def test_line_truncation_uses_existing_markdown_limit(self):
        stdout = "\n".join(f"line {i}" for i in range(web_fetch_module.DEFAULT_MAX_LINES + 500))
        result, _ = _execute(stdout=stdout)

        assert result.status == "success"
        assert "[Content truncated]" in result.result
        assert result.result.count("\n") <= web_fetch_module.DEFAULT_MAX_LINES

    def test_multibyte_character_cut_at_limit_leaves_no_replacement(self):
        stdout = "a" + "中" * (web_fetch_module.DEFAULT_MAX_BYTES // 3 + 10)
        result, _ = _execute(stdout=stdout)

        assert result.status == "success"
        assert "[Content truncated]" in result.result
        assert "中" in result.result
        assert "\ufffd" not in result.result
        assert len(result.result.encode("utf-8")) <= web_fetch_module.DEFAULT_MAX_BYTES

    def test_missing_cli_reports_install_hint(self):
        result, _ = _execute(run_error=FileNotFoundError("moli"))

        assert result.status == "error"
        assert "moli" in result.result.lower()
        assert "not found" in result.result.lower()

    def test_timeout_reports_error_without_stderr(self):
        error = subprocess.TimeoutExpired(
            ["moli"], web_fetch_module.MOLI_TIMEOUT, output="partial", stderr="secret stderr token",
        )
        result, _ = _execute(run_error=error)

        assert result.status == "error"
        assert "timed out" in result.result
        assert "secret stderr token" not in result.result

    def test_oserror_reports_error(self):
        result, _ = _execute(run_error=OSError("permission denied"))

        assert result.status == "error"
        assert "Failed to run Moli CLI" in result.result
        assert "permission denied" in result.result

    def test_nonzero_exit_reports_only_reason(self):
        stderr = (
            f"Error: failed to fetch `{URL}`\n"
            "Reason: final main document returned HTTP status 404 at `http://x/404`\n"
            "secret stderr token\n"
        )
        result, _ = _execute(stderr=stderr, returncode=22)

        assert result.status == "error"
        assert result.result == (
            "Error: Moli fetch failed: "
            "final main document returned HTTP status 404 at `http://x/404`"
        )
        assert "secret stderr token" not in result.result

    def test_reason_line_is_capped_at_200_characters(self):
        result, _ = _execute(stderr="Reason: " + "x" * 250 + "\n", returncode=1)

        assert result.status == "error"
        assert result.result == f"Error: Moli fetch failed: {'x' * 200}"

    def test_nonzero_exit_without_reason_reports_exit_code(self):
        result, _ = _execute(stderr="Error: secret failure\nanother secret line\n", returncode=2)

        assert result.status == "error"
        assert result.result == "Error: Moli fetch failed with exit code 2"

    def test_empty_output_reports_error_without_stderr(self):
        result, _ = _execute(stdout="  \n\t ", stderr="secret stderr token")

        assert result.status == "error"
        assert "no content" in result.result
        assert "secret stderr token" not in result.result

    @pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell script")
    def test_real_subprocess_with_fake_moli_on_path(self, tmp_path, monkeypatch):
        script = tmp_path / "moli"
        script.write_text("#!/bin/sh\nprintf '# Rendered\\n\\nFrom fake moli.\\n'\n")
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")

        with patch.object(web_fetch_module, "conf", lambda: MOLI_CONFIG):
            result = WebFetch().execute({"url": URL})

        assert result.status == "success"
        assert result.result == "Content:\n# Rendered\n\nFrom fake moli."
