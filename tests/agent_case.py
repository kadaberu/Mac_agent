"""Isolated working directory and agent for offline integration tests."""

import os
import tempfile
import unittest

from agent import Agent


class AgentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mac-agent-test-")
        self.addCleanup(tmp.cleanup)
        self.tmpdir = tmp.name
        self.a = Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "profiles.json"))
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
