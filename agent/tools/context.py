"""Explicit shared dependencies for tool handlers and orchestration."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from ..paths import Workspace
from ..runtime import RuntimeConfig
from ..session import SessionState
from .http_client import HttpClient

if TYPE_CHECKING:
    from .registry import ToolRegistry


_SESSION_ALIASES = {
    "_turn_user_text": "turn_user_text",
    "_turn_read_local": "turn_read_local",
    "_turn_read_sensitive": "turn_read_sensitive",
    "_turn_saw_untrusted": "turn_saw_untrusted",
    "_turn_interrupted": "turn_interrupted",
    "_non_interactive": "non_interactive",
}

_REGISTRY_METHODS = frozenset({"_merge_tool_names", "_tool_load_tools", "execute_tool"})


@dataclass
class ToolContext:
    """Share canonical state and infrastructure services with independent tool handlers."""

    session: SessionState
    runtime: RuntimeConfig
    workspace: Workspace
    http: HttpClient
    compatibility_owner: Optional[Any] = None
    message_appender: Optional[Callable[[Dict[str, Any]], None]] = None
    registry: Optional["ToolRegistry"] = None

    @property
    def messages(self) -> List[Dict[str, Any]]:
        return self.session.messages

    def _mark_sensitive_read(self) -> None:
        self.session.mark_sensitive_read()

    def _append_message(self, message: Dict[str, Any]) -> None:
        if self.message_appender is not None:
            self.message_appender(message)
            return
        if (
            self.session.current_turn_sensitive
            and message.get("role") == "assistant"
        ):
            message = dict(message)
            message["_sensitive_context"] = True
        self.session.messages.append(message)

    def __getattr__(self, name: str) -> Any:
        session_name = _SESSION_ALIASES.get(name, name)
        if hasattr(self.session, session_name):
            return getattr(self.session, session_name)
        if hasattr(self.runtime, name):
            return getattr(self.runtime, name)
        for service in (self.workspace, self.http):
            try:
                return getattr(service, name)
            except AttributeError:
                continue
        registry = self.registry
        if registry is not None and name in _REGISTRY_METHODS:
            return getattr(registry, name)
        raise AttributeError(name)

    def set_shared_state(self, name: str, value: Any) -> bool:
        """Update the canonical session or runtime field for a legacy tool attribute."""
        if name in _SESSION_ALIASES:
            setattr(self.session, _SESSION_ALIASES[name], value)
            return True
        if name in RuntimeConfig.__dataclass_fields__:
            setattr(self.runtime, name, value)
            return True
        return False
