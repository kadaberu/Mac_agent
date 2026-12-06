"""agent — Local macOS AI terminal assistant powered by Ollama."""

import os
import sys

_PKG_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_VENDOR_DIR = os.path.join(_PKG_ROOT, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

from .config import (  # noqa: E402
    AUDIT_LOG,
    BOOKMARKS_FILE,
    COMMON_SITES,
    DEFAULT_MODEL,
    HISTORY_FILE,
    MEMORY_FILE,
    OLLAMA_URL,
    SEARCH_URLS,
    TOOL_GROUP_RE,
    TOOL_GROUPS,
    TOOL_INTENT_RE,
    TRASH_DEFAULT,
)
from .core import Agent, main  # noqa: E402
from .schemas import TOOLS  # noqa: E402

__all__ = [
    "Agent",
    "main",
    "TOOLS",
    "COMMON_SITES",
    "SEARCH_URLS",
    "TOOL_GROUPS",
    "TOOL_GROUP_RE",
    "TOOL_INTENT_RE",
    "DEFAULT_MODEL",
    "OLLAMA_URL",
    "AUDIT_LOG",
    "MEMORY_FILE",
    "BOOKMARKS_FILE",
    "HISTORY_FILE",
    "TRASH_DEFAULT",
]
