import importlib
import importlib.util
import threading
from pathlib import Path
from typing import Dict, Optional
from agent.tools.base_tool import BaseTool
from agent.tools.phone.base import PhoneTool
from common.deployment import is_mobile
from common.log import logger
from config import conf

# Tools that need a shell or a local browser, neither of which the mobile app
# can provide.
_MOBILE_UNAVAILABLE_TOOLS = frozenset({"bash", "browser"})
# Runs code in the kernel's own process, standing in for the shell the mobile
# app lacks; everywhere else bash does the same in a process of its own.
_MOBILE_ONLY_TOOLS = frozenset({"python"})


def _available_here(tool_name: str, cls: type) -> bool:
    if is_mobile():
        return tool_name not in _MOBILE_UNAVAILABLE_TOOLS
    # The mobile app carries these out on its phone; nothing else can.
    return not issubclass(cls, PhoneTool) and tool_name not in _MOBILE_ONLY_TOOLS


def _normalize_mcp_configs(raw) -> list:
    """
    Convert MCP server config to internal list format.
    Supports:
      - list format (mcp_servers):  [{"name": "x", "type": "stdio", ...}]
      - dict format (mcpServers):   {"x": {"command": "npx", ...}}
    """
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        result = []
        for name, cfg in raw.items():
            entry = {"name": name, **cfg}
            if "type" not in entry:
                entry["type"] = "sse" if "url" in entry else "stdio"
            result.append(entry)
        return result
    return []


def tool_allowlist(agent) -> Optional[frozenset]:
    """The tool names ``agent`` is limited to, or None. ``agent`` may be an
    Agent or the stream executor wrapping one."""
    for owner in (agent, getattr(agent, "agent", None)):
        allowlist = getattr(owner, "tool_allowlist", None)
        if isinstance(allowlist, (set, frozenset, list, tuple)):
            return frozenset(allowlist)
    return None


