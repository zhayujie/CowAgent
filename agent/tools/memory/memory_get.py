"""
Memory get tool

Allows agents to read specific sections from memory files
"""

import os

from agent.tools.base_tool import BaseTool
from agent.tools.utils.credentials import DENIED_MESSAGE, is_credential_path


def _split_lines(content: str) -> list:
    """Split into lines, dropping the empty element after a trailing newline.

    Without this a file ending in "\n" reports one line too many and includes a
    phantom blank line at the end. Matches the read tool's split_lines helper.
    """
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


class MemoryGetTool(BaseTool):
    """Tool for reading memory file contents"""
    
    name: str = "memory_get"
    description: str = (
        "Read specific content from memory files. "
        "Use this to get full context from a memory file or specific line range."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Relative path to the memory file (e.g. 'MEMORY.md', 'memory/2026-01-01.md')"
            },
            "start_line": {
                "type": "integer",
                "description": "Starting line number (optional, default: 1)",
                "default": 1
            },
            "num_lines": {
                "type": "integer",
                "description": "Number of lines to read (optional, reads all if not specified)"
            }
        },
        "required": ["path"]
    }
    
    def __init__(self, memory_manager):
        """
        Initialize memory get tool
        
        Args:
            memory_manager: MemoryManager instance
        """
        super().__init__()
        self.memory_manager = memory_manager

        from config import conf
        if conf().get("knowledge", True):
            self.description = (
                "Read specific content from memory or knowledge files. "
                "Use this to get full context from a memory file, knowledge page, or specific line range."
            )
            self.params = {**self.params}
            self.params["properties"] = {**self.params["properties"]}
            self.params["properties"]["path"] = {
                "type": "string",
                "description": "Relative path to the memory or knowledge file (e.g. 'MEMORY.md', 'memory/2026-01-01.md', 'knowledge/concepts/moe.md')"
            }
    
    def execute(self, args: dict):
        """
        Execute memory file read
        
        Args:
            args: Dictionary with path, start_line, num_lines
            
        Returns:
            ToolResult with file content
        """
        from agent.tools.base_tool import ToolResult
        
        path = args.get("path")
        start_line = args.get("start_line", 1)
        num_lines = args.get("num_lines")
        
        if not path:
            return ToolResult.fail("Error: path parameter is required")
        if num_lines is not None and num_lines <= 0:
            return ToolResult.fail(f"Error: num_lines must be a positive number of lines (got {num_lines})")
        
        try:
            workspace_dir = self.memory_manager.config.get_workspace()
            
            # Auto-prepend memory/ if not present and not absolute path
            # Exceptions: MEMORY.md in root, knowledge/ files at workspace root.
            # On Windows the model may send 'memory\\x.md' or 'C:\\...';
            # ntpath.isabs('/x') is False, so a leading '/' is checked too.
            norm_path = path.replace('\\', '/')
            if (
                not norm_path.startswith('memory/')
                and not norm_path.startswith('knowledge/')
                and not norm_path.startswith('/')
                and not os.path.isabs(path)
                and norm_path != 'MEMORY.md'
            ):
                norm_path = f'memory/{norm_path}'
            path = norm_path
            
            # Roots this path may legitimately resolve under. A "knowledge/"
            # path goes through state_dir, which sends an Agent with no private
            # copy of its own to the shared root — the same fallback sync()
            # indexes through. Resolving it under the workspace alone means the
            # "knowledge/..." key memory_search just returned cannot be opened
            # here, which is how such an Agent used to lose every knowledge
            # page it had just been told about (#3175 follow-up).
            allowed_roots = [workspace_dir]
            knowledge_root = None
            if path.startswith('knowledge/'):
                from common import state_dir
                knowledge_root = state_dir.knowledge_dir(base=workspace_dir)
                file_path = (knowledge_root / path[len('knowledge/'):]).resolve()
                allowed_roots.append(knowledge_root)
            else:
                file_path = (workspace_dir / path).resolve()

            # Use os.path.realpath + os.sep for cross-platform path validation.
            # str(Path).startswith(str + '/') fails on Windows where Path uses
            # backslashes — see MemoryService._resolve_path for the same pattern.
            # Traversal out of a root ("knowledge/../../etc/passwd") still fails
            # here, because the check runs on the resolved path.
            def _contained(real_path: str, root) -> bool:
                real_root = os.path.realpath(str(root))
                return real_path == real_root or real_path.startswith(real_root + os.sep)

            real_file = os.path.realpath(str(file_path))
            if not any(_contained(real_file, root) for root in allowed_roots):
                return ToolResult.fail("Error: Access denied: path outside workspace")
            
            scope = getattr(self, "allowed_memory_scope", None)
            if scope:
                if knowledge_root is not None:
                    from config import conf
                    allowed = conf().get("knowledge", True) and _contained(real_file, knowledge_root)
                else:
                    scoped_root = workspace_dir / "memory" / "users" / scope
                    allowed = _contained(real_file, scoped_root)
                if not allowed:
                    return ToolResult.fail("Error: Access denied: memory outside current conversation scope")

            from agent.memory.feishu_identity import memory_path_denial
            denial = memory_path_denial(self, file_path)
            if denial:
                return ToolResult.fail(f"Error: Access denied: {denial}")
            if is_credential_path(str(file_path)):
                return ToolResult.fail(DENIED_MESSAGE)

            if not file_path.exists():
                return ToolResult.fail(f"Error: File not found: {path}")

            if not file_path.is_file():
                return ToolResult.fail(f"Error: {path} is not a regular file")
            
            # utf-8-sig: match the read tool so a Windows BOM is not part
            # of the first line and does not hide a leading heading marker.
            content = file_path.read_text(encoding='utf-8-sig')
            lines = _split_lines(content)
            
            # Handle line range
            if start_line < 1:
                start_line = 1
            
            start_idx = start_line - 1
            
            if num_lines:
                end_idx = start_idx + num_lines
                selected_lines = lines[start_idx:end_idx]
            else:
                selected_lines = lines[start_idx:]
            
            result = '\n'.join(selected_lines)
            
            # Add metadata
            total_lines = len(lines)
            shown_lines = len(selected_lines)
            if shown_lines:
                line_span = f"{start_line}-{start_line + shown_lines - 1}"
            else:
                line_span = "none"

            output = [
                f"File: {path}",
                f"Lines: {line_span} (total: {total_lines})",
                "",
                result
            ]
            
            return ToolResult.success('\n'.join(output))
            
        except Exception as e:
            return ToolResult.fail(f"Error reading memory file: {str(e)}")
