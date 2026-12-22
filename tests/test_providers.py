"""Offline providers tests."""

import json
import os
import sys
from unittest.mock import patch

from agent_case import AgentCase
import agent as ag


class TestProviders(AgentCase):
    def test_model_environment_and_default(self):
        from agent.config import _env
        with patch.dict(os.environ, {"MAC_AGENT_MODEL": "new-model"}, clear=True):
            self.assertEqual(_env("MODEL", "def"), "new-model")
        with patch.dict(os.environ, {"MAC_AGENT_MODEL": ""}, clear=True):
            self.assertEqual(_env("MODEL", "def"), "def")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_env("MODEL", "def"), "def")

    def test_repl_slash_commands(self):
        self.a.session.messages.append({"role": "user", "content": "hi"})
        self.assertIn("/undo", self.a.cli._handle_slash_command("/help"))
        self.assertEqual(self.a.cli._handle_slash_command("/clear"), "Context cleared.")
        self.assertEqual(len(self.a.session.messages), 1)

        with patch.object(self.a.llm, "_list_models", return_value=["qwen2.5:7b", "qwen2.5:14b"]):
            self.assertIn("qwen2.5:14b", self.a.cli._handle_slash_command("/model qwen2.5:14b"))
            self.assertEqual(self.a.runtime.model, "qwen2.5:14b")
            self.assertIn("not found", self.a.cli._handle_slash_command("/model nonexistent"))

        sub = os.path.join(self.tmpdir, "sub")
        os.makedirs(sub)
        self.assertIn("changed", self.a.cli._handle_slash_command(f"/root {sub}"))
        self.assertEqual(self.a.runtime.root, os.path.realpath(sub))

    def test_profiles_keychain_and_slash_switch(self):
        vault = {}

        def fake_kc_set(name, key):
            vault[name] = key
            return True, ""

        def fake_kc_get(name):
            return vault.get(name, "")

        def fake_kc_del(name):
            vault.pop(name, None)
            return True

        with patch("agent.profiles.keychain_set", side_effect=fake_kc_set), \
             patch("agent.profiles.keychain_get", side_effect=fake_kc_get), \
             patch("agent.profiles.keychain_delete", side_effect=fake_kc_del):
            # Add DeepSeek profile via non-interactive shortcut -> stored in Keychain, never in JSON
            r1 = self.a.cli._handle_slash_command("/profile add deepseek openai https://api.deepseek.com/v1 deepseek-chat sk-test-ds-123")
            self.assertIn("deepseek", r1)
            self.assertEqual(self.a.runtime.backend, "openai")
            self.assertEqual(self.a.runtime.model, "deepseek-chat")
            self.assertEqual(self.a.guards._select_tools("Hello"), ag.TOOLS)
            self.assertEqual(self.a.runtime.api_key, "sk-test-ds-123")
            self.assertEqual(vault["deepseek"], "sk-test-ds-123")

            # Verify plaintext JSON does NOT contain the API key
            with open(self.a.runtime.profiles_file, "r", encoding="utf-8") as fh:
                raw_json = fh.read()
            self.assertNotIn("sk-test-ds-123", raw_json)

            # Add Claude profile and switch back and forth with /use
            r2 = self.a.cli._handle_slash_command("/profile add claude anthropic https://api.anthropic.com claude-sonnet-4-5 sk-ant-999")
            self.assertIn("claude", r2)
            self.assertEqual(self.a.runtime.backend, "anthropic")
            self.assertEqual(self.a.runtime.api_key, "sk-ant-999")

            r3 = self.a.cli._handle_slash_command("/use deepseek")
            self.assertIn("deepseek", r3)
            self.assertEqual(self.a.runtime.backend, "openai")
            self.assertEqual(self.a.runtime.api_key, "sk-test-ds-123")

            listing = self.a.cli._handle_slash_command("/profile")
            self.assertIn("* deepseek", listing)
            self.assertIn("claude", listing)
            self.assertNotIn("sk-test-ds-123", listing)

            # Remove profile deletes Keychain entry and falls back to ollama
            r4 = self.a.cli._handle_slash_command("/profile rm deepseek")
            self.assertIn("Removed", r4)
            self.assertNotIn("deepseek", vault)
            self.assertEqual(self.a.runtime.profile_name, "ollama")
            self.assertEqual(self.a.runtime.backend, "ollama")
            self.assertIsNone(self.a.guards._select_tools("Hello"))

    def test_openai_and_anthropic_protocols_streaming_and_tools(self):
        import io

        class FakeHTTPResp:
            def __init__(self, body_bytes):
                self._buf = io.BytesIO(body_bytes)
            def read(self):
                return self._buf.read()
            def __iter__(self):
                return iter(self._buf)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        # 1) OpenAI-compatible (DeepSeek / OpenAI / Gemini) non-streaming tool call + message conversion
        oa_agent = ag.Agent(
            self.tmpdir,
            profiles_file=os.path.join(self.tmpdir, "p.json"),
            backend="openai",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            api_key="sk-ds",
        )
        captured_oa = {}
        oa_body = json.dumps({
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_abc",
                        "type": "function",
                        "function": {"name": "search_web", "arguments": '{"query": "Tokyo weather"}'},
                    }],
                }
            }]
        }).encode("utf-8")

        def fake_urlopen_oa(req, timeout=180):
            captured_oa["url"] = req.full_url
            captured_oa["auth"] = req.get_header("Authorization")
            captured_oa["body"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResp(oa_body)

        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "check weather"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": {"path": "a.txt"}}}]},
            {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'},
            {"role": "system", "content": "Reply in English"},
        ]
        oa_agent.runtime.tool_routing = "auto"
        with patch.object(oa_agent.llm, "_urlopen_api", side_effect=fake_urlopen_oa):
            resp = oa_agent.llm._chat(msgs, tools=oa_agent.guards._select_tools("Hello"))
        self.assertEqual(captured_oa["body"]["tools"], ag.TOOLS)
        self.assertEqual(captured_oa["url"], "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(captured_oa["auth"], "Bearer sk-ds")
        self.assertEqual(captured_oa["body"]["messages"][0]["role"], "system")
        self.assertIn("Reply in English", captured_oa["body"]["messages"][0]["content"])
        self.assertEqual(resp["message"]["tool_calls"][0]["function"]["name"], "search_web")
        self.assertEqual(resp["message"]["tool_calls"][0]["function"]["arguments"], {"query": "Tokyo weather"})

        # 2) OpenAI SSE streaming
        sse_oa = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"DeepSeek!"}}]}\n\n'
            'data: [DONE]\n\n'
        ).encode("utf-8")
        streamed = []
        with patch.object(oa_agent.llm, "_urlopen_api", return_value=FakeHTTPResp(sse_oa)):
            sresp = oa_agent.llm._chat([{"role": "user", "content": "hi"}], tools=None, stream_cb=streamed.append)
        self.assertEqual("".join(streamed), "Hello DeepSeek!")
        self.assertEqual(sresp["message"]["content"], "Hello DeepSeek!")

        # 3) Anthropic Claude Messages API (non-streaming tool_use + payload structure)
        cl_agent = ag.Agent(
            self.tmpdir,
            profiles_file=os.path.join(self.tmpdir, "p.json"),
            backend="anthropic",
            base_url="https://api.anthropic.com",
            model="claude-sonnet-4-5",
            api_key="sk-ant-test",
        )
        captured_cl = {}
        cl_body = json.dumps({
            "content": [
                {"type": "text", "text": "Checking now."},
                {"type": "tool_use", "id": "toolu_01", "name": "search_web", "input": {"query": "NVDA stock"}},
            ]
        }).encode("utf-8")

        def fake_urlopen_cl(req, timeout=180):
            captured_cl["url"] = req.full_url
            captured_cl["key"] = req.get_header("X-api-key")
            captured_cl["ver"] = req.get_header("Anthropic-version")
            captured_cl["body"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResp(cl_body)

        cl_agent.runtime.tool_routing = "auto"
        with patch.object(cl_agent.llm, "_urlopen_api", side_effect=fake_urlopen_cl):
            cresp = cl_agent.llm._chat(msgs, tools=cl_agent.guards._select_tools("Hello"))
        self.assertEqual([tool["name"] for tool in captured_cl["body"]["tools"]],
                         [tool["function"]["name"] for tool in ag.TOOLS])
        self.assertEqual(captured_cl["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(captured_cl["key"], "sk-ant-test")
        self.assertEqual(captured_cl["ver"], "2023-06-01")
        self.assertIn("Reply in English", captured_cl["body"]["system"])
        self.assertIn("input_schema", captured_cl["body"]["tools"][0])
        self.assertEqual(cresp["message"]["tool_calls"][0]["id"], "toolu_01")
        self.assertEqual(cresp["message"]["tool_calls"][0]["function"]["arguments"], {"query": "NVDA stock"})

        # 4) Anthropic SSE streaming
        sse_cl = (
            'event: content_block_delta\n'
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi "}}\n\n'
            'event: content_block_delta\n'
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Claude!"}}\n\n'
        ).encode("utf-8")
        cl_streamed = []
        with patch.object(cl_agent.llm, "_urlopen_api", return_value=FakeHTTPResp(sse_cl)):
            csresp = cl_agent.llm._chat([{"role": "user", "content": "hi"}], tools=None, stream_cb=cl_streamed.append)
        self.assertEqual("".join(cl_streamed), "Hi Claude!")
        self.assertEqual(csresp["message"]["content"], "Hi Claude!")
