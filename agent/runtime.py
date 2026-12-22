"""Shared mutable runtime configuration for explicitly composed services."""

from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import List, Optional
from urllib.parse import urlsplit

from .config import TOOL_ROUTING


@dataclass
class RuntimeConfig:
    """Mutable settings shared by the agent and its infrastructure services."""

    root: str = ""
    allowed_roots: List[str] = field(default_factory=list)
    trash_dir: str = ""
    audit_log: Optional[str] = None
    profiles_file: str = ""
    memory: str = ""
    profile_name: str = "ollama"
    backend: str = "ollama"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_source: str = ""
    tool_routing: str = TOOL_ROUTING

    @property
    def use_full_tools(self) -> bool:
        """Decide from the active endpoint each turn, without resolving DNS."""
        if self.tool_routing in ("full", "packs"):
            return self.tool_routing == "full"
        if not self.base_url:
            return self.backend != "ollama"
        host = (urlsplit(self.base_url).hostname or "").rstrip(".")
        if host in ("localhost", "0.0.0.0"):
            return False
        try:
            addr = ip_address(host)
            return not (addr.is_loopback or addr.is_unspecified)
        except ValueError:
            return True
