#!/usr/bin/env python3
"""Tests for the explicitly composed infrastructure services."""

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from agent import Agent
from agent.ollama_client import LLMClient
from agent.paths import Workspace
from agent.runtime import RuntimeConfig
from agent.session import SessionState
from agent.tools.http_client import HttpClient


class TestInfrastructureComponents(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="mac-agent-infra-")
        self.root = os.path.realpath(self.tempdir.name)
        self.session = SessionState()
        self.config = RuntimeConfig(
            root=self.root,
            allowed_roots=[self.root],
            trash_dir=os.path.join(self.root, "trash"),
            audit_log=os.path.join(self.root, "audit.log"),
            profile_name="local",
            backend="ollama",
            base_url="http://127.0.0.1:11434",
            model="test-model",
        )
        self.workspace = Workspace(self.session, self.config)
        self.http = HttpClient(self.session, self.workspace, self.config)
        self.llm = LLMClient(self.config, self.http)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_workspace_is_standalone_and_enforces_write_scope(self):
        target = os.path.join(os.path.dirname(self.root), "outside-workspace.txt")
        with self.assertRaisesRegex(ValueError, "outside allowed write scope"):
            self.workspace._resolve(target, write=True)

        self.session.non_interactive = True
        with patch("builtins.input", side_effect=AssertionError("must not prompt")):
            self.assertFalse(self.workspace._ask(["confirm operation"]))

    def test_confirmation_audits_denial_once_and_defers_success_to_caller(self):
        confirm = self.workspace._confirm_or_cancel
        args = {"path": "note.txt"}
        with patch.object(self.workspace, "_ask", return_value=True) as ask:
            self.assertIsNone(confirm("write_file", args, "Write note.txt"))
            ask.assert_called_once_with(["Write note.txt"])
        self.assertFalse(os.path.exists(self.config.audit_log))
        self.session.non_interactive = True
        with patch("builtins.input") as prompt, patch("sys.stdout") as stdout:
            result = confirm("write_file", args, ["Write note.txt"], error="Denied")
        prompt.assert_not_called()
        stdout.write.assert_not_called()
        self.assertEqual(result, {"cancelled": True, "error": "Denied"})
        with open(self.config.audit_log, encoding="utf-8") as log:
            record = json.load(log)
        self.assertFalse(record["confirmed"])
        self.assertEqual((record["tool"], record["args"], record["result"]), ("write_file", args, result))
        self.assertNotIn("undo", record)

    def test_http_client_uses_shared_security_state_and_workspace_audit(self):
        self.session.turn_read_sensitive = True
        self.session.turn_user_text = "read a credential file"
        self.session.non_interactive = True
        result = self.http._guard_exfiltration(
            "https://example.org/?q=credential", "fetch_web"
        )
        self.assertTrue(result["cancelled"])
        self.assertFalse(self.http._validate_public_http_url("http://127.0.0.1/")[0])
        with open(self.config.audit_log, encoding="utf-8") as audit_file:
            audit = audit_file.read()
        self.assertIn('"tool": "fetch_web"', audit)
        self.assertIn("credential", audit)

        response = MagicMock(
            returncode=0,
            stdout=(
                b"redirect body\n__HTTP_CODE__:302\n"
                b"__REDIRECT_URL__:http://127.0.0.1/private"
            ),
        )
        public_dns = [(2, 1, 6, "", ("93.184.216.34", 0))]
        with patch("socket.getaddrinfo", return_value=public_dns), patch(
            "agent.tools.http_client.subprocess.run", return_value=response
        ) as curl:
            fetched = self.http._curl_once(
                "https://public.example/start", 5, 1024, None, ""
            )
        self.assertIsNone(fetched)
        curl.assert_called_once()

    def test_llm_client_reads_provider_and_language_settings_live(self):
        self.config.backend = "openai"
        self.config.base_url = "https://api.example.test/v1"
        self.config.model = "model-one"
        self.config.api_key = "key-one"
        self.session.active_lang = "ja"

        self.assertEqual(self.llm._current_backend(), "openai")
        self.assertEqual(self.llm._current_base_url(), "https://api.example.test/v1")
        self.assertEqual(self.llm._current_api_key(), "key-one")
        self.assertEqual(self.http._accept_language_header(), "ja-JP,ja;q=0.9,en;q=0.8")

        with patch.object(self.llm, "_chat_openai", return_value={"backend": "openai"}) as chat:
            result = self.llm._chat([], tools=None)
        self.assertEqual(result, {"backend": "openai"})
        chat.assert_called_once_with([], tools=None, stream_cb=None)

        self.config.backend = "anthropic"
        with patch.object(self.llm, "_chat_anthropic", return_value={"backend": "anthropic"}) as chat:
            result = self.llm._chat([], tools=None)
        self.assertEqual(result, {"backend": "anthropic"})
        chat.assert_called_once_with([], tools=None, stream_cb=None)

    def test_agent_and_services_share_runtime_configuration(self):
        subdir = os.path.join(self.root, "nested")
        os.mkdir(subdir)
        agent = Agent(
            self.root,
            api_key="test",
            profiles_file=os.path.join(self.root, "profiles.json"),
        )
        self.assertNotIsInstance(agent, Workspace)
        self.assertNotIsInstance(agent, HttpClient)
        self.assertNotIsInstance(agent, LLMClient)
        self.assertIs(agent.workspace.session, agent.session)
        self.assertIs(agent.http.workspace, agent.workspace)
        self.assertIs(agent.llm.config, agent.runtime)

        agent.runtime.model = "updated-model"
        agent.session.active_lang = "zh"
        self.assertEqual(agent.llm.config.model, "updated-model")
        self.assertEqual(agent.http._accept_language_header(), "zh-CN,zh;q=0.9,en;q=0.8")

        agent.cli._handle_slash_command(f"/root {subdir}")
        self.assertEqual(agent.workspace.config.root, os.path.realpath(subdir))
        self.assertEqual(agent.workspace.config.allowed_roots[0], os.path.realpath(subdir))


if __name__ == "__main__":
    unittest.main()
