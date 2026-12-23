"""
Skill manager for managing skill lifecycle and operations.
"""

import os
import re
import json
import threading
import time
from typing import Dict, Iterable, List, Optional
from common.log import logger
from agent.skills.types import SkillEntry, SkillSnapshot
from agent.skills.loader import SkillLoader
from agent.skills.formatter import format_skill_entries_for_prompt

SKILLS_CONFIG_FILE = "skills_config.json"
SKILLS_CONFIG_TMP_PREFIX = f".{SKILLS_CONFIG_FILE}."
_SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".git"}

# Optional presentation fields an entry may carry, set by whoever installed or
# created the skill rather than read from SKILL.md, so a rescan keeps them.
# All optional: entries without them read exactly as before.
#   display_name        - title shown in place of the name
#   display_description - description shown in place of SKILL.md's; the
#                         agent itself always reads SKILL.md's
#   icon                - image URL shown beside it
#   version             - version of the package the skill was installed from
SKILL_DISPLAY_FIELDS = ("display_name", "display_description", "icon", "version")

_ICON_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def _display_text(value, max_len: int) -> str:
    """A single-line presentation field, or ''."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:max_len]


def _display_url(value) -> str:
    """An http(s) image URL, or ''."""
    url = value.strip() if isinstance(value, str) else ""
    if len(url) > 2048 or not _ICON_URL_RE.match(url):
        return ""
    return url


def apply_install_fields(entry: dict, fields: dict) -> bool:
    """Copy what an installer says about a skill onto its skills_config entry.

    ``fields`` may carry ``category`` and the SKILL_DISPLAY_FIELDS; values that
    are missing or malformed are skipped. ``icon`` and ``version`` describe the
    package just installed, so a reinstall without them drops the old ones;
    ``display_name`` and ``display_description`` are not tied to a package and
    are kept. Returns whether the entry changed.
    """
    before = dict(entry)
    category = _display_text(fields.get("category"), 64)
    if category:
        entry["category"] = category
    for key, max_len in (("display_name", 128), ("display_description", 1024)):
        value = _display_text(fields.get(key), max_len)
        if value:
            entry[key] = value
    for key, value in (("icon", _display_url(fields.get("icon"))),
                       ("version", _display_text(fields.get("version"), 64))):
        if value:
            entry[key] = value
        else:
            entry.pop(key, None)
    return entry != before


def build_skill_manager(
    agent_id: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    config: Optional[Dict] = None,
) -> "SkillManager":
    """Build a manager pointed at the skills one Agent actually draws on.

    Resolved through ``state_dir`` rather than joined with ``"skills"``: an
    Agent without a directory of its own falls back to the shared one, which is
    what makes an installed skill reachable from every Agent. The profile's
    selection is what still lets them differ.
    """
    from common import state_dir
    from common.runtime_identity import RuntimeIdentity, current_identity

    identity = (
        RuntimeIdentity(agent_id=agent_id) if agent_id else current_identity()
    )
    selection = None
    try:
        from agent.registry import get_agent_registry

        registry = get_agent_registry()
        profile = None
        resolved_id = agent_id or identity.agent_id
        if not resolved_id and workspace_dir:
            # Callers that only know the workspace still get that Agent's
            # selection instead of silently falling back to the default one.
            target = os.path.normcase(os.path.realpath(str(workspace_dir)))
            for candidate in registry.list():
                if os.path.normcase(os.path.realpath(candidate.workspace)) == target:
                    profile = candidate
                    break
        if profile is None:
            profile = registry.get(resolved_id or None, require_enabled=False)
        selection = profile.skills
    except Exception:
        # An unresolvable Agent must not cost the caller its skills; the
        # unfiltered shared set is the pre-selection behaviour.
        pass

    if workspace_dir:
        custom_dir = state_dir.skills_dir(base=workspace_dir)
    else:
        custom_dir = state_dir.skills_dir(identity)
    return SkillManager(custom_dir=str(custom_dir), config=config, selection=selection)


class SkillManager:
    """Manages skills for an agent."""

    def __init__(
        self,
        builtin_dir: Optional[str] = None,
        custom_dir: Optional[str] = None,
        config: Optional[Dict] = None,
        selection: Optional[Iterable[str]] = None,
    ):
        """
        Initialize the skill manager.

        :param builtin_dir: Built-in skills directory (project root ``skills/``)
        :param custom_dir: Custom skills directory (workspace ``skills/``)
        :param config: Configuration dictionary
        :param selection: Names this Agent draws on. ``None`` means all of them.
        """
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.builtin_dir = builtin_dir or os.path.join(project_root, 'skills')
        self.custom_dir = custom_dir or os.path.join(project_root, 'workspace', 'skills')
        self.config = config or {}
        self._skills_config_path = os.path.join(self.custom_dir, SKILLS_CONFIG_FILE)
        # Which of the shared skills this Agent uses. Kept separate from
        # skills_config.json because that file describes the instance-wide
        # library, which every Agent reads and which one Agent turning a skill
        # off for itself must not rewrite.
        self.selection: Optional[set] = None if selection is None else set(selection)

        # skills_config: full skill metadata keyed by name
        # { "web-fetch": {"name": ..., "description": ..., "source": ..., "enabled": true}, ... }
        self.skills_config: Dict[str, dict] = {}

        self.loader = SkillLoader()
        self.skills: Dict[str, SkillEntry] = {}

        # Load skills on initialization
        self.refresh_skills(use_cache=True)

    def refresh_skills(self, use_cache: bool = False):
        """Reload all skills from builtin and custom directories, then sync config.

        :param use_cache: Reuse the parse of skill files unchanged on disk since
            they were last read. Directories are always rescanned.
        """
        self.skills = self.loader.load_all_skills(
            builtin_dir=self.builtin_dir,
            custom_dir=self.custom_dir,
            use_cache=use_cache,
        )
        self._add_plugin_skills(use_cache)
        self._sync_skills_config()
        logger.debug(f"SkillManager: Loaded {len(self.skills)} skills")

    def _add_plugin_skills(self, use_cache: bool):
        """Skills shipped by enabled plugins. Built-in and custom skills keep
        their name: a plugin cannot replace a skill the user already has."""
        from agent import plugin

        for skill_dir in plugin.skill_dirs():
            try:
                result = self.loader.load_skills_from_dir(skill_dir, source="plugin", use_cache=use_cache)
                for skill in result.skills:
                    if skill.name not in self.skills:
                        self.skills[skill.name] = self.loader._create_skill_entry(skill)
            except Exception as e:
                logger.warning(f"[SkillManager] plugin skills in {skill_dir} skipped: {e}")

    # ------------------------------------------------------------------
    # skills_config.json management
    # ------------------------------------------------------------------
    def _load_skills_config(self) -> Optional[Dict[str, dict]]:
        """Load skills_config.json from custom_dir.

        Returns an empty dict if the file doesn't exist, and None if it exists
        but can't be read, so the caller never mistakes it for an empty config
        and writes the defaults over the user's choices.
        """
        if not os.path.exists(self._skills_config_path):
            return {}
        try:
            with open(self._skills_config_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            logger.warning(f"[SkillManager] {SKILLS_CONFIG_FILE} is not a JSON object, left as is")
        except Exception as e:
            logger.warning(f"[SkillManager] Failed to load {SKILLS_CONFIG_FILE}: {e}")
        return None

    def _save_skills_config(self, *, strict: bool = False):
        """Persist skills_config to custom_dir/skills_config.json.

        Written to a temporary file and renamed into place, so a concurrent
        reader sees either the old file or the new one, never a partial write.
        A failure is logged and swallowed unless ``strict`` is set.
        """
        os.makedirs(self.custom_dir, exist_ok=True)
        tmp_path = os.path.join(
            self.custom_dir,
            f"{SKILLS_CONFIG_TMP_PREFIX}{os.getpid()}.{threading.get_ident()}.tmp",
        )
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.skills_config, f, indent=4, ensure_ascii=False)
            os.replace(tmp_path, self._skills_config_path)
        except Exception as e:
            logger.error(f"[SkillManager] Failed to save {SKILLS_CONFIG_FILE}: {e}")
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            if strict:
                raise

    def _saved_skill_still_present(self, name: str) -> bool:
        """Whether a persisted skill still has a readable SKILL.md on disk.

        A scan can miss a skill whose SKILL.md is briefly empty or unreadable
        while an editor rewrites it. The saved entry must survive that scan or
        its ``enabled: false`` disappears from the config.
        """
        if not name or name in (".", "..") or os.path.basename(name) != name:
            return False

        for base_dir in (self.custom_dir, self.builtin_dir):
            for root, dirs, files in os.walk(base_dir):
                dirs[:] = [
                    d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS
                ]
                if os.path.basename(root) == name and "SKILL.md" in files:
                    return True
            if os.path.isfile(os.path.join(base_dir, f"{name}.md")):
                return True

        return False

    def _sync_skills_config(self):
        """
        Merge directory-scanned skills with the persisted config file.

        - New skills: use metadata.default_enabled as initial enabled state.
        - Existing skills: preserve their persisted enabled state.
        - Skills that no longer exist on disk are removed; a skill missing from
          this scan while its SKILL.md is still on disk keeps its saved entry.
        - name/description are always refreshed from the latest scan.
        - source, category and SKILL_DISPLAY_FIELDS are kept from the file.
        - installed_at (epoch seconds) is stamped when a skill first appears and
          kept after; entries written before it existed go without, so an
          existing file is not rewritten for it.
        """
        loaded = self._load_skills_config()
        saved = loaded if loaded is not None else self.skills_config
        merged: Dict[str, dict] = {}
        now = int(time.time())

        for name, entry in self.skills.items():
            skill = entry.skill
            prev = saved.get(name, {})
            if not isinstance(prev, dict):
                logger.warning(f"[SkillManager] Ignoring malformed config entry for {name}")
                prev = {}
            category = prev.get("category", "skill")

            if name in saved:
                enabled = prev.get("enabled", True)
            else:
                enabled = entry.metadata.default_enabled if entry.metadata else True

            entry_dict = {
                "name": name,
                "description": skill.description,
                "source": prev.get("source") or skill.source,
                "enabled": enabled,
                "category": category,
            }
            for key in SKILL_DISPLAY_FIELDS:
                value = prev.get(key)
                if value:
                    entry_dict[key] = value
            if name not in saved:
                entry_dict["installed_at"] = now
            elif isinstance(prev.get("installed_at"), int):
                entry_dict["installed_at"] = prev["installed_at"]
            merged[name] = entry_dict

        # A skill missing from this scan may only be mid-write. Keep its saved
        # entry while its file is still there so a stale scan cannot re-enable
        # a skill the user disabled.
        for name, prev in saved.items():
            if name in merged or not isinstance(prev, dict):
                continue
            if self._saved_skill_still_present(name):
                merged[name] = dict(prev)

        self.skills_config = merged
        # Rewritten only when something changed: this runs before every run,
        # and an unreadable file is left for the user rather than replaced.
        if loaded is not None and merged != loaded:
            self._save_skills_config()

    def is_skill_enabled(self, name: str) -> bool:
        """
        Check if a skill is enabled for this Agent.

        A skill has to clear both gates: the instance-wide library switch in
        skills_config.json, and this Agent's own selection. Narrowing rather
        than overriding keeps "turn this off everywhere" working no matter which
        Agents happen to have selected it.

        :param name: skill name
        :return: True if enabled (default True if not in config)
        """
        if self.selection is not None and name not in self.selection:
            return False
        entry = self.skills_config.get(name)
        if entry is None:
            return True
        return entry.get("enabled", True)

    def set_skill_enabled(self, name: str, enabled: bool):
        """
        Set a skill's enabled state and persist.

        :param name: skill name
        :param enabled: True to enable, False to disable
        """
        if name not in self.skills_config:
            raise ValueError(f"skill '{name}' not found in config")
        entry = self.skills_config[name]
        previous = entry.get("enabled", True)
        entry["enabled"] = enabled
        try:
            self._save_skills_config(strict=True)
        except Exception:
            entry["enabled"] = previous
            raise

    def get_skills_config(self) -> Dict[str, dict]:
        """
        Return the full skills_config dict (for query API).

        :return: copy of skills_config
        """
        return dict(self.skills_config)
    
    def get_skill(self, name: str) -> Optional[SkillEntry]:
        """
        Get a skill by name.
        
        :param name: Skill name
        :return: SkillEntry or None if not found
        """
        return self.skills.get(name)
    
    def list_skills(self) -> List[SkillEntry]:
        """
        Get all loaded skills.
        
        :return: List of all skill entries
        """
        return list(self.skills.values())
    
    @staticmethod
    def _normalize_skill_filter(skill_filter: Optional[List[str]]) -> Optional[List[str]]:
        """Normalize a skill_filter list into a flat list of stripped names."""
        if skill_filter is None:
            return None
        normalized = []
        for item in skill_filter:
            if isinstance(item, str):
                name = item.strip()
                if name:
                    normalized.append(name)
            elif isinstance(item, list):
                for subitem in item:
                    if isinstance(subitem, str):
                        name = subitem.strip()
                        if name:
                            normalized.append(name)
        return normalized or None

    def filter_skills(
        self,
        skill_filter: Optional[List[str]] = None,
        include_disabled: bool = False,
    ) -> List[SkillEntry]:
        """
        Filter skills that are eligible (enabled + requirements met).

        :param skill_filter: List of skill names to include (None = all)
        :param include_disabled: Whether to include disabled skills
        :return: Filtered list of eligible skill entries
        """
        from agent.skills.config import should_include_skill

        entries = list(self.skills.values())

        entries = [e for e in entries if should_include_skill(e, self.config)]

        normalized = self._normalize_skill_filter(skill_filter)
        if normalized is not None:
            entries = [e for e in entries if e.skill.name in normalized]

        if not include_disabled:
            entries = [e for e in entries if self.is_skill_enabled(e.skill.name)]

        from config import conf
        if not conf().get("knowledge", True):
            entries = [e for e in entries if e.skill.name != "knowledge-wiki"]

        return entries

    def filter_unavailable_skills(
        self,
        skill_filter: Optional[List[str]] = None,
    ) -> tuple:
        """
        Find skills that are enabled but have unmet requirements.

        :param skill_filter: Optional list of skill names to include
        :return: Tuple of (entries, missing_map) where missing_map maps
                 skill name to its missing requirements dict
        """
        from agent.skills.config import should_include_skill, get_missing_requirements

        entries = list(self.skills.values())

        # Only enabled skills
        entries = [e for e in entries if self.is_skill_enabled(e.skill.name)]

        normalized = self._normalize_skill_filter(skill_filter)
        if normalized is not None:
            entries = [e for e in entries if e.skill.name in normalized]

        # Keep only those that fail should_include_skill (requirements not met)
        unavailable = []
        missing_map: Dict[str, dict] = {}
        for e in entries:
            if not should_include_skill(e, self.config):
                missing = get_missing_requirements(e)
                if missing:
                    unavailable.append(e)
                    missing_map[e.skill.name] = missing

        return unavailable, missing_map

    def build_skills_prompt(
        self,
        skill_filter: Optional[List[str]] = None,
    ) -> str:
        """
        Build a formatted prompt containing available skills
        and brief hints for unavailable ones.

        :param skill_filter: Optional list of skill names to include
        :return: Formatted skills prompt
        """
        from common.log import logger
        from agent.skills.formatter import format_unavailable_skills_for_prompt

        eligible = self.filter_skills(skill_filter=skill_filter, include_disabled=False)
        logger.debug(f"[SkillManager] Eligible: {len(eligible)} skills (total: {len(self.skills)})")
        if eligible:
            skill_names = [e.skill.name for e in eligible]
            logger.debug(f"[SkillManager] Eligible skills: {skill_names}")

        result = format_skill_entries_for_prompt(eligible)

        unavailable, missing_map = self.filter_unavailable_skills(skill_filter=skill_filter)
        if unavailable:
            unavailable_names = [e.skill.name for e in unavailable]
            logger.debug(f"[SkillManager] Unavailable skills (setup needed): {unavailable_names}")
            result += format_unavailable_skills_for_prompt(unavailable, missing_map)

        logger.debug(f"[SkillManager] Generated prompt length: {len(result)}")
        return result
    
    def build_skill_snapshot(
        self,
        skill_filter: Optional[List[str]] = None,
        version: Optional[int] = None,
    ) -> SkillSnapshot:
        """
        Build a snapshot of skills for a specific run.
        
        :param skill_filter: Optional list of skill names to include
        :param version: Optional version number for the snapshot
        :return: SkillSnapshot
        """
        entries = self.filter_skills(skill_filter=skill_filter, include_disabled=False)
        prompt = format_skill_entries_for_prompt(entries)
        
        skills_info = []
        resolved_skills = []
        
        for entry in entries:
            skills_info.append({
                'name': entry.skill.name,
                'primary_env': entry.metadata.primary_env if entry.metadata else None,
            })
            resolved_skills.append(entry.skill)
        
        return SkillSnapshot(
            prompt=prompt,
            skills=skills_info,
            resolved_skills=resolved_skills,
            version=version,
        )
    
    def sync_skills_to_workspace(self, target_workspace_dir: str):
        """
        Sync all loaded skills to a target workspace directory.
        
        This is useful for sandbox environments where skills need to be copied.
        
        :param target_workspace_dir: Target workspace directory
        """
        import shutil
        
        target_skills_dir = os.path.join(target_workspace_dir, 'skills')
        
        # Remove existing skills directory
        if os.path.exists(target_skills_dir):
            shutil.rmtree(target_skills_dir)
        
        # Create new skills directory
        os.makedirs(target_skills_dir, exist_ok=True)
        
        # Copy each skill
        for entry in self.skills.values():
            skill_name = entry.skill.name
            source_dir = entry.skill.base_dir
            target_dir = os.path.join(target_skills_dir, skill_name)
            
            try:
                shutil.copytree(source_dir, target_dir)
                logger.debug(f"Synced skill '{skill_name}' to {target_dir}")
            except Exception as e:
                logger.warning(f"Failed to sync skill '{skill_name}': {e}")
        
        logger.info(f"Synced {len(self.skills)} skills to {target_skills_dir}")
    
    def get_skill_by_key(self, skill_key: str) -> Optional[SkillEntry]:
        """
        Get a skill by its skill key (which may differ from name).
        
        :param skill_key: Skill key to look up
        :return: SkillEntry or None
        """
        for entry in self.skills.values():
            if entry.metadata and entry.metadata.skill_key == skill_key:
                return entry
            if entry.skill.name == skill_key:
                return entry
        return None
