"""Explicit conversation and security state used by the agent runtime."""

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class SessionState:
    """Single owner for mutable conversation and session safety state."""

    lang_pref: str = "auto"
    active_lang: str = "en"
    messages: List[Dict[str, Any]] = field(default_factory=list)
    sensitive_taint: bool = False
    turn_user_text: str = ""
    turn_read_local: bool = False
    turn_read_sensitive: bool = False
    current_turn_sensitive: bool = False
    turn_saw_untrusted: bool = False
    turn_interrupted: bool = False
    non_interactive: bool = False
    last_streamed: bool = False

    def append_message(self, message: Dict[str, Any]) -> None:
        if self.current_turn_sensitive and message.get("role") == "assistant":
            message = dict(message, _sensitive_context=True)
        self.messages.append(message)

    def begin_turn(self, user_text: str) -> None:
        """Start a turn while retaining sensitive taint from live context."""
        self.last_streamed = False
        self.turn_user_text = user_text or ""
        self.turn_read_local = False
        self.current_turn_sensitive = False
        self.turn_read_sensitive = self.sensitive_taint
        self.turn_saw_untrusted = False
        self.turn_interrupted = False

    def clear_context(self, messages: List[Dict[str, Any]]) -> None:
        """Replace context and clear taint associated with the old history."""
        self.messages = messages
        self.sensitive_taint = False
        self.last_streamed = False
        self.turn_user_text = ""
        self.turn_read_local = False
        self.turn_read_sensitive = False
        self.current_turn_sensitive = False
        self.turn_saw_untrusted = False
        self.turn_interrupted = False

    def mark_sensitive_read(self) -> None:
        """Arm the session gate after a confirmed sensitive local read."""
        self.sensitive_taint = True
        self.current_turn_sensitive = True
        self.turn_read_sensitive = True

    def recompute_sensitive_taint(self) -> bool:
        """Recalculate taint from sensitive tool records still in context."""
        has_marker = any(
            bool(message.get("_sensitive_read"))
            or bool(message.get("_sensitive_context"))
            for message in self.messages
            if isinstance(message, dict)
        )
        self.sensitive_taint = has_marker
        self.turn_read_sensitive = self.sensitive_taint or self.current_turn_sensitive
        return self.sensitive_taint

    def rollback(self, snapshot: List[Dict[str, Any]]) -> None:
        """Restore the complete pre-turn history, including messages evicted by trim."""
        self.messages = snapshot
        has_marker = any(
            bool(message.get("_sensitive_read"))
            or bool(message.get("_sensitive_context"))
            for message in self.messages
            if isinstance(message, dict)
        )
        self.sensitive_taint = has_marker
        self.turn_user_text = ""
        self.turn_read_local = False
        self.current_turn_sensitive = False
        self.turn_read_sensitive = self.sensitive_taint
        self.turn_saw_untrusted = False
        self.last_streamed = False
        self.turn_interrupted = True
