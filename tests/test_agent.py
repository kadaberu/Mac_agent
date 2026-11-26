#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit & regression tests for qwen-agent (stdlib unittest only)."""

import base64
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import agent as ag  # noqa: E402


class TestWebAndRouting(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="qwen-agent-test-")
        self.a = ag.Agent(self.tmpdir)

    def test_intent_and_tool_routing_for_web_search(self):
        cases = [
            "帮我检索一下最新的Python官网",
            "用必应搜索 人工智能",
            "去 github 看看",
            "查查 https://www.python.org 有什么内容",
            "搜一下 B站 钢琴教程",
            "打开知乎",
            "Search OpenAI docs on Google",
        ]
        for q in cases:
            self.assertFalse(self.a._is_chat_turn(q), f"Should not be pure chat: {q}")
            sel = self.a._select_tools(q)
            self.assertIsNotNone(sel, f"Should select tools for: {q}")
            names = {t["function"]["name"] for t in sel}
            self.assertIn("search_web", names, f"search_web missing for: {q}")
            self.assertIn("fetch_web", names, f"fetch_web missing for: {q}")

    def test_pure_chat_stays_lightweight(self):
        self.assertTrue(self.a._is_chat_turn("你好，今天心情不错"))
        self.assertTrue(self.a._is_chat_turn("给我讲个冷笑话"))

    def test_normalize_url_preserves_paths_and_domains(self):
        self.assertEqual(self.a._normalize_url("github.com/openai/codex"), "https://github.com/openai/codex")
        self.assertEqual(self.a._normalize_url("bilibili.com/video/BV1p7411Y7BC"), "https://bilibili.com/video/BV1p7411Y7BC")
        self.assertEqual(self.a._normalize_url("x.org"), "https://x.org")
        self.assertEqual(self.a._normalize_url("zhihu.com/question/123"), "https://zhihu.com/question/123")
        self.assertEqual(self.a._normalize_url("YouTube"), "https://www.youtube.com")
        self.assertEqual(self.a._normalize_url("必应"), "https://www.bing.com")

    def test_url_from_user_text_no_false_positives(self):
        self.assertIsNone(self.a._url_from_user_text("please install yt-dlp"))
        self.assertIsNone(self.a._url_from_user_text("look inside the folder"))
        self.assertIsNone(self.a._url_from_user_text("check jdk version"))
        self.assertEqual(self.a._url_from_user_text("访问 https://example.com/a)。"), "https://example.com/a")
        self.assertEqual(self.a._url_from_user_text("打开 ins 看看"), "https://www.instagram.com")
        self.assertEqual(self.a._url_from_user_text("去 B站 逛逛"), "https://www.bilibili.com")

    def test_unwrap_bing_and_ddg_urls(self):
        target = "https://www.tsinghua.edu.cn/index.htm"
        b64 = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        bing_wrapped = f"https://www.bing.com/ck/a?!&&p=123&u=a1{b64}&ntb=1"
        self.assertEqual(self.a._unwrap_bing_url(bing_wrapped), target)
        ddg_wrapped = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.python.org%2Fdoc%2F"
        self.assertEqual(self.a._unwrap_ddg_url(ddg_wrapped), "https://www.python.org/doc/")

    def test_html_to_text_entities_and_noise_stripping(self):
        sample = """
        <html><head><title>测试 &amp; 示例 &#x4E2D;&#25991;</title>
        <meta name="description" content="网页简介 &mdash; 测试"></head>
        <body>
          <nav><a href="/">菜单忽略</a></nav>
          <main><p>正文第一段&nbsp;内容</p><script>alert(1)</script></main>
          <footer>版权页脚</footer>
        </body></html>
        """
        txt = self.a._html_to_text(sample)
        self.assertIn("标题：测试 & 示例 中文", txt)
        self.assertIn("简介：网页简介 — 测试", txt)
        self.assertIn("正文第一段 内容", txt)
        self.assertNotIn("菜单忽略", txt)
        self.assertNotIn("版权页脚", txt)
        self.assertNotIn("alert(1)", txt)

    def test_ytdlp_search_rejects_googlevideo_cdn_urls(self):
        fake_stdout = json.dumps({
            "id": "dQw4w9WgXcQ",
            "title": "Test Video",
            "url": "https://rr4---sn-test.googlevideo.com/videoplayback?expire=123",
            "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "view_count": 1000,
        })
        fake_proc = unittest.mock.MagicMock(returncode=0, stdout=fake_stdout, stderr="")
        with patch("shutil.which", return_value="/usr/local/bin/yt-dlp"), \
             patch("subprocess.run", return_value=fake_proc):
            entries, err = self.a._ytdlp_search("ytsearch", 1, "test", full_only=True)
        self.assertEqual(err, "")
        self.assertEqual(len(entries), 1)
        self.assertNotIn("googlevideo.com", entries[0]["url"])
        self.assertIn("youtube.com/watch?v=dQw4w9WgXcQ", entries[0]["url"])


