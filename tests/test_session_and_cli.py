#!/usr/bin/env python3
"""Regression tests for explicit session state and script-friendly execution."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import agent as ag
from agent_case import AgentCase
from agent.cli import run_cli
from agent.session import SessionState


class TestSessionState(unittest.TestCase):
    def test_sensitive_taint_survives_turn_and_clear(self):
        state = SessionState(messages=[{"role": "system", "content": "system"}])
        state.begin_turn("read credentials")
        state.mark_sensitive_read()
        state.begin_turn("search the web")
        self.assertTrue(state.turn_read_sensitive)
        state.last_streamed = True
        state.clear_context([{"role": "system", "content": "system"}])
        self.assertFalse(state.last_streamed)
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


class TestAgentSessionAndRecovery(AgentCase):
    def test_full_tools_streams_examples_before_response_finishes(self):
        self.a.runtime.tool_routing = "full"
        prefix = "Here is a short example."
        examples = [
            '```json\n{"ok": true, "results": []}\n```',
            "![Example](https://example.org/demo.png)",
            "Next, I will write a paragraph.",
            '{"name":"read_file","arguments":{"path":"example.txt"}}',
        ]
        for example in examples:
            def reply(messages, tools, stream_cb):
                self.assertEqual(len(tools), 39)
                stream_cb(prefix[:8])
                self.assertEqual(out.getvalue(), "")
                stream_cb(prefix[8:])
                self.assertEqual(out.getvalue(), "Agent> " + prefix)
                stream_cb(example)
                self.assertTrue(out.getvalue().endswith(example))
                return {"message": {"content": prefix + example}}

            with self.subTest(example=example), redirect_stdout(io.StringIO()) as out, \
                 patch.object(self.a.llm, "_chat", side_effect=reply) as chat:
                self.assertEqual(self.a.run_turn("Explain this concept", stream=True), prefix + example)
                self.assertEqual(out.getvalue(), "Agent> " + prefix + example + "\n")
                self.assertTrue(self.a.session.last_streamed)
                chat.assert_called_once()

    def test_full_tools_blocks_protocol_leaks_and_unsupported_action_claims(self):
        self.a.runtime.tool_routing = "full"
        for request, bad in (
            ("Explain this concept", '<tool_call>{"name":"read_file","arguments":{}}</tool_call>'),
            ("Explain this concept", "unterminated </tool_call>"),
            ("play a video", "Now playing the video on YouTube."),
        ):
            responses = [{"message": {"content": text}} for text in (bad, "Corrected.")]
            with self.subTest(request=request, bad=bad), patch.object(self.a.llm, "_chat", side_effect=responses) as chat, \
                 patch.object(self.a.tools, "_execute_tools") as execute:
                self.a._clear_context()
                self.assertEqual(self.a.run_turn(request), "Corrected.")
                self.assertEqual(chat.call_count, 2)
                execute.assert_not_called()
                self.assertNotIn(bad, [m["content"] for m in self.a.session.messages if m.get("tool_calls")])

    def test_full_tools_retry_hides_split_protocol_tags_and_preserves_comparisons(self):
        self.a.runtime.tool_routing = "full"
        prefix = "Here is a short example."
        responses = iter([(prefix + "<too", "l_call>", "hidden"), ("Compare the two values.\n", "x <", " y <")])

        def reply(messages, tools, stream_cb):
            parts = next(responses)
            for part in parts:
                stream_cb(part)
            return {"message": {"content": "".join(parts)}}

        with redirect_stdout(io.StringIO()) as out, patch.object(self.a.llm, "_chat", side_effect=reply):
            answer = self.a.run_turn("Explain this concept", stream=True)
        self.assertEqual(answer, "Compare the two values.\nx < y <")
        self.assertEqual(out.getvalue(), f"Agent> {prefix}\nAgent> {answer}\n")

    def test_full_tools_keep_evidence_guards_after_search(self):
        self.a.runtime.tool_routing = "full"
        for content in ("I have opened it.", "https://a.example\nhttps://b.example\nhttps://c.example"):
            with self.subTest(content=content), patch.object(self.a.tools.handlers, "_recover_open_url_claim", return_value=False):
                status, *_ = self.a.guards._run_response_guards(
                    "Tell me more", content, ["search_web"], ag.TOOLS, 0, "en",
                )
                self.assertEqual(status, "retry")

    def test_tool_preamble_and_final_answer_use_separate_lines(self):
        for policy in ("full", "packs"):
            self.a._clear_context()
            self.a.runtime.tool_routing = policy
            preamble = "Looking it up.\nOne moment."
            expected = "Agent> " + preamble if policy == "full" else ""

            def reply(messages, tools, stream_cb):
                if messages[-2]["role"] == "tool":
                    stream_cb("Done.")
                    return {"message": {"content": "Done."}}
                stream_cb(preamble)
                self.assertEqual(out.getvalue(), expected)
                return {"message": {"tool_calls": [{"function": {"name": "fetch_web", "arguments": {}}}]}}

            with self.subTest(policy=policy), redirect_stdout(io.StringIO()) as out, \
                 patch.object(self.a.llm, "_chat", side_effect=reply), \
                 patch.object(self.a.tools, "_execute_tools", return_value=[{"content": "result"}]):
                self.assertEqual(self.a.run_turn("fetch this page", stream=True), "Done.")
                self.assertEqual(out.getvalue(), (expected + "\n" if expected else "") + "Agent> Done.\n")

    def test_sensitive_read_taint_crosses_run_turn_and_clear(self):
        secret = os.path.join(self.tmpdir, ".env")
        with open(secret, "w", encoding="utf-8") as fh:
            fh.write("TOKEN=secret")
        responses = [
            {"message": {"content": "", "tool_calls": [{
                "function": {"name": "read_file", "arguments": {"path": ".env"}}
            }]}},
            {"message": {"content": "Read the file."}},
        ]
        with patch.object(self.a.llm, "_chat", side_effect=responses), patch.object(self.a.workspace, "_ask", return_value=True):
            self.a.run_turn("read my .env file")
        self.assertTrue(self.a.session.sensitive_taint)
        self.a.session.begin_turn("search the web")
        self.assertTrue(self.a.session.turn_read_sensitive)
        self.a.cli._handle_slash_command("/clear")
        self.a.session.begin_turn("ordinary chat")
        self.assertFalse(self.a.session.turn_read_sensitive)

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

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat), patch.object(
            self.a.tools, "_execute_tools",
            return_value=[{"url": "https://example.com", "content": "real page text"}],
        ), redirect_stdout(io.StringIO()) as output:
            reply = self.a.run_turn("open the page and summarize it", stream=True)
        self.assertEqual(reply, "Verified page summary.")
        self.assertEqual(callback_seen, [True, True])
        self.assertIn("Agent> Verified ", callback_stdout[0])
        self.assertIn("page summary.", callback_stdout[1])
        self.assertIn("Agent>", output.getvalue())
        self.assertTrue(self.a.session.last_streamed)

    def test_keyboard_interrupt_rolls_back_current_turn(self):
        with patch.object(self.a.llm, "_chat", side_effect=KeyboardInterrupt):
            reply = self.a.run_turn("read something")
        self.assertEqual(reply, "")
        self.assertTrue(self.a.session.turn_interrupted)
        self.assertEqual(self.a.session.messages[0]["role"], "system")
        self.assertEqual(len(self.a.session.messages), 1)

    def test_keyboard_interrupt_restores_snapshot_after_trim(self):
        original = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "old answer"},
        ]
        original.extend({"role": "user", "content": "x" * 12000} for _ in range(5))
        self.a.session.messages = original
        snapshot = list(self.a.session.messages)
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

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat), patch.object(
            self.a.tools, "_execute_tools",
            return_value=[{"url": "https://example.com", "content": "page"}],
        ):
            self.a.run_turn("open the page", stream=False)
        self.assertEqual(self.a.session.messages, snapshot)
        self.assertFalse(any(message.get("tool_calls") for message in self.a.session.messages))

    def test_security_metadata_is_not_sent_to_provider(self):
        message = {"role": "tool", "content": "secret", "_sensitive_read": True}
        self.a.session.messages.append(message)
        outgoing = self.a._messages_for_model(self.a.session.messages)
        self.assertIn("_sensitive_read", self.a.session.messages[-1])
        self.assertNotIn("_sensitive_read", outgoing[-1])

    def test_non_interactive_write_is_cancelled_without_prompt(self):
        self.a.session.non_interactive = True
        with patch("builtins.input", side_effect=AssertionError("pipeline must not prompt")):
            result = self.a.tools.execute_tool(
                "write_file", {"path": "created.txt", "content": "data"}
            )
        self.assertTrue(result.get("cancelled"))
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir, "created.txt")))


class TestScriptCLI(unittest.TestCase):
    def test_json_one_shot_and_piped_input(self):
        created = []

        class FakeAgent:
            def __init__(self, *args, **kwargs):
                self.session = SessionState()
                self.llm = Mock(spec=ag.LLMClient)
                created.append(self)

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
        self.assertTrue(created[0].session.non_interactive)

    def test_json_tty_mode_is_non_interactive_and_stdout_is_json(self):
        created = []

        class TTYInput(io.StringIO):
            def isatty(self):
                return True

        class FakeAgent:
            def __init__(self, *args, **kwargs):
                self.session = SessionState()
                self.llm = Mock(spec=ag.LLMClient)
                created.append(self)

            def run_turn(self, text, stream=False):
                self.received = text
                self.stream = stream
                self.ask_result = self._ask(["write"])
                return "json-ok"

            def _ask(self, _steps):
                return False if self.session.non_interactive else True

        old_argv = sys.argv
        try:
            sys.argv = ["agent", "--json", "summarize"]
            with patch("agent.cli.sys.stdin", TTYInput()), redirect_stdout(io.StringIO()) as output:
                run_cli(FakeAgent)
        finally:
            sys.argv = old_argv
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "reply": "json-ok"})
        self.assertTrue(created[0].session.non_interactive)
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
            agent = ag.Agent(tmpdir, profiles_file=os.path.join(tmpdir, "profiles.json"), api_key="test")
            home = os.path.realpath(os.path.expanduser("~"))
            self.assertEqual(agent.workspace._resolve("下載/demo.txt"), os.path.join(home, "Downloads", "demo.txt"))
            self.assertEqual(agent.workspace._resolve("文檔/demo.txt"), os.path.join(home, "Documents", "demo.txt"))
            self.assertEqual(agent.workspace._resolve("圖片/demo.png"), os.path.join(home, "Pictures", "demo.png"))

    def test_stream_prefix_holds_partial_tool_call_tag_and_json_fence(self):
        with tempfile.TemporaryDirectory(prefix="mac-agent-stream-") as tmpdir:
            agent = ag.Agent(tmpdir, profiles_file=os.path.join(tmpdir, "profiles.json"), api_key="test")
            self.assertFalse(agent.guards._stream_prefix_safe("<", ["fetch_web"]))
            self.assertFalse(agent.guards._stream_prefix_safe("<tool_", ["fetch_web"]))
            self.assertFalse(agent.guards._stream_prefix_safe("`", ["fetch_web"]))
            self.assertFalse(agent.guards._stream_prefix_safe("```", ["fetch_web"]))
            self.assertTrue(agent.guards._stream_prefix_safe("Verified ", ["fetch_web"]))


if __name__ == "__main__":
    unittest.main()
