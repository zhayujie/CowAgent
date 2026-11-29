"""Optional hardening on top of the permission modes, configured under
``agent_security`` in config.json. Every switch is off by default."""

from agent.security.settings import security_settings, is_on

__all__ = ["security_settings", "is_on"]