class TestCoreAndFileSafety(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="qwen-agent-fs-")
        self.a = ag.Agent(self.tmpdir)

    def test_trim_keeps_tool_call_pairs_intact(self):
        self.a.messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]},
            {"role": "tool", "content": "x" * 60000},
            {"role": "assistant", "content": "done"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "hi"},
        ]
        self.a._trim()
        roles = [m["role"] for m in self.a.messages]
        for idx, role in enumerate(roles):
            if role == "tool":
                self.assertEqual(roles[idx - 1], "assistant")
                self.assertTrue(self.a.messages[idx - 1].get("tool_calls"))

    def test_guard_auto_open_breaks_out_to_next_round(self):
        # Round 1: hallucinated claim without calling open_url; Round 2: clean confirmation after auto-exec
        responses = [
            {"message": {"content": "已打开 https://www.python.org"}},
            {"message": {"content": "已为你打开 Python 官网。"}},
        ]
        with patch.object(self.a, "_chat", side_effect=responses), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("帮我看看并打开 https://www.python.org 顺便介绍一下")
        self.assertEqual(reply, "已为你打开 Python 官网。")

    def test_move_into_self_rejected(self):
        sub = os.path.join(self.tmpdir, "folder")
        os.makedirs(sub)
        res = self.a.execute_tool("move_file", {"src": "folder", "dst": "folder/inside"})
        self.assertIn("error", res)

    def test_convert_directory_dst_gives_clear_error(self):
        src = os.path.join(self.tmpdir, "a.txt")
        dst_dir = os.path.join(self.tmpdir, "out")
        os.makedirs(dst_dir)
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("hello")
        res = self.a.execute_tool("convert_file", {"src": "a.txt", "dst": "out"})
        self.assertIn("不能只填目录", res.get("error", ""))

    def test_close_app_resolves_alias_and_escapes_applescript(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")

        with patch("subprocess.run", side_effect=fake_run):
            res = self.a.execute_tool("close_app", {"name": "微信"})
        self.assertTrue(res.get("ok"))
        self.assertIn('tell application "WeChat"', captured["cmd"][2])

    def test_search_text_matches_script_filename(self):
        script = os.path.join(self.tmpdir, "clean_cache_demo.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("print('ok')\n")
        res = self.a.execute_tool("search_text", {"query": "clean_cache_demo", "fallback_web": False})
        self.assertTrue(res["local_found"])
        self.assertIn("clean_cache_demo.py", res["matches"])

    def test_search_text_auto_web_fallback_when_local_missing(self):
        fake_web = {
            "ok": True,
            "engine": "bing_cn",
            "results": [{"title": "GitHub Script", "url": "https://github.com/example/script", "snippet": "demo"}],
            "count": 1,
            "opened_in_browser": True,
            "opened_url": "https://github.com/example/script",
        }
        with patch.object(self.a, "_tool_search_web", return_value=fake_web) as mock_web:
            res = self.a.execute_tool("search_text", {"query": "nonexistent_xyz_script_999", "open_first": True})
        self.assertFalse(res["local_found"])
        self.assertEqual(res["total"], 0)
        self.assertIn("web_fallback", res)
        self.assertTrue(res["web_fallback"]["opened_in_browser"])
        mock_web.assert_called_once()

    def test_read_file_missing_script_triggers_auto_web_fallback_in_run_turn(self):
        responses = [
            {"message": {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "pdf_merge.py"}}}]}},
            {"message": {"content": "本地未找到 pdf_merge.py，已自动联网检索并打开相关脚本页面。"}},
        ]
        fake_web = {
            "ok": True,
            "engine": "bing_cn",
            "results": [{"title": "PDF Merge Script", "url": "https://github.com/example/pdf-merge", "snippet": "merge pdfs"}],
            "count": 1,
            "opened_in_browser": True,
            "opened_url": "https://github.com/example/pdf-merge",
        }
        with patch.object(self.a, "_chat", side_effect=responses), \
             patch.object(self.a, "_tool_search_web", return_value=fake_web) as mock_web:
            reply = self.a.run_turn("找一下本地的 pdf_merge.py 脚本并打开")
        self.assertIn("联网检索", reply)
        mock_web.assert_called_once()
        self.assertTrue(mock_web.call_args[0][0]["open_first"])

    def test_fast_path_skips_llm_for_simple_open(self):
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called on fast path")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("打开 YouTube")
        self.assertIn("https://www.youtube.com", reply)

    def test_surgical_tool_routing_keeps_tool_count_small(self):
        sel = self.a._select_tools("用必应搜索 Python")
        names = {t["function"]["name"] for t in sel}
        self.assertIn("search_web", names)
        self.assertLessEqual(len(names), 6)

    def test_pick_best_site_prefers_official_over_baike_and_clone(self):
        results = [
            {"title": "洛谷_百度百科", "url": "https://baike.baidu.com/item/luogu", "snippet": ""},
            {"title": "题目列表 - 洛谷", "url": "https://www.luogu.com.cn/problem/list", "snippet": ""},
            {"title": "洛谷官网", "url": "https://luogu.aiproducthub.cn/", "snippet": ""},
            {"title": "登录 - 洛谷", "url": "https://www.luogu.com.cn/auth/login", "snippet": ""},
        ]
        best, _ = self.a._pick_best_site_result(results, "洛谷")
        self.assertEqual(best["url"], "https://www.luogu.com.cn/")

    def test_fast_path_fuzzy_opens_unlisted_website(self):
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_resolve_site_url", return_value=("https://www.douban.com/", "豆瓣", [])), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("打开 豆瓣")
        self.assertIn("https://www.douban.com/", reply)


if __name__ == "__main__":
    unittest.main()
