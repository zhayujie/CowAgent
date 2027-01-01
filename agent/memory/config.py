"""
Memory configuration module

Provides global memory configuration with simplified workspace structure
"""

from __future__ import annotations
import math
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from pathlib import Path


def _default_workspace():
    """
    Resolve the workspace of the routed Agent. Deferring to state_dir keeps
    every consumer of get_default_memory_config() - ConversationStore, the
    evolution executor, the evolution-undo tool - on the right workspace
    without each entrypoint having to prime the singleton.
    """
    from common.state_dir import state_root_str
    return state_root_str()


@dataclass
class MemoryConfig:
    """Configuration for memory storage and search"""
    
    # Storage paths (default: ~/cow)
    workspace_root: str = field(default_factory=_default_workspace)
    
    # Embedding config
    embedding_provider: str = "openai"  # "openai" | "local"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    
    # Chunking config
    chunk_max_tokens: int = 500
    chunk_overlap_tokens: int = 50
    
    # Search config
    max_results: int = 10
    min_score: float = 0.1
    # Characters of chunk text returned per search hit; larger values put more
    # of each chunk into the agent's context.
    snippet_max_chars: int = 500
    
    # Hybrid search weights
    vector_weight: float = 0.5
    keyword_weight: float = 0.5

    # Hit-popularity boost: frequently retrieved chunks get a ranking nudge of
    # 1 + hit_boost_weight * log2(1 + hit_count), plus a same-sized recency
    # term on last_hit_at. hit_boost_max caps the combined multiplier so the
    # feedback loop stays gentle. Opt-in (default 0): a retrieval hit is not
    # proof of usefulness, so the signal is off unless explicitly enabled.
    hit_boost_weight: float = 0.0
    hit_boost_max: float = 1.25
    
    # Memory sources
    sources: List[str] = field(default_factory=lambda: ["memory", "session"])
    
    # Sync config
    enable_auto_sync: bool = True
    sync_on_search: bool = True

    # Paced background indexing (opt-in). Maps an embedding provider key
    # (e.g. "gemini", "custom:<id>", "default") to the minimum number of
    # seconds between background embedding requests. When the active provider
    # has an interval, syncs enqueue work to a background worker instead of
    # embedding the whole backlog inline.
    index_interval_seconds: Dict[str, float] = field(default_factory=dict)
    # Optional per-provider cap on texts per background embedding request.
    # It can only lower the provider's own max_batch_size, never raise it.
    index_batch_size: Dict[str, int] = field(default_factory=dict)


    def get_workspace(self) -> Path:
        """Get workspace root directory"""
        return Path(self.workspace_root)

    def get_memory_dir(self) -> Path:
        """Get memory files directory"""
        from common import state_dir
        return state_dir.memory_dir(base=self.workspace_root)

    def get_db_path(self) -> Path:
        """Get SQLite database path for long-term memory index"""
        from common import state_dir
        return state_dir.memory_index_db(base=self.workspace_root)

    def get_skills_dir(self) -> Path:
        """Get skills directory"""
        from common import state_dir
        return state_dir.skills_dir(base=self.workspace_root)


def provider_setting(mapping, provider, config):
    """Look up a per-provider setting (e.g. a pacing interval or batch cap).

    Checked in order: the provider's configured key (e.g. "gemini",
    "custom:<id>"), its base vendor key (e.g. "custom"), the config's
    embedding_provider key, and finally "default". Returns None when absent.
    """
    if not isinstance(mapping, dict) or not mapping:
        return None
    keys = []
    provider_key = str(getattr(provider, "provider_key", "") or "").strip().lower()
    if provider_key:
        keys.append(provider_key)
        keys.append(provider_key.split(":", 1)[0])
    config_key = str(getattr(config, "embedding_provider", "") or "").strip().lower()
    if config_key:
        keys.append(config_key)
        keys.append(config_key.split(":", 1)[0])
    keys.append("default")
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def parse_provider_settings(value, cast, label):
    """Parse a per-provider {key: positive number} map from config.

    Invalid entries are warned about and skipped; a non-object value is
    ignored so the feature simply stays off. Keys are lowercased to match
    the embedding provider keys ("gemini", "custom:<id>", "default").
    """
    from common.log import logger

    if value is None:
        return {}
    if not isinstance(value, dict):
        logger.warning(f"[MemoryConfig] Invalid {label}: expected an object, ignoring")
        return {}
    parsed = {}
    for key, raw in value.items():
        name = str(key).strip().lower()
        number = None
        if name and not isinstance(raw, bool):
            try:
                number = cast(raw)
            except (TypeError, ValueError):
                number = None
        if number is None or number <= 0 or (cast is float and not math.isfinite(number)):
            logger.warning(f"[MemoryConfig] Invalid {label} value for {key!r}, ignoring")
            continue
        parsed[name] = number
    return parsed


