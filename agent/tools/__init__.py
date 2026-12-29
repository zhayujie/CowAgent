# Import base tool
from agent.tools.base_tool import BaseTool
from agent.tools.tool_manager import ToolManager

# Import file operation tools
from agent.tools.read.read import Read
from agent.tools.write.write import Write
from agent.tools.edit.edit import Edit
from agent.tools.bash.bash import Bash
from agent.tools.python.python_tool import Python
from agent.tools.ls.ls import Ls
from agent.tools.send.send import Send
from agent.tools.search_files.search_files import SearchFiles

from agent.tools.current_time.current_time import TimeTool

# Import memory tools
from agent.tools.memory.memory_search import MemorySearchTool
from agent.tools.memory.memory_get import MemoryGetTool

# Import self-evolution tools
from agent.tools.evolution_undo.evolution_undo import EvolutionUndoTool
from agent.tools.agent_delegate.agent_delegate import AgentDelegateTool

# Import sub agent tools
from agent.tools.subagent.subagent import SubagentTool
from agent.tools.task.task import TaskTool
from agent.tools.task.request_approval import RequestApprovalTool

# Import tools with optional dependencies
_PIP_PACKAGES = {
    "dotenv": "python-dotenv>=1.0.0",
    "croniter": "croniter>=2.0.0",
}


def _install_hint(e: ImportError) -> str:
    """Build a pip command for the module that actually failed to import."""
    module = (getattr(e, "name", None) or "").split(".")[0]
    package = _PIP_PACKAGES.get(module)
    if package:
        # Quoted so the shell does not treat ">=" as a redirect.
        return f'pip install "{package}"'
    return "pip install -r requirements.txt"


def _import_optional_tools():
    """Import tools that have optional dependencies"""
    from common.log import logger
    tools = {}
    
    # EnvConfig Tool (requires python-dotenv)
    try:
        from agent.tools.env_config.env_config import EnvConfig
        tools['EnvConfig'] = EnvConfig
    except ImportError as e:
        logger.error(
            f"[Tools] EnvConfig tool not loaded - missing dependency: {e}\n"
            f"  To enable environment variable management, run:\n"
            f"    {_install_hint(e)}"
        )
    except Exception as e:
        logger.error(f"[Tools] EnvConfig tool failed to load: {e}")
    
    # Scheduler Tool (requires croniter)
    try:
        from agent.tools.scheduler.scheduler_tool import SchedulerTool
        tools['SchedulerTool'] = SchedulerTool
    except ImportError as e:
        logger.error(
            f"[Tools] Scheduler tool not loaded - missing dependency: {e}\n"
            f"  To enable scheduled tasks, run:\n"
            f"    {_install_hint(e)}"
        )
    except Exception as e:
        logger.error(f"[Tools] Scheduler tool failed to load: {e}")

    # WebSearch Tool (conditionally loaded based on API key availability at init time)
    try:
        from agent.tools.web_search.web_search import WebSearch
        tools['WebSearch'] = WebSearch
    except ImportError as e:
        logger.error(f"[Tools] WebSearch not loaded - missing dependency: {e}")
    except Exception as e:
        logger.error(f"[Tools] WebSearch failed to load: {e}")

    # WebFetch Tool
    try:
        from agent.tools.web_fetch.web_fetch import WebFetch
        tools['WebFetch'] = WebFetch
    except ImportError as e:
        logger.error(f"[Tools] WebFetch not loaded - missing dependency: {e}")
    except Exception as e:
        logger.error(f"[Tools] WebFetch failed to load: {e}")

    # ImageSearch Tool (offered once a DeepSeek, CowAgent or LinkAI API key is configured)
    try:
        from agent.tools.image_search.image_search import ImageSearch
        tools['ImageSearch'] = ImageSearch
    except ImportError as e:
        logger.error(f"[Tools] ImageSearch not loaded - missing dependency: {e}")
    except Exception as e:
        logger.error(f"[Tools] ImageSearch failed to load: {e}")

    # Vision Tool (conditionally loaded based on API key availability)
    try:
        from agent.tools.vision.vision import Vision
        tools['Vision'] = Vision
    except ImportError as e:
        logger.error(f"[Tools] Vision not loaded - missing dependency: {e}")
    except Exception as e:
        logger.error(f"[Tools] Vision failed to load: {e}")

    return tools

# Load optional tools
_optional_tools = _import_optional_tools()
EnvConfig = _optional_tools.get('EnvConfig')
SchedulerTool = _optional_tools.get('SchedulerTool')
WebSearch = _optional_tools.get('WebSearch')
WebFetch = _optional_tools.get('WebFetch')
ImageSearch = _optional_tools.get('ImageSearch')
Vision = _optional_tools.get('Vision')
GoogleSearch = _optional_tools.get('GoogleSearch')
FileSave = _optional_tools.get('FileSave')
Terminal = _optional_tools.get('Terminal')


# BrowserTool: playwright is soft-imported inside browser_service, so this
# import always succeeds even without playwright. Readiness (playwright pkg /
# system Chrome / downloaded Chromium) is checked at call time in BrowserTool.
def _import_browser_tool():
    from common.log import logger
    try:
        from agent.tools.browser.browser_tool import BrowserTool
        return BrowserTool
    except Exception as e:
        logger.error(f"[Tools] BrowserTool failed to load: {e}")
        return None

BrowserTool = _import_browser_tool()

# MCP Tools (no extra dependencies, loaded on demand)
def _import_mcp_tools():
    """导入 MCP 工具模块（无额外依赖，按需加载）"""
    from common.log import logger
    try:
        from agent.tools.mcp.mcp_tool import McpTool
        from agent.tools.mcp.mcp_client import McpClientRegistry
        return {'McpTool': McpTool, 'McpClientRegistry': McpClientRegistry}
    except Exception as e:
        logger.warning(f"[Tools] MCP tools not loaded: {e}")
        return {}

_mcp_tools = _import_mcp_tools()
McpTool = _mcp_tools.get('McpTool')
McpClientRegistry = _mcp_tools.get('McpClientRegistry')

from agent.tools.phone import (
    PhoneCalendar, PhoneContacts, PhoneDevice, PhoneHealth, PhoneLocation, PhoneOpen, PhonePhotos, PhoneShare,
    PhoneUi,
)
from agent.tools.computer import Computer
from agent.tools.ssh import SSH

# Export all tools (including optional ones that might be None)
__all__ = [
    'BaseTool',
    'ToolManager',
    'Read',
    'Write',
    'Edit',
    'Bash',
    'Python',
    'Ls',
    'Send',
    'SearchFiles',
    'MemorySearchTool',
    'MemoryGetTool',
    'EvolutionUndoTool',
    'SubagentTool',
    'TaskTool',
    'RequestApprovalTool',
    'AgentDelegateTool',
    'EnvConfig',
    'SchedulerTool',
    'WebSearch',
    'WebFetch',
    'ImageSearch',
    'Vision',
    'BrowserTool',
    'McpTool',
    'TimeTool',
    'PhoneOpen',
    'PhoneLocation',
    'PhoneCalendar',
    'PhoneContacts',
    'PhonePhotos',
    'PhoneShare',
    'PhoneDevice',
    'PhoneHealth',
    'PhoneUi',
    'Computer',
    'SSH',
]

"""
Tools module for Agent.
"""
