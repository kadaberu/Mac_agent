#!/usr/bin/env python3
"""Independent component checks for the final explicit-composition step."""

import os
import tempfile
import unittest
from unittest.mock import patch

from agent import Agent
from agent.cli import CLIController
from agent.fast_path import FastPath
from agent.guards import GuardRouter
from agent.runtime import RuntimeConfig
from agent.session import SessionState


class TestStep4Composition(unittest.TestCase):
    def test_agent_is_zero_mixin_and_exposes_three_coordinators(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-step4-") as root:
            profiles = os.path.join(root, "profiles.json")
            agent = Agent(root, profiles_file=profiles)

        self.assertEqual(Agent.__mro__, (Agent, object))
        self.assertEqual(GuardRouter.__mro__, (GuardRouter, object))
        self.assertIsInstance(agent.guards, GuardRouter)
        self.assertIsInstance(agent.fast_path, FastPath)
        self.assertIsInstance(agent.cli, CLIController)
        self.assertIs(agent.guards.session, agent.session)
        self.assertIs(agent.fast_path.session, agent.session)
        self.assertIs(agent.cli.session, agent.session)
        self.assertIs(agent.fast_path.runtime, agent.runtime)
        self.assertIs(agent.cli.runtime, agent.runtime)

    def test_guard_router_trim_recomputes_sensitive_taint_directly(self):
        session = SessionState(
            messages=[
                {"role": "system", "content": "system"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": "c1"}],
                    "_sensitive_context": True,
                },
                {"role": "tool", "tool_call_id": "c1", "_sensitive_read": True},
                {"role": "user", "content": "keep this"},
                {"role": "assistant", "content": "sensitive summary", "_sensitive_context": True},
            ],
            sensitive_taint=True,
        )
        router = GuardRouter(session, registry=object())
        with patch("agent.guards.MAX_TOTAL_CHARS", 1), patch.object(
            session,
            "recompute_sensitive_taint",
            wraps=session.recompute_sensitive_taint,
        ) as recompute:
            router._trim()

        recompute.assert_called_once_with()
        self.assertTrue(session.sensitive_taint)
        self.assertTrue(any(message.get("_sensitive_context") for message in session.messages))

    def test_fast_path_uses_explicit_services_and_syncs_language(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-step4-fast-") as root:
            agent = Agent(root, profiles_file=os.path.join(root, "profiles.json"))
            fast = FastPath(agent.session, agent.runtime, agent.http, agent.tools)
            with patch.object(
                fast,
                "execute_tool",
                return_value={"ok": True, "url": "https://example.com"},
            ) as execute:
                reply = fast._try_fast_path("https://example.com")

        self.assertIsInstance(reply, str)
        self.assertTrue(reply)
        self.assertEqual(agent.session.active_lang, "en")
        execute.assert_called_once_with("open_url", {"url": "https://example.com"})

    def test_cli_controller_slash_commands_update_shared_state(self):
        session = SessionState()
        with tempfile.TemporaryDirectory(prefix="mac-agent-step4-cli-") as root:
            target = os.path.join(root, "nested")
            os.mkdir(target)
            runtime = RuntimeConfig(
                root=root,
                allowed_roots=[root, os.path.expanduser("~")],
                profiles_file=os.path.join(root, "profiles.json"),
            )
            controller = CLIController(
                session,
                runtime,
                callbacks={"_system_prompt": lambda: "system prompt"},
            )

            self.assertTrue(controller._handle_slash_command("/lang ja"))
            self.assertEqual(session.lang_pref, "ja")
            self.assertEqual(session.active_lang, "ja")

            self.assertTrue(controller._handle_slash_command("/root " + target))
            self.assertEqual(runtime.root, os.path.realpath(target))
            self.assertIn(os.path.realpath(target), runtime.allowed_roots)

            session.messages = [{"role": "system", "content": "old"}]
            session.mark_sensitive_read()
            controller.callbacks["_load_memory"] = lambda: ""
            controller.callbacks["_clear_context"] = lambda: session.clear_context(
                [{"role": "system", "content": "system prompt"}]
            )
            controller._handle_slash_command("/clear")
            self.assertFalse(session.sensitive_taint)
            self.assertEqual(len(session.messages), 1)

            session.turn_interrupted = True
            self.assertTrue(controller._turn_interrupted)
            controller._turn_interrupted = False
            self.assertFalse(session.turn_interrupted)


if __name__ == "__main__":
    unittest.main()

