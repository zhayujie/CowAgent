"""
Send tool - Send files to the user
"""

import os
import shutil
from datetime import datetime
from typing import Dict, Any
from pathlib import Path

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.utils.credentials import DENIED_MESSAGE, is_credential_path
from common.log import logger
from common.utils import expand_path


class Send(BaseTool):
    """Tool for sending files to the user"""
    
    name: str = "send"
    description: str = "Send a LOCAL file (image, video, audio, document) to the user. Only for local file paths. Do NOT use this for URLs — URLs should be included directly in your text reply, the system will handle them automatically."
    
    params: dict = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Local file path to send. Must be an absolute path or relative to workspace. Do NOT pass URLs here."
            },
            "message": {
                "type": "string",
                "description": "Optional message to accompany the file"
            }
        },
        "required": ["path"]
    }
    
    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())
        
        # Supported file types
        self.image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg', '.ico'}
        self.video_extensions = {'.mp4', '.avi', '.mov', '.mkv', '.flv', '.wmv', '.webm', '.m4v'}
        self.audio_extensions = {'.mp3', '.wav', '.ogg', '.m4a', '.flac', '.aac', '.wma'}
        self.document_extensions = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.md'}
    
    def execute(self, args: Dict[str, Any]) -> ToolResult:
        """
        Execute file send operation
        
        :param args: Contains file path and optional message
        :return: File metadata for channel to send
        """
        path = (args.get("path") or "").strip()
        message = args.get("message", "")
        
        if not path:
            return ToolResult.fail("Error: path parameter is required")
        
        # Pass through remote URLs directly (no local file check): the client
        # renders the link inline, so no download is needed.
        if path.lower().startswith(("http://", "https://")):
            return self._build_url_result(path, message)
        
        # Resolve path
        absolute_path = self._resolve_path(path)

        # Same credential guard as the other file tools, checked before exists().
        if is_credential_path(absolute_path):
            return ToolResult.fail(DENIED_MESSAGE)

        # Check if file exists
        if not os.path.exists(absolute_path):
            return ToolResult.fail(f"Error: File not found: {path}")
        
        if not os.path.isfile(absolute_path):
            return ToolResult.fail(f"Error: Not a regular file: {path}")

        # Check if readable
        if not os.access(absolute_path, os.R_OK):
            return ToolResult.fail(f"Error: File is not readable: {path}")

        absolute_path = self._localize_outside_file(absolute_path)
        
        # Get file info
        file_ext = Path(absolute_path).suffix.lower()
        file_size = os.path.getsize(absolute_path)
        file_name = Path(path).name or Path(absolute_path).name
        
        # Determine file type
        if file_ext in self.image_extensions:
            file_type = "image"
            mime_type = self._get_image_mime_type(file_ext)
        elif file_ext in self.video_extensions:
            file_type = "video"
            mime_type = self._get_video_mime_type(file_ext)
        elif file_ext in self.audio_extensions:
            file_type = "audio"
            mime_type = self._get_audio_mime_type(file_ext)
        elif file_ext in self.document_extensions:
            file_type = "document"
            mime_type = self._get_document_mime_type(file_ext)
        else:
            file_type = "file"
            mime_type = "application/octet-stream"
        
        # Return file_to_send metadata
        result = {
            "type": "file_to_send",
            "file_type": file_type,
            "path": absolute_path,
            "file_name": file_name,
            "mime_type": mime_type,
            "size": file_size,
            "size_formatted": self._format_size(file_size),
            "message": message or f"正在发送 {file_name}"
        }

        try:
            from common.publish import get_publish_base_url, copy_send_file

            # Do nothing when publishing is off
            if get_publish_base_url():
                url = copy_send_file(absolute_path, self.cwd)
                if url:
                    result["url"] = url
        except Exception:
            pass

        return ToolResult.success(result)
    
    def _build_url_result(self, url: str, message: str) -> ToolResult:
        """Build a file_to_send result for a remote http(s) URL.

        The URL is passed through as both ``path`` and ``url`` so downstream
        channels render it inline without downloading it locally.
        """
        # Infer file type from the URL path extension (ignore query string).
        from urllib.parse import unquote, urlparse
        url_path = urlparse(url).path
        file_ext = Path(url_path).suffix.lower()
        # The path is percent-encoded; decode it so a name with spaces or
        # non-ASCII characters reaches the user as written, not as "%20".
        file_name = Path(unquote(url_path)).name or "file"

        if file_ext in self.image_extensions:
            file_type = "image"
            mime_type = self._get_image_mime_type(file_ext)
        elif file_ext in self.video_extensions:
            file_type = "video"
            mime_type = self._get_video_mime_type(file_ext)
        elif file_ext in self.audio_extensions:
            file_type = "audio"
            mime_type = self._get_audio_mime_type(file_ext)
        elif file_ext in self.document_extensions:
            file_type = "document"
            mime_type = self._get_document_mime_type(file_ext)
        else:
            # Default to image: most pass-through URLs are generated images.
            file_type = "image"
            mime_type = "image/jpeg"

        result = {
            "type": "file_to_send",
            "file_type": file_type,
            "path": url,
            "url": url,
            "file_name": file_name,
            "mime_type": mime_type,
            "message": message or f"正在发送 {file_name}",
        }
        return ToolResult.success(result)

    def _resolve_path(self, path: str) -> str:
        """Resolve path to absolute path"""
        path = expand_path(path)
        if os.path.isabs(path):
            return path
        return os.path.abspath(os.path.join(self.cwd, path))

    def _workspace_root(self) -> str:
        try:
            from common.state_dir import state_root_str
            return state_root_str()
        except Exception:
            return self.cwd

    def _localize_outside_file(self, absolute_path: str) -> str:
        """Copy a file outside the home dir and workspace (e.g. /tmp) into
        <workspace>/tmp/ and return the copy's path.

        Clients that fetch files by path (the web console) only serve the home
        dir and the workspace, and system temp dirs get purged, so the original
        path would leave a broken image now and in the history later.
        On failure the original path is returned unchanged.
        """
        try:
            real = os.path.realpath(absolute_path)
            workspace = os.path.realpath(self._workspace_root())
            for root in (os.path.realpath(os.path.expanduser("~")), workspace):
                try:
                    if os.path.commonpath([real, root]) == root:
                        return absolute_path
                except ValueError:
                    continue

            dst_dir = os.path.join(workspace, "tmp")
            os.makedirs(dst_dir, exist_ok=True)
            stem, ext = os.path.splitext(os.path.basename(real))
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            dst = os.path.join(dst_dir, f"{stem}_{stamp}{ext}")
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(dst_dir, f"{stem}_{stamp}_{n}{ext}")
                n += 1
            shutil.copy2(real, dst)
            return dst
        except Exception as e:
            logger.warning(f"[Send] failed to copy {absolute_path} into workspace: {e}")
            return absolute_path
    
    def _get_image_mime_type(self, ext: str) -> str:
        """Get MIME type for image"""
        mime_map = {
            '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
            '.png': 'image/png', '.gif': 'image/gif',
            '.webp': 'image/webp', '.bmp': 'image/bmp',
            '.svg': 'image/svg+xml', '.ico': 'image/x-icon'
        }
        return mime_map.get(ext, 'image/jpeg')
    
    def _get_video_mime_type(self, ext: str) -> str:
        """Get MIME type for video"""
        mime_map = {
            '.mp4': 'video/mp4', '.avi': 'video/x-msvideo',
            '.mov': 'video/quicktime', '.mkv': 'video/x-matroska',
            '.webm': 'video/webm', '.flv': 'video/x-flv'
        }
        return mime_map.get(ext, 'video/mp4')
    
    def _get_audio_mime_type(self, ext: str) -> str:
        """Get MIME type for audio"""
        mime_map = {
            '.mp3': 'audio/mpeg', '.wav': 'audio/wav',
            '.ogg': 'audio/ogg', '.m4a': 'audio/mp4',
            '.flac': 'audio/flac', '.aac': 'audio/aac'
        }
        return mime_map.get(ext, 'audio/mpeg')
    
    def _get_document_mime_type(self, ext: str) -> str:
        """Get MIME type for document"""
        mime_map = {
            '.pdf': 'application/pdf',
            '.doc': 'application/msword',
            '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            '.xls': 'application/vnd.ms-excel',
            '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            '.ppt': 'application/vnd.ms-powerpoint',
            '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
            '.txt': 'text/plain',
            '.md': 'text/markdown'
        }
        return mime_map.get(ext, 'application/octet-stream')
    
    def _format_size(self, size_bytes: int) -> str:
        """Format file size in human-readable format"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            # Compare the rounded value, so 1048575 bytes reads 1.0MB and not 1024.0KB
            if round(size_bytes, 1) < 1024.0:
                return f"{size_bytes:.1f}{unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f}TB"
