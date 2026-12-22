#!/usr/bin/env python3
"""Contract checks and standalone tests for the explicit tool registry."""

import os
import tempfile
import unittest
from unittest.mock import patch

from agent import Agent
from agent.config import CORE_TOOL_NAMES, TOOL_PACKS
from agent.schemas import TOOLS
from agent.session import SessionState
from agent.runtime import RuntimeConfig
from agent.paths import Workspace
from agent.tools import (
    PARALLEL_TOOLS,
    ToolContext,
    ToolRegistry,
    _ALWAYS_PARALLEL_TOOLS,
    _CONDITIONAL_PARALLEL_RULES,
)
from agent.tools.http_client import HttpClient


class TestToolRegistryContracts(unittest.TestCase):
    def test_schemas_parallel_rules_and_packs_stay_in_sync(self):
        schema_names = {tool["function"]["name"] for tool in TOOLS}
        self.assertEqual(len(schema_names), 39)
        self.assertEqual(len(TOOLS), len(schema_names))
        self.assertEqual(schema_names, set(ToolRegistry.registered_tool_names()))
        with tempfile.TemporaryDirectory(prefix="mac-agent-registry-contract-") as root:
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"), api_key="test")
            for name, method_name in ToolRegistry.HANDLER_METHODS.items():
                self.assertIn(name, schema_names)
                self.assertTrue(method_name.startswith("_tool_"))
                self.assertTrue(callable(getattr(agent.tools.handlers, method_name)))

        self.assertTrue(_ALWAYS_PARALLEL_TOOLS <= schema_names)
        self.assertTrue(set(_CONDITIONAL_PARALLEL_RULES) <= schema_names)
        self.assertEqual(PARALLEL_TOOLS, set(_ALWAYS_PARALLEL_TOOLS) | set(_CONDITIONAL_PARALLEL_RULES))
        self.assertTrue(set(CORE_TOOL_NAMES) <= schema_names)
        self.assertEqual(len(CORE_TOOL_NAMES), len(set(CORE_TOOL_NAMES)))
        self.assertEqual(set(TOOL_PACKS), {"files", "documents", "safari", "web", "video", "system", "apple"})
        self.assertEqual(set().union(*TOOL_PACKS.values()), schema_names - {"load_tools"})
        for pack, names in TOOL_PACKS.items():
            loaded = agent.tools.execute_tool("load_tools", {"pack": pack})
            self.assertEqual(loaded["loaded_tools"], names)
            self.assertEqual(len(set(names)), len(names))

    def test_components_do_not_forward_missing_attributes(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-contract-") as root:
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"), api_key="test")
            self.assertIsInstance(agent.tools, ToolRegistry)
            for obj in (agent, agent.workspace, agent.http, agent.llm, agent.cli,
                        agent.guards, agent.fast_path, agent.tools, agent.tools.handlers,
                        agent.tool_context):
                with self.subTest(component=type(obj).__name__):
                    self.assertNotIn("__getattr__", vars(type(obj)))
                    self.assertIs(type(obj).__setattr__, object.__setattr__)
                    self.assertIs(type(obj).__getattribute__, object.__getattribute__)

    def test_agent_memory_and_tool_memory_share_one_value(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-memory-contract-") as root:
            memory_path = os.path.join(root, "memory.md")
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"), api_key="test")
            agent.runtime.audit_log = os.path.join(root, "audit.log")
            with patch("agent.tools.system.MEMORY_FILE", memory_path):
                result = agent.tools.execute_tool("remember", {"content": "Use concise replies"})
                self.assertTrue(result["ok"])
                self.assertEqual(agent.runtime.memory, agent.tool_context.runtime.memory)
                self.assertEqual(agent.cli._handle_slash_command("/memory"), agent.runtime.memory)
                agent.cli._handle_slash_command("/clear")
                self.assertEqual(agent.runtime.memory, agent.tool_context.runtime.memory)
                self.assertEqual(len(agent.session.messages), 1)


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

    def test_retired_tool_is_not_dispatched(self):
        with patch.object(self.registry.handlers, "_tool_finder") as finder:
            result = self.registry.execute_tool("finder_selection", {})
        self.assertIn("Unknown tool", result["error"])
        finder.assert_not_called()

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
        self.assertEqual(self.registry.handlers.context.runtime.memory, self.runtime.memory)

        self.session.mark_sensitive_read()
        self.context.session.append_message({"role": "assistant", "content": "private summary"})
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

        agent = Agent(self.root, profiles_file=os.path.join(self.root, "profiles.json"), api_key="test")
        agent.runtime.audit_log = os.path.join(self.root, "agent-audit.log")
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "read_file", "arguments": {"path": ".env"}}
            }]}},
            {"message": {"content": "API_KEY is super-secret."}},
        ]
        with patch.object(agent.llm, "_chat", side_effect=responses), patch.object(agent.workspace, "_ask", return_value=True):
            agent.run_turn("read my .env file")
        self.assertTrue(agent.session.sensitive_taint)
        self.assertTrue(agent.session.messages[-1].get("_sensitive_context"))


if __name__ == "__main__":
    unittest.main()
