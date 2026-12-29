"""
Frontmatter parsing for skills.
"""

import re
import json
import textwrap
from typing import Dict, Any, Optional, List
from agent.skills.types import SkillMetadata, SkillInstallSpec


# The closing fence may be the final line: an editor that writes no trailing
# newline, or a skill that is frontmatter only, must still parse.
FRONTMATTER_RE = re.compile(r'^\ufeff?---\s*\n(.*?)\n---\s*(?:\n|\Z)', re.DOTALL)

# Splits before each unindented `key:`, keeping its nested lines with it.
_TOP_LEVEL_KEY_RE = re.compile(r'^(?=\w[\w.-]*\s*:)', re.MULTILINE)


def strip_frontmatter(content: str) -> str:
    """The markdown body after the frontmatter block, or all of it when there is none."""
    match = FRONTMATTER_RE.match(content)
    return content[match.end():] if match else content


def parse_frontmatter(content: str) -> Dict[str, Any]:
    """
    Parse YAML-style frontmatter from markdown content.
    
    Returns a dictionary of frontmatter fields.
    """
    frontmatter = {}
    
    match = FRONTMATTER_RE.match(content)
    if not match:
        return frontmatter
    
    frontmatter_text = match.group(1)
    
    try:
        frontmatter = _load_yaml(frontmatter_text)
        return frontmatter if isinstance(frontmatter, dict) else {}
    except Exception:
        # PyYAML is missing, or a field is not valid YAML. Read the fields one
        # by one, so that a bad one does not take the others with it.
        pass

    for field in _TOP_LEVEL_KEY_RE.split(textwrap.dedent(frontmatter_text)):
        try:
            parsed = _load_yaml(field)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            frontmatter.update(parsed)
        elif _TOP_LEVEL_KEY_RE.match(field):
            key, value = re.sub(r'^\s*#.*', '', field, flags=re.MULTILINE).split(':', 1)
            frontmatter[key.strip()] = _parse_plain_value(' '.join(value.split()))

    return frontmatter


def _load_yaml(text: str) -> Any:
    import yaml
    return yaml.safe_load(text)


def _parse_plain_value(value: str) -> Any:
    """Read a value without YAML: JSON, a boolean, a number, or the text itself."""
    if value.startswith(('{', '[')):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    if value.lower() in ('true', 'false'):
        return value.lower() == 'true'
    return int(value) if value.isdigit() else value


def parse_metadata(frontmatter: Dict[str, Any]) -> Optional[SkillMetadata]:
    """
    Parse skill metadata from frontmatter.
    
    Looks for 'metadata' field containing JSON with skill configuration.
    """
    metadata_raw = frontmatter.get('metadata')
    if not metadata_raw:
        return None
    
    # If it's a string, try to parse as JSON
    if isinstance(metadata_raw, str):
        try:
            metadata_raw = json.loads(metadata_raw)
        except json.JSONDecodeError:
            return None
    
    if not isinstance(metadata_raw, dict):
        return None
    
    # Unwrap nested namespace (e.g. {"openclaw": {...}} or {"cowagent": {...}})
    meta_obj = _unwrap_metadata_namespace(metadata_raw)
    
    # Parse install specs
    install_specs = []
    install_raw = meta_obj.get('install', [])
    if isinstance(install_raw, list):
        for spec_raw in install_raw:
            if not isinstance(spec_raw, dict):
                continue
            
            kind = _normalize_kind(spec_raw.get('kind', spec_raw.get('type')))
            if not kind:
                continue
            
            spec = SkillInstallSpec(
                kind=kind,
                id=spec_raw.get('id'),
                label=spec_raw.get('label'),
                bins=_normalize_string_list(spec_raw.get('bins')),
                os=_normalize_string_list(spec_raw.get('os')),
                formula=spec_raw.get('formula'),
                package=spec_raw.get('package'),
                module=spec_raw.get('module'),
                url=spec_raw.get('url'),
                archive=spec_raw.get('archive'),
                extract=parse_boolean_value(spec_raw.get('extract'), default=False),
                strip_components=spec_raw.get('stripComponents'),
                target_dir=spec_raw.get('targetDir'),
            )
            install_specs.append(spec)
    
    # Parse requires
    requires = {}
    requires_raw = meta_obj.get('requires', {})
    if isinstance(requires_raw, dict):
        for key, value in requires_raw.items():
            requires[key] = _normalize_string_list(value)
    
    return SkillMetadata(
        always=parse_boolean_value(meta_obj.get('always'), default=False),
        default_enabled=parse_boolean_value(meta_obj.get('default_enabled'), default=True),
        skill_key=meta_obj.get('skillKey'),
        primary_env=meta_obj.get('primaryEnv'),
        emoji=meta_obj.get('emoji'),
        homepage=meta_obj.get('homepage'),
        os=_normalize_string_list(meta_obj.get('os')),
        requires=requires,
        install=install_specs,
    )


_KNOWN_METADATA_NAMESPACES = {"cowagent", "openclaw"}


def _unwrap_metadata_namespace(metadata_raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Unwrap a single-key namespace wrapper like {"cowagent": {...} or {"openclaw": {...}}}.
    If the top-level dict has exactly one key matching a known namespace, return the inner dict.
    Otherwise return the original dict unchanged.
    """
    keys = set(metadata_raw.keys())
    ns_keys = keys & _KNOWN_METADATA_NAMESPACES
    if len(ns_keys) == 1 and len(keys) == 1:
        ns = ns_keys.pop()
        inner = metadata_raw[ns]
        if isinstance(inner, dict):
            return inner
    return metadata_raw


def _normalize_kind(value: Any) -> str:
    """Lower-cased kind string; "" for a missing or non-string YAML value."""
    if not isinstance(value, str):
        return ""
    return value.strip().lower()


def _normalize_string_list(value: Any) -> List[str]:
    """Normalize a value to a list of strings."""
    if not value:
        return []
    
    if isinstance(value, list):
        return [str(v).strip() for v in value if v]
    
    if isinstance(value, str):
        return [v.strip() for v in value.split(',') if v.strip()]
    
    return []


def parse_boolean_value(value: Optional[str], default: bool = False) -> bool:
    """Parse a boolean value from frontmatter."""
    if value is None:
        return default
    
    if isinstance(value, bool):
        return value

    if isinstance(value, (int, float)):
        return bool(value)

    if isinstance(value, str):
        return value.lower() in ('true', '1', 'yes', 'on')
    
    return default


def get_frontmatter_value(frontmatter: Dict[str, Any], key: str) -> Optional[str]:
    """Get a frontmatter value as a string."""
    value = frontmatter.get(key)
    return str(value) if value is not None else None
