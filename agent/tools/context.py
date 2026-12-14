"""Explicit shared dependencies for tool handlers and orchestration."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from ..paths import Workspace
from ..runtime import RuntimeConfig
from ..session import SessionState
from .http_client import HttpClient

if TYPE_CHECKING:
    from .registry import ToolRegistry


@dataclass
class ToolContext:
    """Share canonical state and infrastructure services with independent tool handlers."""

    session: SessionState
    runtime: RuntimeConfig
    workspace: Workspace
    http: HttpClient
    registry: Optional["ToolRegistry"] = None
