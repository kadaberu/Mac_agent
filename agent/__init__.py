"""agent — Local macOS AI terminal assistant powered by Ollama, OpenAI-compatible APIs, and Claude."""

import os
import sys
import types
import typing

__version__ = "1.2.1"

_PKG_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_VENDOR_DIR = os.path.join(_PKG_ROOT, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

# Allow vendored pypdf to run with zero pip packages even on stock macOS Python 3.9/3.10
if sys.version_info < (3, 11) and "typing_extensions" not in sys.modules:
    try:
        import typing_extensions  # noqa: F401
    except ImportError:
        class _TypeGuardShim:
            def __class_getitem__(cls, _item):
                return bool

        _te = types.ModuleType("typing_extensions")
        _te.Self = getattr(typing, "Self", typing.Any)
        _te.TypeAlias = getattr(typing, "TypeAlias", typing.Any)
        _te.TypeGuard = getattr(typing, "TypeGuard", _TypeGuardShim)
        sys.modules["typing_extensions"] = _te

from .config import (  # noqa: E402
    AUDIT_LOG,
    BOOKMARKS_FILE,
    COMMON_SITES,
    DEFAULT_LANG,
    DEFAULT_MODEL,
    HISTORY_FILE,
    MEMORY_FILE,
    OLLAMA_URL,
    PROFILES_FILE,
    SEARCH_URLS,
    TOOL_GROUP_RE,
    TOOL_GROUPS,
    TOOL_INTENT_RE,
    TRASH_DEFAULT,
)
from .core import Agent, main  # noqa: E402
from .i18n import detect_lang, normalize_lang  # noqa: E402
from .ollama_client import LLMClient  # noqa: E402
from .paths import Workspace  # noqa: E402
from .profiles import PROVIDER_PRESETS, load_profiles, upsert_profile  # noqa: E402
from .schemas import TOOLS  # noqa: E402
from .session import SessionState  # noqa: E402
from .tools.http_client import HttpClient  # noqa: E402
from .tools import ToolContext, ToolRegistry  # noqa: E402
from .guards import GuardRouter  # noqa: E402
from .fast_path import FastPath  # noqa: E402
from .cli import CLIController  # noqa: E402

__all__ = [
    "__version__",
    "Agent",
    "main",
    "TOOLS",
    "Workspace",
    "HttpClient",
    "LLMClient",
    "SessionState",
    "ToolContext",
    "ToolRegistry",
    "GuardRouter",
    "FastPath",
    "CLIController",
    "COMMON_SITES",
    "SEARCH_URLS",
    "TOOL_GROUPS",
    "TOOL_GROUP_RE",
    "TOOL_INTENT_RE",
    "DEFAULT_LANG",
    "DEFAULT_MODEL",
    "OLLAMA_URL",
    "PROFILES_FILE",
    "PROVIDER_PRESETS",
    "AUDIT_LOG",
    "MEMORY_FILE",
    "BOOKMARKS_FILE",
    "HISTORY_FILE",
    "TRASH_DEFAULT",
    "detect_lang",
    "normalize_lang",
    "load_profiles",
    "upsert_profile",
]
