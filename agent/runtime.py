"""Shared mutable runtime configuration for explicitly composed services."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class RuntimeConfig:
    """Mutable settings shared by the agent and its infrastructure services."""

    root: str = ""
    allowed_roots: List[str] = field(default_factory=list)
    trash_dir: str = ""
    audit_log: Optional[str] = None
    profiles_file: str = ""
    explicit_api_key: str = ""
    profile_name: str = "ollama"
    backend: str = "ollama"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_source: str = ""