class ToolManager:
    """
    Tool manager for managing tools.

    One instance per Agent workspace. Not a plain singleton: the instance
    caches booted MCP subprocesses so that per-session agent init does not
    re-fork them, and each workspace has its own ``mcp.json``. A single
    process-wide instance would let the first Agent to start decide which MCP
    servers exist, hand its tools (and their credentials) to every other
    Agent, and leave their own servers permanently unloaded.
    """
    _instances: Dict[str, "ToolManager"] = {}
    _instances_lock = threading.Lock()

    def __new__(cls):
        from common.state_dir import real_state_root

        key = real_state_root()
        instance = cls._instances.get(key)
        if instance is not None:
            return instance
        with cls._instances_lock:
            instance = cls._instances.get(key)
            if instance is None:
                instance = super(ToolManager, cls).__new__(cls)
                instance.workspace_root = key
                instance.tool_classes = {}  # Store tool classes instead of instances
                instance._initialized = False
                cls._instances[key] = instance
            return instance

    @classmethod
    def instances(cls) -> list:
        """Every ToolManager built so far, for process-wide operations."""
        with cls._instances_lock:
            return list(cls._instances.values())

    @classmethod
    def reset_instances(cls) -> None:
        """Drop every cached instance. For tests."""
        with cls._instances_lock:
            cls._instances.clear()

    def __init__(self):
        # Runs on every ToolManager() call, including the ones that get a
        # cached instance back, so every field is guarded.
        if not hasattr(self, 'tool_classes'):
            self.tool_classes = {}  # Dictionary to store tool classes
        if not hasattr(self, '_mcp_registry'):
            self._mcp_registry = None  # Lazy init: only created when MCP servers are configured
        if not hasattr(self, '_mcp_tool_instances'):
            self._mcp_tool_instances: dict = {}  # tool_name -> McpTool instance
        if not hasattr(self, '_mcp_clients'):
            # server_name -> McpClient attached by this ToolManager instance,
            # isolating teardown when multiple Agents reuse the same server name.
            self._mcp_clients: dict = {}
        if not hasattr(self, '_mcp_lock'):
            # Guards _mcp_loaded check-then-set so concurrent callers
            # don't trigger duplicate background loaders.
            self._mcp_lock = threading.Lock()
        if not hasattr(self, '_mcp_loaded'):
            # Idempotency flag. Flipped to True the moment the first loader
            # is dispatched (synchronously, inside _mcp_lock). Subsequent
            # _load_mcp_tools() calls become no-ops, so per-session agent
            # initialization never re-forks MCP subprocesses.
            self._mcp_loaded = False
        if not hasattr(self, '_mcp_status'):
            # server_name -> "pending" / "ready" / "failed"
            # Useful for UI / introspection while async loading is in progress.
            self._mcp_status: dict = {}
        if not hasattr(self, '_mcp_signature'):
            # (mtime, sha256) of mcp.json the last time we loaded.
            # Used by refresh_mcp_if_changed() to skip re-parsing when nothing changed.
            self._mcp_signature: tuple = (None, None, 0)
        if not hasattr(self, '_mcp_active_configs'):
            # server_name -> normalized config dict, for diff-based reload.
            self._mcp_active_configs: dict = {}
        if not hasattr(self, '_mcp_tool_vectors'):
            # mcp_tool_name -> embedding vector, used by on-demand tool
            # retrieval. Populated lazily on first retrieval so users who
            # never enable the feature pay zero embedding cost.
            self._mcp_tool_vectors: dict = {}
        if not hasattr(self, '_mcp_vector_lock'):
            # Guards incremental index builds so concurrent turns don't
            # double-embed the same newly-loaded MCP tools.
            self._mcp_vector_lock = threading.Lock()
        if not hasattr(self, '_embedding_provider_initialized'):
            # The embedding provider is created once, lazily, and reused for
            # both tool-index and per-query embeddings. None means keyword-only
            # mode (no provider configured) — retrieval then falls back to full
            # injection at the caller.
            self._embedding_provider_initialized = False
            self._embedding_provider = None

    def load_tools(self, tools_dir: str = "", config_dict=None):
        """
        Load tools from both directory and configuration.

        :param tools_dir: Directory to scan for tool modules
        """
        if tools_dir:
            self._load_tools_from_directory(tools_dir)
            self._configure_tools_from_config()
        else:
            self._load_tools_from_init()
            self._configure_tools_from_config(config_dict)

        self._load_mcp_tools()

    def _load_tools_from_init(self) -> bool:
        """
        Load tool classes from tools.__init__.__all__

        :return: True if tools were loaded, False otherwise
        """
        try:
            # Try to import the tools package
            tools_package = importlib.import_module("agent.tools")

            # Check if __all__ is defined
            if hasattr(tools_package, "__all__"):
                tool_classes = tools_package.__all__

                # Import each tool class directly from the tools package
                for class_name in tool_classes:
                    try:
                        # Skip base classes
                        if class_name in ["BaseTool", "ToolManager"]:
                            continue

                        # Get the class directly from the tools package
                        if hasattr(tools_package, class_name):
                            cls = getattr(tools_package, class_name)

                            if (
                                    isinstance(cls, type)
                                    and issubclass(cls, BaseTool)
                                    and cls != BaseTool
                            ):
                                try:
                                    # Skip tools that need special initialization
                                    if class_name in ["MemorySearchTool", "MemoryGetTool"]:
                                        logger.debug(f"Skipped tool {class_name} (requires memory_manager)")
                                        continue
                                    # McpTool instances are registered dynamically via _load_mcp_tools()
                                    if class_name == "McpTool":
                                        logger.debug(f"Skipped tool {class_name} (registered dynamically via mcp_servers config)")
                                        continue
                                    
                                    # Create a temporary instance to get the name
                                    temp_instance = cls()
                                    tool_name = temp_instance.name
                                    if not _available_here(tool_name, cls):
                                        logger.debug(f"Skipped tool {tool_name} (unavailable in this deployment)")
                                        continue
                                    # Store the class, not the instance
                                    self.tool_classes[tool_name] = cls
                                    logger.debug(f"Loaded tool: {tool_name} from class {class_name}")
                                except ImportError as e:
                                    # Handle missing dependencies with helpful messages
                                    error_msg = str(e)
                                    if "markdownify" in error_msg:
                                        logger.warning(
                                            f"[ToolManager] {cls.__name__} not loaded - missing markdownify.\n"
                                            f"  Install with: pip install markdownify"
                                        )
                                    else:
                                        logger.warning(f"[ToolManager] {cls.__name__} not loaded due to missing dependency: {error_msg}")
                                except Exception as e:
                                    logger.error(f"Error initializing tool class {cls.__name__}: {e}")
                    except Exception as e:
                        logger.error(f"Error importing class {class_name}: {e}")

                return len(self.tool_classes) > 0
            return False
        except ImportError:
            logger.warning("Could not import agent.tools package")
            return False
        except Exception as e:
            logger.error(f"Error loading tools from __init__.__all__: {e}")
            return False

    def _load_tools_from_directory(self, tools_dir: str):
        """Dynamically load tool classes from directory"""
        tools_path = Path(tools_dir)

        # Traverse all .py files
        for py_file in tools_path.rglob("*.py"):
            # Skip initialization files and base tool files
            if py_file.name in ["__init__.py", "base_tool.py", "tool_manager.py"]:
                continue

            # Get module name
            module_name = py_file.stem

            try:
                # Load module directly from file
                spec = importlib.util.spec_from_file_location(module_name, py_file)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    # Find tool classes in the module
                    for attr_name in dir(module):
                        cls = getattr(module, attr_name)
                        if (
                                isinstance(cls, type)
                                and issubclass(cls, BaseTool)
                                and cls != BaseTool
                        ):
                            try:
                                # Skip memory tools (they need special initialization with memory_manager)
                                if attr_name in ["MemorySearchTool", "MemoryGetTool"]:
                                    logger.debug(f"Skipped tool {attr_name} (requires memory_manager)")
                                    continue
                                
                                # Create a temporary instance to get the name
                                temp_instance = cls()
                                tool_name = temp_instance.name
                                if not _available_here(tool_name, cls):
                                    continue
                                # Store the class, not the instance
                                self.tool_classes[tool_name] = cls
                            except ImportError as e:
                                # Handle missing dependencies with helpful messages
                                error_msg = str(e)
                                if "markdownify" in error_msg:
                                    logger.warning(
                                        f"[ToolManager] {cls.__name__} not loaded - missing markdownify.\n"
                                        f"  Install with: pip install markdownify"
                                    )
                                else:
                                    logger.warning(f"[ToolManager] {cls.__name__} not loaded due to missing dependency: {error_msg}")
                            except Exception as e:
                                logger.error(f"Error initializing tool class {cls.__name__}: {e}")
            except Exception as e:
                print(f"Error importing module {py_file}: {e}")

    def _configure_tools_from_config(self, config_dict=None):
        """Configure tool classes based on configuration file"""
        try:
            # Get tools configuration
            tools_config = config_dict or conf().get("tools", {})

            # Record tools that are configured but not loaded
            missing_tools = []

            # Store configurations for later use when instantiating
            self.tool_configs = tools_config

            # Check which configured tools are missing
            for tool_name in tools_config:
                if tool_name not in self.tool_classes:
                    missing_tools.append(tool_name)

            # If there are missing tools, record warnings
            if missing_tools:
                for tool_name in missing_tools:
                    if tool_name == "google_search":
                        logger.warning(
                            "[ToolManager] Google Search tool is configured but may need API key.\n"
                            "  Get API key from: https://serper.dev\n"
                            "  Configure in config.json: tools.google_search.api_key"
                        )
                    else:
                        logger.warning(f"[ToolManager] Tool '{tool_name}' is configured but could not be loaded.")

        except Exception as e:
            logger.error(f"Error configuring tools from config: {e}")

    def _mcp_json_path(self) -> str:
        # Anchored to the workspace this instance was built for, not to the
        # ambient identity: the MCP loader and refresh run on background
        # threads that carry no identity and would otherwise read the default
        # Agent's mcp.json.
        from common.state_dir import mcp_config_file
        return str(mcp_config_file(base=self.workspace_root))

    def _read_mcp_json_signature(self):
        """
        Return (mtime, sha256_of_bytes, plugin_revision) for ~/cow/mcp.json
        without parsing. The file fields are None if it doesn't exist or is
        unreadable; the revision changes when plugins add or drop MCP servers.
        Cheap enough (one stat + one small read) to call on every agent init.
        """
        import os
        import hashlib
        from agent import plugin

        path = self._mcp_json_path()
        revision = plugin.mcp_revision()
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return (None, None, revision)
        try:
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return (mtime, None, revision)
        return (mtime, digest, revision)

    def _load_mcp_configs(self, strict: bool = False) -> list:
        """
        Load MCP server configs with priority:
          1. ~/cow/mcp.json  (supports both mcpServers and mcp_servers keys)
          2. config.json mcp_servers field (fallback)

        ``strict`` is for the reconcile path: there, an unreadable or
        unparseable mcp.json must raise instead of falling back, because the
        fallback reads as "this file declares no servers" and would shut down
        every running server over a half-written file.
        """
        import os
        import json as _json

        mcp_json_path = self._mcp_json_path()

        if os.path.exists(mcp_json_path):
            try:
                with open(mcp_json_path, "r", encoding="utf-8-sig") as f:
                    text = f.read()
                # Must match service.load_servers: a blank file counts as absent.
                if text.strip():
                    data = _json.loads(text)
                    # An empty {"mcpServers": {}} means no servers, not a server
                    # named "mcpServers".
                    raw = data.get("mcpServers")
                    if raw is None:
                        raw = data.get("mcp_servers", data)
                    # DEBUG: with N agents this fires N times for the same shared
                    # mcp.json; the real boot is logged once at INFO further below.
                    logger.debug(f"[ToolManager] Loading MCP config from {mcp_json_path}")
                    from agent.tools.mcp.service import mcp_is_disabled
                    return self._with_plugin_mcp(
                        [cfg for cfg in _normalize_mcp_configs(raw) if not mcp_is_disabled(cfg)]
                    )
            except Exception as e:
                if strict:
                    raise
                logger.warning(f"[ToolManager] Failed to read {mcp_json_path}: {e}, falling back to config.json")

        raw = conf().get("mcp_servers", [])
        from agent.tools.mcp.service import mcp_is_disabled
        return self._with_plugin_mcp(
            [cfg for cfg in _normalize_mcp_configs(raw) if not mcp_is_disabled(cfg)]
        )

    @staticmethod
    def _with_plugin_mcp(configs: list) -> list:
        """Append MCP servers shipped by enabled plugins; the user's own
        servers keep their names."""
        from agent import plugin

        extra = plugin.mcp_servers()
        if not extra:
            return configs
        names = {cfg.get("name") for cfg in configs}
        return configs + [cfg for cfg in extra if cfg.get("name") not in names]

    def _load_mcp_tools(self):
        """
        Trigger MCP tool loading in a background thread (idempotent).

        Returns immediately. Booting MCP servers (npx, uvx, etc.) takes
        seconds to tens of seconds on first run, which would otherwise
        block agent initialization and the user's first message.
        Built-in tools work fine without MCP, so we let the agent serve
        traffic right away and let MCP servers come online in the
        background. Per-session agents read a snapshot of whatever is
        ready at construction time and gracefully ignore the rest.
        """
        with self._mcp_lock:
            if self._mcp_loaded:
                return
            mcp_servers_config = self._load_mcp_configs()
            # Snapshot the signature now so future refresh_mcp_if_changed()
            # calls can short-circuit when nothing has changed on disk.
            self._mcp_signature = self._read_mcp_json_signature()
            self._mcp_active_configs = {
                cfg.get("name", "<unnamed>"): cfg for cfg in mcp_servers_config
            }
            if not mcp_servers_config:
                # Mark as loaded even when there is nothing to load,
                # so we don't re-read the config file on every call.
                self._mcp_loaded = True
                return

            # Mark pending immediately so list_mcp_status() callers see
            # the in-progress state instead of an empty dict.
            for cfg in mcp_servers_config:
                name = cfg.get("name", "<unnamed>")
                self._mcp_status[name] = "pending"

            self._mcp_loaded = True
            threading.Thread(
                target=self._load_mcp_tools_async,
                args=(mcp_servers_config,),
                daemon=True,
                name="mcp-loader",
            ).start()
            # DEBUG: fires once per agent; with many agents sharing one mcp.json
            # this is just noise. The actual server boot is logged at INFO.
            logger.debug(
                f"[ToolManager] MCP loading started in background "
                f"({len(mcp_servers_config)} server(s) configured)"
            )

    def refresh_mcp_if_changed(self):
        """
        Cheap check whether ~/cow/mcp.json has changed since last load.
        If it has, do a diff-based reload: start newly added servers,
        shut down removed ones, and restart any whose config was edited.
        Untouched servers are left running.

        Designed to be called on every agent creation. The fast path is
        a single os.stat() — completely free when nothing has changed.
        """
        with self._mcp_lock:
            new_sig = self._read_mcp_json_signature()
            if new_sig == self._mcp_signature:
                return  # no-op fast path

            try:
                new_configs = self._load_mcp_configs(strict=True)
            except Exception as e:
                logger.warning(f"[ToolManager] MCP reload — failed to parse config: {e}")
                return

            new_by_name = {
                cfg.get("name", "<unnamed>"): cfg for cfg in new_configs
            }
            old_by_name = self._mcp_active_configs

            added = [n for n in new_by_name if n not in old_by_name]
            removed = [n for n in old_by_name if n not in new_by_name]
            changed = [
                n for n in new_by_name
                if n in old_by_name and new_by_name[n] != old_by_name[n]
            ]

            if not (added or removed or changed):
                # Signature drifted but content is logically identical
                # (e.g. user re-saved the file without edits). Just sync.
                self._mcp_signature = new_sig
                return

            logger.info(
                f"[ToolManager] mcp.json changed — "
                f"adding={added}, removing={removed}, restarting={changed}"
            )

            # Tear down removed + changed servers (changed ones get restarted below)
            for name in removed + changed:
                self._teardown_mcp_server(name)

            # Spin up newly added + changed servers in the background
            to_start = [new_by_name[n] for n in added + changed]
            if to_start:
                for cfg in to_start:
                    self._mcp_status[cfg.get("name", "<unnamed>")] = "pending"
                threading.Thread(
                    target=self._load_mcp_tools_async,
                    args=(to_start,),
                    daemon=True,
                    name="mcp-loader-reload",
                ).start()

            self._mcp_active_configs = new_by_name
            self._mcp_signature = new_sig

    def _client_referenced_by_other_manager(self, client) -> bool:
        for other in self.instances():
            if other is self:
                continue
            other_clients = other.__dict__.get("_mcp_clients")
            if isinstance(other_clients, dict) and any(
                v is client for v in other_clients.values()
            ):
                return True
            other_tools = other.__dict__.get("_mcp_tool_instances")
            if isinstance(other_tools, dict) and any(
                getattr(t, "client", None) is client for t in other_tools.values()
            ):
                return True
        return False

    def _teardown_mcp_server(self, server_name: str):
        """Shut down one MCP server and drop its tools from the registry."""
        if self._mcp_registry is None:
            return
        manager_clients = self.__dict__.get("_mcp_clients")
        client = manager_clients.pop(server_name, None) if isinstance(manager_clients, dict) else None
        # Drop tools that belonged to this server on this manager first, so
        # shared-reference checks below do not count this manager's retired tools.
        retired = []
        for tool_name in list(self._mcp_tool_instances.keys()):
            tool = self._mcp_tool_instances.get(tool_name)
            if tool is not None and getattr(tool, "server_name", None) == server_name:
                if client is None:
                    client = getattr(tool, "client", None)
                self._mcp_tool_instances.pop(tool_name, None)
                retired.append(tool_name)
        if client is None:
            with self._mcp_registry._registry_lock:
                candidate = self._mcp_registry._clients.get(server_name)
            if candidate is not None and not self._client_referenced_by_other_manager(candidate):
                client = candidate
        # ...and their description vectors, since _ensure_mcp_tool_vectors only fills
        # missing names and a reused name would keep a stale embedding.
        if retired:
            with self._mcp_vector_lock:
                for tool_name in retired:
                    self._mcp_tool_vectors.pop(tool_name, None)
        self._mcp_status.pop(server_name, None)
        if client is not None:
            if not self._client_referenced_by_other_manager(client):
                with self._mcp_registry._registry_lock:
                    if self._mcp_registry._clients.get(server_name) is client:
                        self._mcp_registry._clients.pop(server_name, None)
                        for other in self.instances():
                            if other is self:
                                continue
                            other_clients = other.__dict__.get("_mcp_clients")
                            if isinstance(other_clients, dict) and server_name in other_clients:
                                self._mcp_registry._clients[server_name] = other_clients[server_name]
                                break
                # Drop matching pool entries so a later reload re-boots a
                # fresh subprocess rather than handing out the one we're stopping.
                try:
                    pool = self._mcp_registry._shared_pool
                    with self._mcp_registry._shared_pool_lock:
                        for k in [k for k, v in pool.items() if v is client]:
                            pool.pop(k, None)
                except Exception:
                    pass
                try:
                    client.shutdown()
                except Exception as e:
                    logger.warning(f"[MCP] Error shutting down '{server_name}': {e}")

    def _load_mcp_tools_async(self, mcp_servers_config):
        """
        Background worker: bring up each MCP server one-by-one and
        publish ready tools to _mcp_tool_instances as they come online.

        Server failures are isolated — one bad server cannot block
        the others, and never raises out of the worker thread.
        """
        try:
            from agent.tools.mcp.mcp_client import McpClient, McpClientRegistry, set_reload_callback
            from agent.tools.mcp.mcp_tool import McpTool

            registry = McpClientRegistry()
            self._mcp_registry = registry
            # Let the OAuth web callback bring a server online once authorized.
            set_reload_callback(self.reload_mcp_server)

            mcp_json_path = self._mcp_json_path()

            booted_any = False
            for cfg in mcp_servers_config:
                server_name = cfg.get("name", "<unnamed>")
                try:
                    # Reuse a subprocess already booted from the *same* mcp.json
                    # with the *same* config, so several Agents sharing one
                    # mcp.json don't each fork their own copy of every server.
                    # Booting is serialized per key, so concurrent loader threads
                    # racing on the same server end up sharing one subprocess.
                    share_key = registry.shared_key(mcp_json_path, server_name, cfg)
                    boot_result = {}

                    def _boot():
                        c = McpClient(cfg)
                        if not c.initialize():
                            boot_result["needs_auth"] = getattr(c, "needs_auth", False)
                            return None
                        # Finish discovery before the pool exposes this client
                        # to another Agent. Only the creator can safely close it.
                        try:
                            boot_result["tools"] = c.list_tools(raise_on_error=True)
                        except Exception:
                            c.shutdown()
                            raise
                        return c

                    client, reused = registry.get_or_boot_shared(share_key, _boot)
                    if client is None:
                        if boot_result.get("needs_auth"):
                            self._mcp_status[server_name] = "needs_auth"
                            logger.info(
                                f"[MCP] Server '{server_name}' needs authorization — "
                                f"waiting for the user to complete the OAuth flow"
                            )
                        else:
                            self._mcp_status[server_name] = "failed"
                            logger.warning(
                                f"[MCP] Server '{server_name}' failed to initialize — skipping"
                            )
                        continue

                    tool_schemas = client.list_tools(raise_on_error=True) if reused else boot_result["tools"]
                    added = []
                    for schema in tool_schemas:
                        tool_name = schema.get("name", "")
                        if not tool_name:
                            continue
                        mcp_tool = McpTool(
                            client, schema, server_name,
                            name_prefix=cfg.get("tool_name_prefix", ""),
                        )
                        # Atomic dict assignment is GIL-safe; readers iterate
                        # over a list() snapshot to avoid concurrent mutation.
                        self._mcp_tool_instances[mcp_tool.name] = mcp_tool
                        added.append(mcp_tool.name)

                    # Record this manager's own client mapping and register into
                    # the shared registry only after its tools are visible, so
                    # callers never see a half-loaded server.
                    self.__dict__.setdefault("_mcp_clients", {})[server_name] = client
                    with registry._registry_lock:
                        registry._clients[server_name] = client
                    self._mcp_status[server_name] = "ready"
                    if reused:
                        # A shared subprocess this Agent attached to; log quietly
                        # so N Agents sharing one mcp.json don't repeat the line.
                        logger.debug(
                            f"[MCP] Server '{server_name}' reused — "
                            f"{len(added)} tool(s) attached"
                        )
                    else:
                        booted_any = True
                        logger.info(
                            f"[MCP] Server '{server_name}' ready — "
                            f"{len(added)} tool(s): {added}"
                        )
                except Exception as e:
                    self._mcp_status[server_name] = "failed"
                    logger.warning(f"[MCP] Server '{server_name}' load failed: {e}")

            ready = sum(1 for s in self._mcp_status.values() if s == "ready")
            total = len(self._mcp_status)
            # Only surface the summary at INFO when this loader actually booted a
            # server. When every server was reused from the shared pool (the
            # common case for the 2nd..Nth agent sharing one mcp.json) keep it at
            # DEBUG to avoid N identical "loading complete" lines.
            _complete_log = logger.info if booted_any else logger.debug
            _complete_log(
                f"[ToolManager] MCP loading complete: "
                f"{ready}/{total} server(s) ready, "
                f"{len(self._mcp_tool_instances)} tool(s) available"
            )
        except Exception as e:
            logger.warning(f"[ToolManager] MCP background loader crashed: {e}")

    def reload_mcp_server(self, server_name: str) -> None:
        """Re-initialize a single MCP server (e.g. after OAuth authorization).

        Tears down any existing client for the server and starts it again in
        the background, so a freshly-stored access token is picked up and the
        server's tools become available on the next message.
        """
        with self._mcp_lock:
            cfg = self._mcp_active_configs.get(server_name)
        if not cfg:
            logger.warning(f"[MCP] reload requested for unknown server '{server_name}'")
            return
        logger.info(f"[MCP] Reloading server '{server_name}' after authorization")
        self._teardown_mcp_server(server_name)
        self._mcp_status[server_name] = "pending"
        threading.Thread(
            target=self._load_mcp_tools_async,
            args=([cfg],),
            daemon=True,
            name=f"mcp-reload-{server_name}",
        ).start()

    def list_mcp_status(self) -> dict:
        """Return {server_name: status} snapshot for UI / debugging."""
        return dict(self._mcp_status)

    def sync_mcp_into_agent(self, agent) -> tuple:
        """
        Reconcile a live agent's tool collection with the current MCP tool registry.

        Adds tools that finished loading after the agent was created,
        replaces existing MCP tools whose registry instance changed (e.g.
        after a server reload), and removes tools whose MCP server was torn
        down. Built-in tools on the agent are left untouched.

        Handles both representations CowAgent uses:
          - Agent.tools: list[BaseTool]               (default Agent class)
          - AgentStream.tools: dict[str, BaseTool]    (streaming agent)

        Returns (added_names, removed_names) for logging.
        """
        if agent is None or not hasattr(agent, "tools"):
            return ([], [])

        # Never re-inject MCP tools into a restricted Self-Evolution review agent.
        # The review agent is created with a deliberately reduced, workspace-guarded
        # toolset; silently re-adding configured MCP tools here would bypass that
        # policy boundary (see agent/evolution/executor.py). The flag may live on
        # the agent itself (Agent) or on the wrapping stream executor's .agent.
        if getattr(agent, "_evolution_restricted", False) or getattr(
            getattr(agent, "agent", None), "_evolution_restricted", False
        ):
            return ([], [])

        from agent.tools.mcp.mcp_tool import McpTool
        # Snapshot to avoid concurrent-mutation races while an async loader runs.
        current = dict(self._mcp_tool_instances)
        # A sub agent kept to a `tools` list only gets the MCP tools it names.
        allowlist = tool_allowlist(agent)
        if allowlist is not None:
            current = {name: tool for name, tool in current.items() if name in allowlist}
        registry_names = set(current.keys())

        agent_tools = agent.tools

        if isinstance(agent_tools, dict):
            agent_mcp_names = {
                name for name, tool in agent_tools.items()
                if isinstance(tool, McpTool)
            }
            added = registry_names - agent_mcp_names
            removed = agent_mcp_names - registry_names
            replaced = {
                name for name in (registry_names & agent_mcp_names)
                if agent_tools[name] is not current[name]
            }
            if not (added or removed or replaced):
                return ([], [])
            for name in added:
                agent_tools[name] = current[name]
            for name in replaced:
                agent_tools[name] = current[name]
            for name in removed:
                agent_tools.pop(name, None)

        elif isinstance(agent_tools, list):
            agent_mcp_names = {
                t.name for t in agent_tools if isinstance(t, McpTool)
            }
            added = registry_names - agent_mcp_names
            removed = agent_mcp_names - registry_names
            replaced = {
                t.name for t in agent_tools
                if isinstance(t, McpTool)
                and t.name in current
                and t is not current[t.name]
            }
            if not (added or removed or replaced):
                return ([], [])
            if removed:
                agent.tools = [
                    current[t.name] if isinstance(t, McpTool) and t.name in replaced else t
                    for t in agent_tools
                    if not (isinstance(t, McpTool) and t.name in removed)
                ]
            elif replaced:
                for i, t in enumerate(agent_tools):
                    if isinstance(t, McpTool) and t.name in replaced:
                        agent_tools[i] = current[t.name]
            for name in sorted(added):
                agent.tools.append(current[name])

        else:
            return ([], [])

        return (sorted(added), sorted(removed))

    # ------------------------------------------------------------------
    # On-demand MCP tool retrieval support
    #
    # The vector index and the embedding provider are owned here (singleton,
    # process-wide, aligned with the MCP tool lifecycle). The context-aware
    # selection itself lives in agent.tools.mcp.tool_retrieval, driven by the
    # executor which is the only place that knows the conversation context.
    # ------------------------------------------------------------------

    def count_mcp_tools(self) -> int:
        """Return the number of currently loaded MCP tools."""
        return len(self._mcp_tool_instances)

    def get_mcp_tool_vectors(self) -> dict:
        """Return ``{mcp_tool_name: vector}`` for currently loaded MCP tools.

        Lazily embeds any MCP tools not yet in the cache (MCP servers load
        asynchronously, so tools may appear over time). Returns an empty dict
        when no embedding provider is available or embedding fails — the caller
        then falls back to full injection. Never raises.
        """
        try:
            self._ensure_mcp_tool_vectors()
        except Exception as e:
            logger.debug(f"[ToolManager] MCP tool vector build skipped: {e}")
        return dict(self._mcp_tool_vectors)

    def embed_query(self, text: str):
        """Embed a retrieval query with the shared provider.

        Returns the embedding vector, or None if no provider is available or
        the call fails (caller falls back to full injection). Never raises.
        """
        if not text:
            return None
        provider = self._get_embedding_provider()
        if provider is None:
            return None
        try:
            return provider.embed_query(text)
        except Exception as e:
            logger.debug(f"[ToolManager] query embedding failed: {e}")
            return None

    def _ensure_mcp_tool_vectors(self) -> None:
        """Incrementally embed MCP tools that are not yet cached."""
        # Snapshot to avoid concurrent-mutation while the async loader runs.
        current = dict(self._mcp_tool_instances)
        with self._mcp_vector_lock:
            # Drop vectors for tools that no longer exist, e.g. after a partial load.
            for stale in [n for n in self._mcp_tool_vectors if n not in current]:
                self._mcp_tool_vectors.pop(stale, None)
        missing = [name for name in current if name not in self._mcp_tool_vectors]
        if not missing:
            return

        provider = self._get_embedding_provider()
        if provider is None:
            return

        with self._mcp_vector_lock:
            # Re-check under lock: another thread may have filled these in.
            missing = [name for name in current if name not in self._mcp_tool_vectors]
            if not missing:
                return
            texts = [self._mcp_tool_embed_text(current[name]) for name in missing]
            vectors = provider.embed_batch(texts)
            for name, vec in zip(missing, vectors):
                self._mcp_tool_vectors[name] = vec

    @staticmethod
    def _mcp_tool_embed_text(tool) -> str:
        """Build the text that represents an MCP tool for embedding."""
        name = getattr(tool, "name", "") or ""
        description = getattr(tool, "description", "") or ""
        return f"{name}: {description}".strip()

    def _get_embedding_provider(self):
        """Lazily create and cache the shared embedding provider (or None)."""
        if not self._embedding_provider_initialized:
            try:
                from agent.memory.embedding import create_default_embedding_provider
                self._embedding_provider = create_default_embedding_provider()
            except Exception as e:
                logger.warning(f"[ToolManager] embedding provider init failed: {e}")
                self._embedding_provider = None
            self._embedding_provider_initialized = True
        return self._embedding_provider

    def create_tool(self, name: str) -> BaseTool:
        """
        Get a new instance of a tool by name.

        :param name: The name of the tool to get.
        :return: A new instance of the tool or None if not found.
        """
        tool_class = self.tool_classes.get(name)
        if tool_class:
            # Bash needs its selected backend before rendering its description.
            # Read the instance-wide shell value live: managers may predate a save.
            if name == "bash":
                tool_config = dict(getattr(self, "tool_configs", {}).get(name) or {})
                live_bash = (conf().get("tools") or {}).get("bash") or {}
                if "windows_shell" in live_bash:
                    tool_config["windows_shell"] = live_bash["windows_shell"]
                tool_instance = tool_class(tool_config)
            else:
                tool_instance = tool_class()
                if hasattr(self, 'tool_configs') and name in self.tool_configs:
                    # A copy: tools write per-run values (cwd) into their config,
                    # and this dict is the live config that gets saved to disk.
                    tool_config = self.tool_configs[name]
                    tool_instance.config = dict(tool_config) if isinstance(tool_config, dict) else tool_config

            return tool_instance

        # Fall back to MCP tool instances
        mcp_tool = self._mcp_tool_instances.get(name)
        if mcp_tool:
            return mcp_tool

        return None

    def list_tools(self) -> dict:
        """
        Get information about all loaded tools.

        :return: A dictionary with tool information.
        """
        result = {}
        for name, tool_class in self.tool_classes.items():
            # Create a temporary instance to get schema
            temp_instance = self.create_tool(name) if name == "bash" else tool_class()
            result[name] = {
                "description": temp_instance.description,
                "parameters": temp_instance.get_json_schema()
            }

        # Include MCP tool instances
        for name, mcp_tool in self._mcp_tool_instances.items():
            result[name] = {
                "description": mcp_tool.description,
                "parameters": mcp_tool.params,
            }

        return result

    def shutdown_mcp(self):
        """Shut down all MCP server clients."""
        if self._mcp_registry:
            self._mcp_registry.shutdown_all()
