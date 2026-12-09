#!/usr/bin/env python3
"""Regression tests for explicit session state and script-friendly execution."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import agent as ag
from agent.cli import run_cli
from agent.session import SessionState


class TestSessionState(unittest.TestCase):
    def test_sensitive_taint_survives_turn_and_clear(self):
        state = SessionState(messages=[{"role": "system", "content": "system"}])
        state.begin_turn("read credentials")
        state.mark_sensitive_read()
        state.begin_turn("search the web")
        self.assertTrue(state.turn_read_sensitive)
        state.clear_context([{"role": "system", "content": "system"}])
        state.begin_turn("ordinary chat")
        self.assertFalse(state.turn_read_sensitive)

    def test_taint_is_recomputed_after_sensitive_record_is_evicted(self):
        state = SessionState(
            messages=[
                {"role": "system", "content": "system"},
                {"role": "tool", "content": "secret", "_sensitive_read": True},
            ],
            sensitive_taint=True,
        )
        state.begin_turn("next")
        self.assertTrue(state.turn_read_sensitive)
        state.messages = [{"role": "system", "content": "system"}]
        state.recompute_sensitive_taint()
        state.begin_turn("ordinary")
        self.assertFalse(state.turn_read_sensitive)

    def test_sensitive_assistant_context_keeps_taint_after_tool_record_eviction(self):
        state = SessionState(
            messages=[
                {"role": "system", "content": "system"},
                {"role": "assistant", "content": "secret summary", "_sensitive_context": True},
            ],
        )
        state.recompute_sensitive_taint()
        state.begin_turn("search the web")
        self.assertTrue(state.turn_read_sensitive)


class TestAgentSessionAndRecovery(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory(prefix="mac-agent-session-")
        self.agent = ag.Agent(
            self.tmpdir.name,
            profiles_file=os.path.join(self.tmpdir.name, "profiles.json"),
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_sensitive_read_taint_crosses_run_turn_and_clear(self):
        secret = os.path.join(self.tmpdir.name, ".env")
        with open(secret, "w", encoding="utf-8") as fh:
            fh.write("TOKEN=secret")
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "read_file", "arguments": {"path": ".env"}}
            }]}},
            {"message": {"content": "Read the file."}},
        ]
        with patch.object(self.agent, "_chat", side_effect=responses), patch.object(self.agent, "_ask", return_value=True):
            self.agent.run_turn("read my .env file")
        self.assertTrue(self.agent.session.sensitive_taint)
        self.agent._reset_turn_security_state("search the web")
        self.assertTrue(self.agent._turn_read_sensitive)
        self.agent._handle_slash_command("/clear")
        self.agent._reset_turn_security_state("ordinary chat")
        self.assertFalse(self.agent._turn_read_sensitive)

    def test_tool_turn_final_reply_uses_stream_callback(self):
        callback_seen = []
        callback_stdout = []
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "fetch_web", "arguments": {"url": "https://example.com"}}
            }]}},
            {"message": {"content": "Verified page summary."}},
        ]

        def fake_chat(_messages, tools=None, stream_cb=None):
            callback_seen.append(stream_cb is not None)
            response = responses.pop(0)
            if stream_cb is not None and response["message"].get("content"):
                stream_cb("Verified ")
                callback_stdout.append(output.getvalue())
                stream_cb("page summary.")
                callback_stdout.append(output.getvalue())
            return response

        with patch.object(self.agent, "_chat", side_effect=fake_chat), patch.object(
            self.agent,
            "_execute_tools",
            return_value=[{"url": "https://example.com", "content": "real page text"}],
        ), redirect_stdout(io.StringIO()) as output:
            reply = self.agent.run_turn("open the page and summarize it", stream=True)
        self.assertEqual(reply, "Verified page summary.")
        self.assertEqual(callback_seen, [True, True])
        self.assertIn("Agent> Verified ", callback_stdout[0])
        self.assertIn("page summary.", callback_stdout[1])
        self.assertIn("Agent>", output.getvalue())
        self.assertTrue(self.agent._last_streamed)

    def test_keyboard_interrupt_rolls_back_current_turn(self):
        with patch.object(self.agent, "_chat", side_effect=KeyboardInterrupt):
            reply = self.agent.run_turn("read something")
        self.assertEqual(reply, "")
        self.assertTrue(self.agent._turn_interrupted)
        self.assertEqual(self.agent.messages[0]["role"], "system")
        self.assertEqual(len(self.agent.messages), 1)

    def test_keyboard_interrupt_restores_snapshot_after_trim(self):
        original = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "old answer"},
        ]
        original.extend({"role": "user", "content": "x" * 12000} for _ in range(5))
        self.agent.messages = original
        snapshot = list(self.agent.messages)
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "fetch_web", "arguments": {"url": "https://example.com"}}
            }]}},
            KeyboardInterrupt(),
        ]

        def fake_chat(*_args, **_kwargs):
            response = responses.pop(0)
            if isinstance(response, BaseException):
                raise response
            return response

        with patch.object(self.agent, "_chat", side_effect=fake_chat), patch.object(
            self.agent,
            "_execute_tools",
            return_value=[{"url": "https://example.com", "content": "page"}],
        ):
            self.agent.run_turn("open the page", stream=False)
        self.assertEqual(self.agent.messages, snapshot)
        self.assertFalse(any(message.get("tool_calls") for message in self.agent.messages))

    def test_security_metadata_is_not_sent_to_provider(self):
        message = {"role": "tool", "content": "secret", "_sensitive_read": True}
        self.agent.messages.append(message)
        outgoing = self.agent._messages_for_model(self.agent.messages)
        self.assertIn("_sensitive_read", self.agent.messages[-1])
        self.assertNotIn("_sensitive_read", outgoing[-1])

    def test_non_interactive_write_is_cancelled_without_prompt(self):
        self.agent._non_interactive = True
        with patch("builtins.input", side_effect=AssertionError("pipeline must not prompt")):
            result = self.agent.execute_tool(
                "write_file", {"path": "created.txt", "content": "data"}
            )
        self.assertTrue(result.get("cancelled"))
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir.name, "created.txt")))


class TestScriptCLI(unittest.TestCase):
    def test_json_one_shot_and_piped_input(self):
        created = []

        class FakeAgent:
            def __init__(self, *args, **kwargs):
                self._non_interactive = False
                self._turn_interrupted = False
                self._last_streamed = False
                self.active_lang = "en"
                self.lang_pref = "auto"
                self.ask_result = None
                created.append(self)

            def check_model(self):
                return None

            def run_turn(self, text, stream=False):
                self.received = text
                self.stream = stream
                return "ok"

        old_argv = sys.argv
        try:
            sys.argv = ["agent", "--json", "summarize"]
            with patch("agent.cli.sys.stdin", io.StringIO("line one\n")), redirect_stdout(io.StringIO()) as output:
                run_cli(FakeAgent)
        finally:
            sys.argv = old_argv
        payload = json.loads(output.getvalue())
        self.assertEqual(payload, {"ok": True, "reply": "ok"})
        self.assertIn("summarize", created[0].received)
        self.assertIn("line one", created[0].received)
        self.assertFalse(created[0].stream)
        self.assertTrue(created[0]._non_interactive)

    def test_json_tty_mode_is_non_interactive_and_stdout_is_json(self):
        created = []

        class TTYInput(io.StringIO):
            def isatty(self):
                return True

        class FakeAgent:
            def __init__(self, *args, **kwargs):
                self._non_interactive = False
                self._turn_interrupted = False
                self._last_streamed = False
                self.active_lang = "en"
                self.lang_pref = "auto"
                created.append(self)

            def check_model(self):
                return None

            def run_turn(self, text, stream=False):
                self.received = text
                self.stream = stream
                self.ask_result = self._ask(["write"])
                return "json-ok"

            def _ask(self, _steps):
                return False if self._non_interactive else True

        old_argv = sys.argv
        try:
            sys.argv = ["agent", "--json", "summarize"]
            with patch("agent.cli.sys.stdin", TTYInput()), redirect_stdout(io.StringIO()) as output:
                run_cli(FakeAgent)
        finally:
            sys.argv = old_argv
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "reply": "json-ok"})
        self.assertTrue(created[0]._non_interactive)
        self.assertFalse(created[0].ask_result)
        self.assertFalse(created[0].stream)


class TestLocaleAndStreamingPolish(unittest.TestCase):
    def test_traditional_chinese_and_shared_kanji_detection(self):
        for text in ("保存文件", "保存檔案", "幫我設定一下翻譯", "匯率換算", "現在時刻", "開啟下載資料夾"):
            self.assertEqual(ag.detect_lang(text), "zh", msg=text)
        for text in ("東京天気", "日経株価", "書類検索", "履歴削除", "翻訳", "東京の今の天気は？"):
            self.assertEqual(ag.detect_lang(text), "ja", msg=text)
        self.assertEqual(ag.normalize_lang("zh-hk"), "zh")
        self.assertEqual(ag.normalize_lang("繁體中文"), "zh")
        self.assertIn("繁體", ag.i18n.lang_system_hint("zh"))

    def test_traditional_chinese_user_folder_aliases(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-trad-") as tmpdir:
            agent = ag.Agent(tmpdir, profiles_file=os.path.join(tmpdir, "profiles.json"))
            home = os.path.realpath(os.path.expanduser("~"))
            self.assertEqual(agent._resolve("下載/demo.txt"), os.path.join(home, "Downloads", "demo.txt"))
            self.assertEqual(agent._resolve("文檔/demo.txt"), os.path.join(home, "Documents", "demo.txt"))
            self.assertEqual(agent._resolve("圖片/demo.png"), os.path.join(home, "Pictures", "demo.png"))

    def test_stream_prefix_holds_partial_tool_call_tag_and_json_fence(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-stream-") as tmpdir:
            agent = ag.Agent(tmpdir, profiles_file=os.path.join(tmpdir, "profiles.json"))
            self.assertFalse(agent._stream_prefix_safe("<", ["fetch_web"]))
            self.assertFalse(agent._stream_prefix_safe("<tool_", ["fetch_web"]))
            self.assertFalse(agent._stream_prefix_safe("`", ["fetch_web"]))
            self.assertFalse(agent._stream_prefix_safe("```", ["fetch_web"]))
            self.assertTrue(agent._stream_prefix_safe("Verified ", ["fetch_web"]))


if __name__ == "__main__":
    unittest.main()
