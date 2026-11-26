"""qwen_agent — Local macOS AI terminal assistant powered by Ollama."""

from .config import (
    AUDIT_LOG,
    BOOKMARKS_FILE,
    DEFAULT_MODEL,
    MEMORY_FILE,
    OLLAMA_URL,
    TRASH_DEFAULT,
)
from .core import Agent, main

__all__ = [
    "Agent",
    "main",
    "DEFAULT_MODEL",
    "OLLAMA_URL",
    "AUDIT_LOG",
    "MEMORY_FILE",
    "BOOKMARKS_FILE",
    "TRASH_DEFAULT",
]
