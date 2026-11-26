#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mac Agent — Local terminal file & web assistant (CLI entry point).

Core implementation lives in the `agent/` package; this file serves as the
lightweight executable entry point.
Usage:
    python3 agent.py --root ~/Projects "move all .md files in docs to archive/"
    python3 agent.py --root ~/Projects          # interactive mode
"""

import os
import sys

_BASE_DIR = os.path.dirname(os.path.realpath(__file__))
_VENDOR_DIR = os.path.join(_BASE_DIR, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

from agent import (  # noqa: E402
    AUDIT_LOG,
    BOOKMARKS_FILE,
    COMMON_SITES,
    DEFAULT_MODEL,
    MEMORY_FILE,
    OLLAMA_URL,
    SEARCH_URLS,
    TOOL_GROUP_RE,
    TOOL_GROUPS,
    TOOL_INTENT_RE,
    TOOLS,
    TRASH_DEFAULT,
    Agent,
    main,
)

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
    "TRASH_DEFAULT",
]

if __name__ == "__main__":
    main()
