#!/usr/bin/env python3
"""Contract checks and standalone tests for the explicit tool registry."""

import os
import tempfile
import unittest
from unittest.mock import patch

from agent import Agent
from agent.config import CORE_TOOL_NAMES, TOOL_GROUPS, TOOL_PACKS
from agent.schemas import TOOLS
from agent.session import SessionState
from agent.runtime import RuntimeConfig
from agent.paths import Workspace
from agent.tools import (
    PARALLEL_TOOLS,
    ToolContext,
    ToolDispatcherMixin,
    ToolRegistry,
    _ALWAYS_PARALLEL_TOOLS,
    _CONDITIONAL_PARALLEL_RULES,
    _LEGACY_TOOL_ALIASES,
    AppleProductivityMixin,
    BrowserToolsMixin,
    DocumentToolsMixin,
    FileToolsMixin,
    HttpClientMixin,
    MacControlMixin,
    SystemToolsMixin,
    VideoToolsMixin,
    WebSearchMixin,
    WebToolsMixin,
)
from agent.tools.http_client import HttpClient


class TestToolRegistryContracts(unittest.TestCase):
    def test_schemas_aliases_parallel_rules_and_packs_stay_in_sync(self):
        schema_names = {tool["function"]["name"] for tool in TOOLS}
        self.assertEqual(len(schema_names), 39)
        self.assertEqual(schema_names, set(ToolRegistry.registered_tool_names()))
        with tempfile.TemporaryDirectory(prefix="mac-agent-registry-contract-") as root:
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"))
            for name, method_name in ToolRegistry.HANDLER_METHODS.items():
                self.assertIn(name, schema_names)
                self.assertTrue(method_name.startswith("_tool_"))
                self.assertTrue(callable(getattr(agent.tools.handlers, method_name)))

        self.assertTrue(all(target in schema_names for target, _args in _LEGACY_TOOL_ALIASES.values()))
        self.assertTrue(_ALWAYS_PARALLEL_TOOLS <= schema_names)
        self.assertTrue(set(_CONDITIONAL_PARALLEL_RULES) <= schema_names)
        self.assertEqual(PARALLEL_TOOLS, set(_ALWAYS_PARALLEL_TOOLS) | set(_CONDITIONAL_PARALLEL_RULES))
        self.assertTrue(set(CORE_TOOL_NAMES) <= schema_names)
        self.assertEqual(len(CORE_TOOL_NAMES), len(set(CORE_TOOL_NAMES)))
        for pack_names in TOOL_PACKS.values():
            self.assertTrue(set(pack_names) <= schema_names)
        for group_names in TOOL_GROUPS.values():
            self.assertTrue(set(group_names) <= schema_names)

    def test_agent_no_longer_inherits_tool_mixins(self):
        tool_mixins = (
            ToolDispatcherMixin,
            FileToolsMixin,
            DocumentToolsMixin,
            SystemToolsMixin,
            BrowserToolsMixin,
            WebToolsMixin,
            WebSearchMixin,
            VideoToolsMixin,
            AppleProductivityMixin,
            MacControlMixin,
            HttpClientMixin,
        )
        with tempfile.TemporaryDirectory(prefix="mac-agent-contract-") as root:
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"))
            for mixin in tool_mixins:
                self.assertFalse(issubclass(Agent, mixin), mixin.__name__)
                self.assertNotIsInstance(agent, mixin)
        self.assertIsInstance(agent.tools, ToolRegistry)

    def test_agent_memory_and_tool_memory_share_one_value(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-memory-contract-") as root:
            memory_path = os.path.join(root, "memory.md")
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"))
            agent.audit_log = os.path.join(root, "audit.log")
            with patch("agent.tools.system.MEMORY_FILE", memory_path):
                result = agent.execute_tool("remember", {"content": "Use concise replies"})
                self.assertTrue(result["ok"])
                self.assertEqual(agent.memory, agent.tool_context.memory)
                self.assertEqual(agent._handle_slash_command("/memory"), agent.memory)
                agent._handle_slash_command("/clear")
                self.assertEqual(agent.memory, agent.tool_context.memory)
                self.assertEqual(len(agent.messages), 1)


class TestStandaloneToolRegistry(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="mac-agent-tool-context-")
        self.root = os.path.realpath(self.tempdir.name)
        self.session = SessionState()
        self.runtime = RuntimeConfig(
            root=self.root,
            allowed_roots=[self.root],
            trash_dir=os.path.join(self.root, "Trash"),
            audit_log=os.path.join(self.root, "audit.log"),
            memory="",
        )
        self.workspace = Workspace(self.session, self.runtime)
        self.http = HttpClient(self.session, self.workspace, self.runtime)
        self.context = ToolContext(self.session, self.runtime, self.workspace, self.http)
        self.registry = ToolRegistry(self.context)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_independent_dispatch_uses_context_state_and_workspace_guards(self):
        with open(os.path.join(self.root, "note.txt"), "w", encoding="utf-8") as file_obj:
            file_obj.write("tool context is active")
        self.session.begin_turn("read note.txt")
        result = self.registry.execute_tool("read_file", {"path": "note.txt"})
        self.assertEqual(result["content"], "tool context is active")
        self.assertTrue(self.session.turn_read_local)

        self.session.non_interactive = True
        write_result = self.registry.execute_tool(
            "write_file", {"path": "created.txt", "content": "blocked"}
        )
        self.assertTrue(write_result.get("cancelled"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "created.txt")))

    def test_memory_and_sensitive_message_updates_share_context_state(self):
        memory_path = os.path.join(self.root, "memory.md")
        with patch("agent.tools.system.MEMORY_FILE", memory_path):
            result = self.registry.execute_tool("remember", {"content": "Keep this preference"})
        self.assertTrue(result["ok"])
        self.assertIs(self.context.runtime, self.runtime)
        self.assertIn("Keep this preference", self.runtime.memory)
        self.assertEqual(self.registry.handlers.memory, self.runtime.memory)

        self.session.mark_sensitive_read()
        self.context._append_message({"role": "assistant", "content": "private summary"})
        self.assertTrue(self.session.messages[-1]["_sensitive_context"])

    def test_sensitive_read_via_registry_arms_session_taint_and_assistant_context(self):
        secret = os.path.join(self.root, ".env")
        with open(secret, "w", encoding="utf-8") as file_obj:
            file_obj.write("API_KEY=super-secret")

        self.session.begin_turn("read .env")
        with patch.object(self.workspace, "_ask", return_value=True):
            result = self.registry.execute_tool("read_file", {"path": ".env"})
        self.assertTrue(result.get("_sensitive_read"))
        self.assertTrue(self.session.sensitive_taint)
        self.assertTrue(self.session.current_turn_sensitive)
        self.assertTrue(self.session.turn_read_sensitive)

        agent = Agent(self.root, profiles_file=os.path.join(self.root, "profiles.json"))
        agent.audit_log = os.path.join(self.root, "agent-audit.log")
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "read_file", "arguments": {"path": ".env"}}
            }]}},
            {"message": {"content": "API_KEY is super-secret."}},
        ]
        with patch.object(agent, "_chat", side_effect=responses), patch.object(agent, "_ask", return_value=True):
            agent.run_turn("read my .env file")
        self.assertTrue(agent.session.sensitive_taint)
        self.assertTrue(agent.messages[-1].get("_sensitive_context"))


if __name__ == "__main__":
    unittest.main()
