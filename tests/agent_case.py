"""Isolated working directory and agent for offline integration tests."""

import os
import tempfile
import unittest
from unittest.mock import patch

from agent import Agent


class AgentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mac-agent-test-")
        self.addCleanup(tmp.cleanup)
        self.tmpdir = tmp.name
        for stub in (
            patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]),
            patch("agent.HttpClient._http_proxy", return_value=""),
            patch("agent.profiles.keychain_get", return_value=""),
            patch("agent.core.DEFAULT_API_KEY", ""),
            patch("agent.tools.system.MEMORY_FILE", os.path.join(self.tmpdir, "memory.md")),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        self.a = Agent(
            self.tmpdir, profiles_file=os.path.join(self.tmpdir, "profiles.json"),
            trash_dir=os.path.join(self.tmpdir, ".trash"), backend="ollama",
            base_url="http://127.0.0.1:11434",
        )
        self.a.runtime.tool_routing = "auto"
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
