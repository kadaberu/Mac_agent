#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qwen-agent — 终端本地文件与联网助手（CLI 入口）

核心实现已模块化拆分至 qwen_agent/ 包内，本文件保留作为轻量入口与向后兼容导出。
用法：
    python3 agent.py --root ~/项目 "把 work 里的 .md 文件移到 docs/"
    python3 agent.py --root ~/项目          # 进入交互模式
"""

import os
import sys

_BASE_DIR = os.path.dirname(os.path.realpath(__file__))
_VENDOR_DIR = os.path.join(_BASE_DIR, "vendor")
if os.path.isdir(_VENDOR_DIR) and _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

from qwen_agent import (  # noqa: E402
    AUDIT_LOG,
    BOOKMARKS_FILE,
    DEFAULT_MODEL,
    MEMORY_FILE,
    OLLAMA_URL,
    TRASH_DEFAULT,
    Agent,
    main,
)
from qwen_agent.config import COMMON_SITES, SEARCH_URLS, TOOL_GROUP_RE, TOOL_GROUPS, TOOL_INTENT_RE  # noqa: E402
from qwen_agent.schemas import TOOLS  # noqa: E402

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
