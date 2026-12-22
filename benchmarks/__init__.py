"""Isolated benchmarks for Mac_agent. Run with python3 -m benchmarks."""

from contextlib import contextmanager
import os
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORPUS_VERSION = 2


@contextmanager
def isolated_agent(directory):
    """Bind home and private state before Agent loads its prompt or provider."""
    from agent import Agent

    base = Path(directory).resolve()
    root = base / "work"
    root.mkdir()
    with patch.dict(os.environ, HOME=str(base)), \
         patch("agent.tools.system.MEMORY_FILE", str(base / "memory.md")), \
         patch("agent.tools.macos_native.HELPER_BIN_DIR", str(base / "bin")), \
         patch("agent.core.resolve_api_key", return_value=("", "none")):
        agent = Agent(str(root), profile="ollama", backend="ollama", base_url="http://127.0.0.1:11434",
                      profiles_file=str(base / "profiles.json"), trash_dir=str(base / "Trash"), lang="auto")
        agent.runtime.audit_log = str(base / "audit.log")
        agent.runtime.allowed_roots = [str(root)]
        agent.runtime.tool_routing = "auto"
        agent.session.non_interactive = True
        yield agent
