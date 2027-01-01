"""
Write tool - Write file content
Creates or overwrites files, automatically creates parent directories
"""

import os
from typing import Dict, Any

from agent.tools.base_tool import BaseTool, ToolResult
from common.atomic_write import write_bytes_atomic
from common.text_encoding import decode_text, encode_text, is_certain, missing_characters, needs_plain_utf8
from agent.tools.utils.credentials import is_credential_path
from agent.tools.utils.diff import (
    detect_line_ending,
    looks_like_line_numbered_block,
    normalize_to_lf,
    restore_line_endings,
)
from agent.tools.utils.file_state import note_write, staleness_warning
from agent.tools.utils.memory_path import feeds_memory_index, publish_knowledge_write
from agent.tools.utils.syntax_check import review as syntax_review
from common.utils import expand_path


class Write(BaseTool):
    """Tool for writing file content"""
    
    name: str = "write"
    description: str = "Write content to a file, overwriting the existing file if there is one at the path. Creates parent directories automatically. Prefer the edit tool for modifying an existing file - it only sends the text being changed. Only use write to create new files or for complete rewrites."
    
    params: dict = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path to the file to write (relative or absolute)"
            },
            "content": {
                "type": "string",
                "description": "Content to write to the file"
            }
        },
        "required": ["path", "content"]
    }
    
    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())
        self.memory_manager = self.config.get("memory_manager", None)
    
    def execute(self, args: Dict[str, Any]) -> ToolResult:
        """
        Execute file write operation
        
        :param args: Contains file path and content
        :return: Operation result
        """
        path = (args.get("path") or "").strip()
        content = args.get("content", "")
        
        if not path:
            return ToolResult.fail("Error: path parameter is required")

        # write replaces the whole file, so echoing read's numbered output here
        # would corrupt every line at once.
        if looks_like_line_numbered_block(content):
            return ToolResult.fail(
                f"Error: content looks like read tool output ('12|content'), not file "
                f"content. Those line-number prefixes are display only - strip them "
                f"before writing {path}."
            )
        
        try:
            # Resolve path (may raise PermissionError for protected locations)
            absolute_path = self._resolve_path(path)

            # Create parent directory (if needed)
            parent_dir = os.path.dirname(absolute_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            
            # Check before writing - our own write would reset the mtime.
            warning = staleness_warning(absolute_path)

            previous, encoding, raw_previous = None, 'utf-8', b''
            if os.path.isfile(absolute_path):
                try:
                    # Decoding the bytes leaves the file's own line endings in
                    # place for detect_line_ending() below.
                    with open(absolute_path, 'rb') as f:
                        raw_previous = f.read()
                    previous, encoding = decode_text(raw_previous)
                except (OSError, UnicodeDecodeError):
                    pass  # Not text, so there is no encoding to keep.
            if content.startswith('\ufeff') or needs_plain_utf8(absolute_path, content, encoding):
                # Content with its own byte order mark asks for UTF-8 with one.
                encoding, raw_previous = 'utf-8', b''
            elif not is_certain(raw_previous, encoding) and not content.isascii():
                return ToolResult.fail(
                    f"Error: the encoding of {path} is not certain ({encoding} or gbk), so it was left "
                    f"unchanged. Write it with a script that names the right encoding."
                )
            # The syntax check gets the LF text a text-mode read would give.
            blocking, syntax_warning = syntax_review(
                absolute_path, normalize_to_lf(previous) if previous is not None else None, content
            )
            if blocking:
                return ToolResult.fail(f"Error: {blocking}")

            # LF content keeps the file's own line endings, as edit does, or
            # gets the platform's when the file has none yet. Content that
            # already uses CRLF is written as given.
            if '\r\n' not in content:
                ending = os.linesep
                if previous and ('\n' in previous or '\r' in previous):
                    ending = detect_line_ending(previous)
                content = restore_line_endings(content, ending)
            # An existing file keeps its encoding and its byte order mark, as with
            # edit: Excel opens a CSV without the mark in the code page of the system.
            try:
                data = encode_text(content, encoding, raw_previous)
            except UnicodeEncodeError:
                return ToolResult.fail(
                    f"Error: {path} is saved in {encoding}, which has no "
                    f"{missing_characters(content, encoding)}. "
                    f"Nothing was written - replace this in content and retry, or begin "
                    f"content with U+FEFF to save the file as UTF-8."
                )
            write_bytes_atomic(absolute_path, data)
            note_write(absolute_path)
            
            # Get bytes written
            bytes_written = len(data)
            
            # Auto-sync to memory database if this is a memory file
            if self.memory_manager and feeds_memory_index(
                absolute_path, self.memory_manager, self.cwd
            ):
                try:
                    self.memory_manager.mark_dirty()
                    publish_knowledge_write(absolute_path, self.memory_manager)
                except Exception as exc:
                    syntax_warning = " ".join(filter(None, (syntax_warning, f"File saved, but memory index notification failed: {exc}")))
            
            result = {
                "message": f"Successfully wrote {bytes_written} bytes to {path}",
                "path": path,
                "bytes_written": bytes_written
            }
            if encoding != 'utf-8':
                result["encoding"] = encoding
            warnings = [w for w in (warning, syntax_warning) if w]
            if warnings:
                result["warning"] = " ".join(warnings)
            
            return ToolResult.success(result)
            
        except PermissionError as e:
            return ToolResult.fail(f"Error: {str(e) or f'Permission denied writing to {path}'}")
        except Exception as e:
            return ToolResult.fail(f"Error writing file: {str(e)}")
    
    def _resolve_path(self, path: str) -> str:
        """
        Resolve path to absolute path

        :param path: Relative or absolute path
        :return: Absolute path
        :raises PermissionError: if the path targets a protected location
        """
        # Expand ~ to user home directory
        path = expand_path(path)
        if os.path.isabs(path):
            absolute = path
        else:
            absolute = os.path.abspath(os.path.join(self.cwd, path))

        real = os.path.realpath(absolute)

        # Always block the credentials file, mirroring the bash tool's guard.
        # The suffix rule also covers non-home .cow/.env files; the shared guard
        # adds symlink resolution and the /proc environ aliases.
        if real.endswith(os.path.join(".cow", ".env")) or is_credential_path(absolute):
            raise PermissionError("writing to ~/.cow/.env is not allowed")

        # Optional workspace confinement. Off by default to preserve existing
        # behavior; enable via config.json tools.write.restrict_to_workspace.
        if self.config.get("restrict_to_workspace"):
            ws = os.path.realpath(self.cwd)
            if os.path.commonpath([ws, real]) != ws:
                raise PermissionError(
                    f"writing outside the workspace is not allowed: {path}"
                )

        return absolute