def pacing_settings_from_conf() -> Dict[str, Dict]:
    """Paced background indexing settings from config.json's ``memory`` section.

    Returned as keyword arguments for MemoryConfig (``index_interval_seconds``
    and ``index_batch_size``), shared by the Agent initializer and the
    knowledge service so both sync under the same pacing configuration.
    """
    from config import conf

    memory_settings = conf().get("memory")
    if not isinstance(memory_settings, dict):
        memory_settings = {}
    return {
        "index_interval_seconds": parse_provider_settings(
            memory_settings.get("index_interval_seconds"), float,
            "memory.index_interval_seconds",
        ),
        "index_batch_size": parse_provider_settings(
            memory_settings.get("index_batch_size"), int,
            "memory.index_batch_size",
        ),
    }


# One config per workspace, not one per process: several Agents share this
# module, and the consumers that read it take no config= argument
# (ConversationStore, the evolution executor, the evolution-undo tool,
# MemoryManager()). A single slot means whichever Agent initialized last
# decides where every other Agent's memory is written.
_memory_configs: Dict[str, MemoryConfig] = {}
_pinned_memory_config: Optional[MemoryConfig] = None
_memory_config_lock = threading.RLock()


def _key(workspace_root: str) -> str:
    """Canonicalize so a registration and a lookup for the same directory
    agree. ``~/cow``, ``/var/...`` and ``/private/var/...`` all reach the same
    place; keying on the raw string would silently miss the registered config
    and hand back a bare default instead."""
    import os
    from common.utils import expand_path

    return os.path.realpath(expand_path(str(workspace_root)))


def get_default_memory_config() -> MemoryConfig:
    """Config for the workspace this call belongs to, per the routed identity.

    Returns the instance registered by that Agent's initializer when there is
    one, so callers see its embedding settings and not just a bare default.
    """
    if _pinned_memory_config is not None:
        return _pinned_memory_config

    workspace_root = _default_workspace()
    key = _key(workspace_root)
    config = _memory_configs.get(key)
    if config is not None:
        return config
    with _memory_config_lock:
        config = _memory_configs.get(key)
        if config is None:
            config = MemoryConfig(workspace_root=workspace_root)
            _memory_configs[key] = config
        return config


def register_memory_config(config: MemoryConfig) -> None:
    """Publish an Agent's config as the default for its own workspace.

    What an initializer wants: the fully built config (embedding provider and
    all) reaches this Agent's config-less consumers, without touching what any
    other Agent resolves.
    """
    with _memory_config_lock:
        _memory_configs[_key(config.workspace_root)] = config


def reset_memory_configs() -> None:
    """Drop every registered config and any pin. For tests."""
    global _pinned_memory_config
    with _memory_config_lock:
        _memory_configs.clear()
        _pinned_memory_config = None


def set_global_memory_config(config: Optional[MemoryConfig]) -> None:
    """Force every workspace to one config; pass None to follow routing again.

    A blunt instrument, kept for tests and single-Agent callers that want to
    override embedding or search settings process-wide. Prefer
    register_memory_config in anything that runs per Agent.
    """
    global _pinned_memory_config
    with _memory_config_lock:
        _pinned_memory_config = config
