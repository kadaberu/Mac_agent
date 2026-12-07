#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit & regression tests for Mac Agent (stdlib unittest only)."""

import base64
import datetime as _dt
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import MagicMock, patch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import agent as ag  # noqa: E402
from agent.tools.macos_native import (  # noqa: E402
    extract_slides_text_from_quicklook_html,
    fix_quicklook_html,
)


class TestWebAndRouting(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="mac-agent-test-")
        self.a = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "profiles.json"))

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
        self.assertIn("Title: 测试 & 示例 中文", txt)
        self.assertIn("Description: 网页简介 — 测试", txt)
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
        self.tmpdir = tempfile.mkdtemp(prefix="mac-agent-fs-")
        self.a = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "profiles.json"))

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
        self.assertIn("not just a directory", res.get("error", ""))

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

    def test_english_fast_path_open_close_bookmarks_clipboard(self):
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            r1 = self.a.run_turn("open YouTube")
        self.assertEqual(r1, "Opened https://www.youtube.com")

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_resolve_site_url", return_value=("https://huggingface.co/", "Hugging Face", [])), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            r2 = self.a.run_turn("open HuggingFace")
        self.assertIn("https://huggingface.co/", r2)

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")):
            r3 = self.a.run_turn("close Safari")
        self.assertEqual(r3, "Closed Safari")

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_load_bookmarks", return_value=[{"name": "Docs", "url": "https://docs.python.org"}]):
            r4 = self.a.run_turn("list my bookmarks")
        self.assertIn("1 bookmark(s)", r4)
        self.assertIn("https://docs.python.org", r4)

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="hello clip", stderr="")):
            r5 = self.a.run_turn("read clipboard")
        self.assertEqual(r5, "hello clip")

        # Complex English sentences must NOT be hijacked by fast path
        self.assertIsNone(self.a._try_fast_path("open python.org and summarize"))
        self.assertIsNone(self.a._try_fast_path("open report.pdf"))

    def test_fix_quicklook_html_symbol_and_wingdings_glyphs(self):
        raw = (
            '<style>.s30.s30 {font-family:"Symbol";} .s26.s26 {font-family:"Wingdings";}</style>'
            '<div class="slide"><p><span class="s30">10\uf057 cos\uf06a \uf044 w</span>'
            '<span class="s26">\uf083</span></p><p>下 页</p></div>'
        )
        fixed = fix_quicklook_html(raw)
        self.assertIn("10Ω cosφ Δ ω", fixed)
        self.assertIn("③", fixed)
        self.assertNotIn('"Symbol"', fixed)
        extracted = extract_slides_text_from_quicklook_html(raw)
        self.assertIn("=== Slide 1 ===", extracted)
        self.assertIn("10Ω", extracted)
        self.assertNotIn("下 页", extracted)

    def test_read_pptx_and_xlsx_native_xml(self):
        pptx_path = os.path.join(self.tmpdir, "deck.pptx")
        with zipfile.ZipFile(pptx_path, "w") as zf:
            zf.writestr(
                "ppt/slides/slide1.xml",
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Chapter 1</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
            zf.writestr(
                "ppt/slides/slide2.xml",
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Three Phase Circuits</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
            zf.writestr(
                "ppt/notesSlides/notesSlide2.xml",
                '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<a:p><a:r><a:t>Key exam topic</a:t></a:r></a:p></p:notes>',
            )
        res_ppt = self.a.execute_tool("read_slides", {"path": "deck.pptx"})
        self.assertEqual(res_ppt["total_slides"], 2)
        self.assertIn("Chapter 1", res_ppt["content"])
        self.assertIn("Three Phase Circuits", res_ppt["content"])
        self.assertIn("Key exam topic", res_ppt["content"])

        res_ppt2 = self.a.execute_tool("read_slides", {"path": "deck.pptx", "slides": "2"})
        self.assertNotIn("Chapter 1", res_ppt2["content"])
        self.assertIn("Three Phase Circuits", res_ppt2["content"])

        xlsx_path = os.path.join(self.tmpdir, "grades.xlsx")
        with zipfile.ZipFile(xlsx_path, "w") as zf:
            zf.writestr(
                "xl/sharedStrings.xml",
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<si><t>Name</t></si><si><t>Score</t></si><si><t>Alice</t></si></sst>',
            )
            zf.writestr(
                "xl/workbook.xml",
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
                ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
            )
            zf.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            )
            zf.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>98</v></c></row>'
                '</sheetData></worksheet>',
            )
        res_xls = self.a.execute_tool("read_excel", {"path": "grades.xlsx"})
        self.assertEqual(res_xls["sheets"], ["Results"])
        self.assertIn("Name | Score", res_xls["content"])
        self.assertIn("Alice | 98", res_xls["content"])

    def test_pdf_tools_info_merge_split_and_ocr_fallback(self):
        from pypdf import PdfWriter
        p1 = os.path.join(self.tmpdir, "a.pdf")
        p2 = os.path.join(self.tmpdir, "b.pdf")
        merged = os.path.join(self.tmpdir, "merged.pdf")
        split_out = os.path.join(self.tmpdir, "split.pdf")
        for path, count in ((p1, 2), (p2, 3)):
            w = PdfWriter()
            for _ in range(count):
                w.add_blank_page(width=612, height=792)
            with open(path, "wb") as fh:
                w.write(fh)

        info = self.a.execute_tool("pdf_tools", {"action": "info", "src": "a.pdf"})
        self.assertTrue(info["ok"])
        self.assertEqual(info["pages"], 2)

        with patch.object(self.a, "_ask", return_value=True):
            mres = self.a.execute_tool("pdf_tools", {"action": "merge", "inputs": ["a.pdf", "b.pdf"], "output": "merged.pdf"})
            self.assertTrue(mres["ok"])
            self.assertEqual(mres["pages"], 5)
            self.assertTrue(os.path.isfile(merged))

            sres = self.a.execute_tool("pdf_tools", {"action": "split", "src": "merged.pdf", "pages": "2-4", "output": "split.pdf"})
            self.assertTrue(sres["ok"])
            self.assertEqual(sres["pages"], 3)
            self.assertTrue(os.path.isfile(split_out))

        # Blank/scanned PDF automatically falls back to Vision OCR
        fake_ocr = {"ok": True, "total_pages": 2, "ocr_pages": [1, 2], "text": "--- Page 1 ---\nScanned text OK"}
        with patch("agent.tools.documents.native_vision_ocr", return_value=fake_ocr) as mock_ocr:
            rpdf = self.a.execute_tool("read_pdf", {"path": "a.pdf"})
        self.assertTrue(rpdf["ocr_used"])
        self.assertIn("Scanned text OK", rpdf["content"])
        mock_ocr.assert_called_once()

    def test_convert_file_routes_natively_without_libreoffice(self):
        ppt = os.path.join(self.tmpdir, "lecture.ppt")
        with open(ppt, "wb") as fh:
            fh.write(b"fake-ppt")
        with patch.object(self.a, "_ask", return_value=True), \
             patch("shutil.which", return_value=None), \
             patch("agent.tools.documents.native_convert_to_pdf", return_value={"ok": True, "engine": "macos_native", "pages": 12}) as mock_conv:
            res = self.a.execute_tool("convert_file", {"src": "lecture.ppt", "dst": "lecture.pdf"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine"], "macos_native")
        self.assertEqual(res["pages"], 12)
        mock_conv.assert_called_once()

    def test_spotlight_search_builds_mdfind_query_and_sorts_results(self):
        f1 = os.path.join(self.tmpdir, "older.pdf")
        f2 = os.path.join(self.tmpdir, "newer.pdf")
        with open(f1, "w") as fh:
            fh.write("a")
        with open(f2, "w") as fh:
            fh.write("b")
        os.utime(f1, (1700000000, 1700000000))
        os.utime(f2, (1700005000, 1700005000))

        captured = {}
        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout=f"{f1}\n{f2}\n/Users/x/Library/Caches/noise.pdf\n", stderr="")

        with patch("shutil.which", return_value="/usr/bin/mdfind"), \
             patch("subprocess.run", side_effect=fake_run):
            res = self.a.execute_tool("spotlight_search", {
                "query": "电路",
                "path": self.tmpdir,
                "file_type": "pdf",
                "modified_days": 7,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["matches"][0]["path"], "newer.pdf")
        expr = captured["cmd"][-1]
        self.assertIn('kMDItemFSName == "*.pdf"cd', expr)
        self.assertIn("$time.today(-7)", expr)

    def test_surgical_routing_for_new_tools(self):
        sel_spot = {t["function"]["name"] for t in self.a._select_tools("在电脑里全盘找上周修改过的电路 PDF")}
        self.assertIn("spotlight_search", sel_spot)
        sel_ocr = {t["function"]["name"] for t in self.a._select_tools("OCR 识别 桌面/截图.png 里的文字")}
        self.assertIn("ocr_image", sel_ocr)
        sel_pdf = {t["function"]["name"] for t in self.a._select_tools("合并 桌面/a.pdf 和 桌面/b.pdf")}
        self.assertIn("pdf_tools", sel_pdf)
        sel_ppt = {t["function"]["name"] for t in self.a._select_tools("把 桌面/课件.ppt 转为 PDF")}
        self.assertIn("convert_file", sel_ppt)
        self.assertIn("read_document", sel_ppt)
        sel_rx = {t["function"]["name"] for t in self.a._select_tools("用正则批量替换 docs 里的版本号")}
        self.assertIn("regex_replace", sel_rx)

    def test_search_text_regex_filename_and_content_with_lines(self):
        p1 = os.path.join(self.tmpdir, "week03_lab.py")
        p2 = os.path.join(self.tmpdir, "notes.txt")
        with open(p1, "w", encoding="utf-8") as fh:
            fh.write("def solve_42():\n    return 42\n")
        with open(p2, "w", encoding="utf-8") as fh:
            fh.write("Release v3.12.4 is out\nNo match here\n")

        # Regex filename + content with line numbers (also works without rg via Python fallback)
        with patch("shutil.which", return_value=None):
            res = self.a.execute_tool("search_text", {
                "query": r"v\d+\.\d+\.\d+",
                "regex": True,
                "show_lines": True,
            })
        self.assertTrue(res["local_found"])
        self.assertIn("notes.txt", res["matches"])
        self.assertTrue(any("notes.txt:1:" in ln for ln in res.get("lines", [])))

        res_fn = self.a.execute_tool("search_text", {"query": r"^week\d+_.*\.py$", "regex": True})
        self.assertIn("week03_lab.py", res_fn["matches"])

        # Invalid regex returns clear error
        bad = self.a.execute_tool("search_text", {"query": "[unclosed", "regex": True})
        self.assertIn("Invalid regex syntax", bad["error"])

        # Regex search with zero hits should NOT spam web fallback by default
        with patch.object(self.a, "_tool_search_web", side_effect=AssertionError("Should not web-fallback on regex")):
            miss = self.a.execute_tool("search_text", {"query": r"^no_such_\d+$", "regex": True})
        self.assertFalse(miss["local_found"])

    def test_spotlight_search_with_regex_filter(self):
        f1 = os.path.join(self.tmpdir, "week01_a.c")
        f2 = os.path.join(self.tmpdir, "readme.md")
        for f in (f1, f2):
            with open(f, "w") as fh:
                fh.write("x")
        with patch("shutil.which", return_value="/usr/bin/mdfind"), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout=f"{f1}\n{f2}\n", stderr="")):
            res = self.a.execute_tool("spotlight_search", {
                "path": self.tmpdir,
                "regex": r"^week\d+_.*\.c$",
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["matches"][0]["path"], "week01_a.c")

    def test_regex_replace_content_and_batch_rename(self):
        doc = os.path.join(self.tmpdir, "config.md")
        with open(doc, "w", encoding="utf-8") as fh:
            fh.write("link: http://example.com/a\nlink: http://example.com/b\n")

        dry = self.a.execute_tool("regex_replace", {
            "path": "config.md",
            "pattern": r"http://(\S+)",
            "replacement": r"https://\1",
            "dry_run": True,
        })
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["replacements"], 2)

        with patch.object(self.a, "_ask", return_value=True):
            done = self.a.execute_tool("regex_replace", {
                "path": "config.md",
                "pattern": r"http://(\S+)",
                "replacement": r"https://\1",
            })
        self.assertTrue(done["ok"])
        self.assertEqual(done["replacements"], 2)
        with open(doc, encoding="utf-8") as fh:
            self.assertIn("https://example.com/b", fh.read())

        ren_dir = os.path.join(self.tmpdir, "photos")
        os.makedirs(ren_dir)
        for n in ("IMG_001.jpg", "IMG_002.jpg", "keep.txt"):
            open(os.path.join(ren_dir, n), "w").close()

        with patch.object(self.a, "_ask", return_value=True):
            rres = self.a.execute_tool("regex_replace", {
                "path": "photos",
                "mode": "rename",
                "pattern": r"^IMG_(\d+)\.jpg$",
                "replacement": r"photo_\1.jpg",
            })
        self.assertTrue(rres["ok"])
        self.assertEqual(rres["changed"], 2)
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "photo_001.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "photo_002.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "keep.txt")))

        # Collision detection must abort safely
        col = self.a.execute_tool("regex_replace", {
            "path": "photos",
            "mode": "rename",
            "pattern": r"^photo_\d+\.jpg$",
            "replacement": "same.jpg",
        })
        self.assertIn("collision", col["error"].lower())

    def test_web_regex_filter_extract_and_instant_url_fast_path(self):
        # 1) Bare URL & short embedded URL bypass LLM completely
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            r1 = self.a.run_turn("https://github.com/kadaberu/Mac_agent")
            r2 = self.a.run_turn("arxiv.org/abs/2303.08774")
            r3 = self.a.run_turn("帮我打开这个链接 https://docs.python.org/3/")
        self.assertEqual(r1, "Opened https://github.com/kadaberu/Mac_agent")
        self.assertEqual(r2, "Opened https://arxiv.org/abs/2303.08774")
        self.assertIn("https://docs.python.org/3/", r3)

        # Mixed open + summarize request must NOT be hijacked by fast path
        self.assertIsNone(self.a._try_fast_path("帮我看看并打开 https://www.python.org 顺便介绍一下"))
        self.assertIsNone(self.a._try_fast_path("open https://www.python.org and summarize"))

        # 2) search_web short-circuits full URL directly without hitting Bing/DDG
        with patch.object(self.a, "_race_search", side_effect=AssertionError("Should not search web for direct URL")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            dres = self.a.execute_tool("search_web", {
                "query": "https://www.python.org/downloads/",
                "open_first": True,
            })
        self.assertEqual(dres["engine"], "direct_url")
        self.assertTrue(dres["opened_in_browser"])
        self.assertEqual(dres["opened_url"], "https://www.python.org/downloads/")

        # 3) search_web regex filters results and opens first regex hit
        fake_results = [
            {"title": "Blog post", "url": "https://blog.example.com/py", "snippet": "news"},
            {"title": "Python Releases", "url": "https://github.com/python/cpython/releases", "snippet": "v3.13"},
        ]
        with patch.object(self.a, "_race_search", return_value=("bing_cn", fake_results)), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            fres = self.a.execute_tool("search_web", {
                "query": "python releases",
                "regex": r"github\.com/.+/releases",
                "open_first": True,
            })
        self.assertEqual(fres["count"], 1)
        self.assertEqual(fres["opened_url"], "https://github.com/python/cpython/releases")

        # 4) fetch_web regex extracts exact matches from fetched page
        fake_html = "<html><body><p>Latest: Python 3.13.2 and Python 3.12.9</p></body></html>"
        with patch.object(self.a, "_fetch_html", return_value=fake_html):
            ext = self.a.execute_tool("fetch_web", {
                "url": "https://www.python.org",
                "regex": r"Python 3\.\d+\.\d+",
            })
        self.assertTrue(ext["ok"])
        self.assertEqual(ext["matches"], ["Python 3.13.2", "Python 3.12.9"])

    def test_env_var_mac_agent_priority_and_qwen_fallback(self):
        from agent.config import _env
        with patch.dict(os.environ, {"QWEN_AGENT_MODEL": "old-model", "MAC_AGENT_MODEL": "new-model"}, clear=False):
            self.assertEqual(_env("MODEL", "def"), "new-model")
        with patch.dict(os.environ, {"QWEN_AGENT_MODEL": "old-model"}, clear=True):
            self.assertEqual(_env("MODEL", "def"), "old-model")

    def test_repl_slash_commands(self):
        self.a.messages.append({"role": "user", "content": "hi"})
        self.assertIn("/undo", self.a._handle_slash_command("/help"))
        self.assertEqual(self.a._handle_slash_command("/clear"), "Context cleared.")
        self.assertEqual(len(self.a.messages), 1)

        with patch.object(self.a, "_list_models", return_value=["qwen2.5:7b", "qwen2.5:14b"]):
            self.assertIn("qwen2.5:14b", self.a._handle_slash_command("/model qwen2.5:14b"))
            self.assertEqual(self.a.model, "qwen2.5:14b")
            self.assertIn("not found", self.a._handle_slash_command("/model nonexistent"))

        sub = os.path.join(self.tmpdir, "sub")
        os.makedirs(sub)
        self.assertIn("changed", self.a._handle_slash_command(f"/root {sub}"))
        self.assertEqual(self.a.root, os.path.realpath(sub))

    def test_undo_move_delete_and_batch_rename(self):
        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")
        self.a.trash_dir = os.path.join(self.tmpdir, "trash")
        src = os.path.join(self.tmpdir, "note.txt")
        dst = os.path.join(self.tmpdir, "moved.txt")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("hello")

        with patch.object(self.a, "_ask", return_value=True):
            self.assertTrue(self.a.execute_tool("move_file", {"src": "note.txt", "dst": "moved.txt"})["ok"])
            self.assertTrue(self.a.execute_tool("delete_file", {"path": "moved.txt"})["ok"])
            self.assertFalse(os.path.exists(dst))

            # First /undo restores deleted moved.txt from trash
            u1 = self.a._handle_slash_command("/undo")
            self.assertIn("Undid", u1)
            self.assertTrue(os.path.isfile(dst))

            # Second /undo reverses move_file back to note.txt
            u2 = self.a._handle_slash_command("/undo")
            self.assertIn("Undid", u2)
            self.assertTrue(os.path.isfile(src))
            self.assertFalse(os.path.exists(dst))

            # Batch rename + /undo
            rdir = os.path.join(self.tmpdir, "ren")
            os.makedirs(rdir)
            open(os.path.join(rdir, "a1.txt"), "w").close()
            open(os.path.join(rdir, "a2.txt"), "w").close()
            self.assertTrue(self.a.execute_tool("regex_replace", {
                "path": "ren", "mode": "rename", "pattern": r"^a(\d+)\.txt$", "replacement": r"b\1.txt",
            })["ok"])
            self.assertTrue(os.path.isfile(os.path.join(rdir, "b1.txt")))
            u3 = self.a._handle_slash_command("/undo")
            self.assertIn("Undid batch rename", u3)
            self.assertTrue(os.path.isfile(os.path.join(rdir, "a1.txt")))
            self.assertFalse(os.path.exists(os.path.join(rdir, "b1.txt")))

    def test_safari_tabs_current_list_switch_close_and_dedup(self):
        fake_tabs_out = (
            "1\t1\t0\tPython Docs\thttps://docs.python.org/3/\n"
            "1\t2\t1\tGitHub Repo\thttps://github.com/kadaberu/Mac_agent\n"
            "1\t3\t0\tGitHub Repo\thttps://github.com/kadaberu/Mac_agent/\n"
            "1\t4\t0\tNews Feed\thttps://news.ycombinator.com/\n"
        )
        with patch.object(self.a, "_is_safari_running", return_value=True), \
             patch.object(self.a, "_run_safari_applescript", return_value=("GitHub Repo\thttps://github.com/kadaberu/Mac_agent\n", "")):
            cur = self.a.execute_tool("browser_tabs", {"action": "current"})
            self.assertTrue(cur["ok"])
            self.assertEqual(cur["url"], "https://github.com/kadaberu/Mac_agent")
            # Fast-path current tab (English & Chinese)
            with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")):
                fp_zh = self.a.run_turn("看看当前网页")
                fp_en = self.a.run_turn("current tab")
            self.assertIn("https://github.com/kadaberu/Mac_agent", fp_zh)
            self.assertIn("https://github.com/kadaberu/Mac_agent", fp_en)

        scripts = []
        def fake_as(script, timeout=10):
            scripts.append(script)
            if "repeat with w in windows" in script:
                return fake_tabs_out, ""
            return "", ""

        with patch.object(self.a, "_is_safari_running", return_value=True), \
             patch.object(self.a, "_run_safari_applescript", side_effect=fake_as), \
             patch.object(self.a, "_ask", return_value=True):
            lst = self.a.execute_tool("browser_tabs", {"action": "list", "regex": r"github\.com"})
            self.assertEqual(lst["count"], 2)

            sw = self.a.execute_tool("browser_tabs", {"action": "switch", "query": "Python"})
            self.assertTrue(sw["ok"])
            self.assertIn("tab 1 of window 1", scripts[-1])

            dedup = self.a.execute_tool("browser_tabs", {"action": "close_duplicates"})
            self.assertEqual(dedup["closed"], 1)
            # Active tab #2 must be kept; duplicate #3 closed
            self.assertIn("close tab 3 of window 1", scripts[-1])
            self.assertNotIn("close tab 2 of window 1", scripts[-1])

            cl = self.a.execute_tool("browser_tabs", {"action": "close", "query": "github"})
            self.assertEqual(cl["closed"], 2)
            # Reverse order: tab 3 closed before tab 2
            self.assertLess(scripts[-1].index("close tab 3"), scripts[-1].index("close tab 2"))

    def test_safari_history_sqlite_query_regex_and_open_first(self):
        db_path = os.path.join(self.tmpdir, "History.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE history_items (id INTEGER PRIMARY KEY, url TEXT, visit_count INTEGER)")
        conn.execute("CREATE TABLE history_visits (id INTEGER PRIMARY KEY, history_item INTEGER, title TEXT, visit_time REAL)")
        now_cocoa = _dt.datetime.now().timestamp() - 978307200.0
        conn.execute("INSERT INTO history_items VALUES (1, 'https://docs.python.org/3/library/re.html', 5)")
        conn.execute("INSERT INTO history_items VALUES (2, 'https://arxiv.org/abs/2303.08774', 2)")
        conn.execute("INSERT INTO history_visits VALUES (1, 1, 're — Regular expression operations', ?)", (now_cocoa - 3600,))
        conn.execute("INSERT INTO history_visits VALUES (2, 2, 'GPT-4 Technical Report', ?)", (now_cocoa - 10 * 86400,))
        conn.commit()
        conn.close()

        self.a.safari_history_db = db_path
        r1 = self.a.execute_tool("browser_history", {"query": "regular expression", "days": 2})
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["count"], 1)
        self.assertIn("library/re.html", r1["results"][0]["url"])

        with patch.object(self.a, "_open_url_in_browser", return_value=(True, "")) as mock_open:
            r2 = self.a.execute_tool("browser_history", {"regex": r"arxiv\.org/abs/\d+", "open_first": True})
        self.assertEqual(r2["count"], 1)
        self.assertEqual(r2["opened_url"], "https://arxiv.org/abs/2303.08774")
        mock_open.assert_called_once()

    def test_bookmarks_fuzzy_open_delete_and_current_page_fetch(self):
        bm_file = os.path.join(self.tmpdir, "bookmarks.json")
        with patch("agent.tools.browser.BOOKMARKS_FILE", bm_file), \
             patch.object(self.a, "_get_current_tab", return_value=({"browser": "Safari", "title": "Python Docs", "url": "https://docs.python.org/3/"}, "")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")), \
             patch.object(self.a, "_ask", return_value=True):
            add = self.a.execute_tool("add_bookmark", {"url": "current"})
            self.assertTrue(add["ok"])
            self.assertEqual(add["name"], "Python Docs")

            # Fuzzy open by partial keyword
            op = self.a.execute_tool("open_bookmark", {"name": "python"})
            self.assertTrue(op["ok"])
            self.assertIn("https://docs.python.org/3/", op["action"])

            # Delete bookmark
            dl = self.a.execute_tool("delete_bookmark", {"name": "python"})
            self.assertTrue(dl["ok"])
            self.assertEqual(self.a.execute_tool("list_bookmarks", {})["count"], 0)

            # fetch_web(url="current") automatically reads Safari current tab
            with patch.object(self.a, "_fetch_html", return_value="<html><body><p>Hello Safari Page — static documentation content loaded cleanly.</p></body></html>"):
                fw = self.a.execute_tool("fetch_web", {"url": "current"})
            self.assertEqual(fw["url"], "https://docs.python.org/3/")
            self.assertIn("Hello Safari Page", fw["content"])

    def test_search_web_site_filter_freshness_and_fetch_top(self):
        captured = {}
        def fake_bing(q, use_cn=False, limit=8, freshness=""):
            captured["q"] = q
            captured["freshness"] = freshness
            return [
                {"title": "Doc A", "url": "https://docs.python.org/3/a.html", "snippet": "a"},
                {"title": "Doc B", "url": "https://docs.python.org/3/b.html", "snippet": "b"},
            ]
        def fake_fetch(url, **kwargs):
            return f"<html><body><main><p>Full body content for {url} " + ("detail " * 25) + "</p></main></body></html>"

        self.a._search_cache.clear()
        with patch.object(self.a, "_search_bing", side_effect=fake_bing), \
             patch.object(self.a, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a, "_fetch_html", side_effect=fake_fetch):
            res = self.a.execute_tool("search_web", {
                "query": "asyncio",
                "site_filter": "https://docs.python.org/3/",
                "freshness": "一周",
                "fetch_top": 2,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["site_filter"], "docs.python.org")
        self.assertEqual(res["freshness"], "week")
        self.assertTrue(captured["q"].startswith("site:docs.python.org "))
        self.assertEqual(captured["freshness"], "week")
        self.assertEqual(len(res.get("page_excerpts", [])), 2)
        self.assertIn("Full body content", res["page_excerpts"][0]["content"])

    def test_fetch_web_js_fallback_and_link_extraction(self):
        spa_stub = "<html><body><noscript>You need to enable JavaScript to run this app.</noscript></body></html>"
        fake_wk = {
            "ok": True,
            "title": "Rendered SPA",
            "url": "https://spa.example.com/app",
            "text": "Hydrated content from WebKit JS execution.",
            "links": [{"text": "Download PDF", "url": "https://spa.example.com/guide.pdf"}],
        }
        with patch.object(self.a, "_fetch_html", return_value=spa_stub), \
             patch("agent.tools.web_search.native_render_webpage", return_value=fake_wk) as mock_wk:
            res = self.a.execute_tool("fetch_web", {"url": "https://spa.example.com", "extract_links": True})
        self.assertEqual(res["render_engine"], "webkit")
        self.assertIn("Hydrated content", res["content"])
        self.assertEqual(res["links"][0]["url"], "https://spa.example.com/guide.pdf")
        mock_wk.assert_called_once()

        # Static HTML link extraction without triggering WebKit
        static_html = (
            "<html><body><main><p>" + ("Static content paragraph. " * 10) + "</p>"
            "<a href='/docs/start'>Get Started</a><a href='javascript:void(0)'>Ignore</a></main></body></html>"
        )
        with patch.object(self.a, "_fetch_html", return_value=static_html), \
             patch("agent.tools.web_search.native_render_webpage", side_effect=AssertionError("Should not run WebKit")):
            res2 = self.a.execute_tool("fetch_web", {"url": "https://example.org", "extract_links": True})
        self.assertEqual(res2["render_engine"], "curl")
        self.assertEqual(res2["links"], [{"text": "Get Started", "url": "https://example.org/docs/start"}])

    def test_download_file_confirmed_and_sandboxed(self):
        out_path = os.path.join(self.tmpdir, "sample.txt")

        def fake_curl(cmd, **kwargs):
            o_idx = cmd.index("-o") + 1
            with open(cmd[o_idx], "wb") as fh:
                fh.write(b"downloaded-ok")
            return unittest.mock.MagicMock(returncode=0, stdout="", stderr="")

        with patch.object(self.a, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_curl):
            res = self.a.execute_tool("download_file", {
                "url": "https://example.com/files/sample.txt",
                "dst": self.tmpdir,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["size_bytes"], 13)
        self.assertTrue(os.path.isfile(out_path))

        # Outside sandbox must be rejected
        bad = self.a.execute_tool("download_file", {
            "url": "https://example.com/a.txt",
            "dst": "/etc/evil.txt",
        })
        self.assertIn("outside allowed write scope", bad["error"])

    def test_realtime_weather_routing_and_lean_tool_needed_escalation(self):
        # Realtime weather query routes straight to web_search (3 tools, not 40!)
        self.assertFalse(self.a._is_chat_turn("今天东京的天气怎么样"))
        sel = self.a._select_tools("今天东京的天气怎么样")
        names = {t["function"]["name"] for t in sel}
        self.assertIn("search_web", names)
        self.assertNotIn("remember", names)
        self.assertLessEqual(len(names), 6)

        # When a pure chat turn escalates via TOOL_NEEDED, it loads lean 6-tool set (not all 40)
        # and does not inject an empty assistant message
        seen_tool_counts = []
        responses = [
            {"message": {"content": "TOOL_NEEDED"}},
            {"message": {"content": "这是查到的结果。"}},
        ]
        def fake_chat(msgs, tools=None, stream_cb=None):
            seen_tool_counts.append(len(tools) if tools else 0)
            # Ensure no empty assistant message was injected before re-querying
            self.assertFalse(any(m.get("role") == "assistant" and not m.get("content") and not m.get("tool_calls") for m in msgs))
            return responses.pop(0)

        with patch.object(self.a, "_chat", side_effect=fake_chat):
            reply = self.a.run_turn("帮我算个特别奇怪的东西")
        self.assertEqual(reply, "这是查到的结果。")
        self.assertEqual(seen_tool_counts[0], 0)
        self.assertLessEqual(seen_tool_counts[1], 6)

    def test_lazy_load_tools_pack_and_surgical_unloaded_recovery(self):
        # 1) Explicit load_tools("documents") expands tools cleanly without dumping all 40+
        seen_sets = []
        responses = [
            {"message": {"content": "TOOL_NEEDED"}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "load_tools", "arguments": {"pack": "documents"}}}]}},
            {"message": {"content": "文档工具已就绪。"}},
        ]
        def fake_chat(msgs, tools=None, stream_cb=None):
            seen_sets.append({t["function"]["name"] for t in tools} if tools else set())
            return responses.pop(0)

        with patch.object(self.a, "_chat", side_effect=fake_chat):
            reply = self.a.run_turn("帮我处理一下神秘材料")
        self.assertEqual(reply, "文档工具已就绪。")
        self.assertEqual(seen_sets[0], set())
        self.assertIn("load_tools", seen_sets[1])
        self.assertNotIn("pdf_tools", seen_sets[1])
        self.assertIn("pdf_tools", seen_sets[2])
        self.assertIn("read_document", seen_sets[2])
        self.assertLess(len(seen_sets[2]), 20)

        # 2) Calling an unloaded real tool triggers surgical pack load (never all 40+)
        self.a.messages = [self.a.messages[0]]
        seen_sets2 = []
        responses2 = [
            {"message": {"content": "TOOL_NEEDED"}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "browser_tabs", "arguments": {"action": "list"}}}]}},
            {"message": {"content": "已切换到 Safari 工具。"}},
        ]
        def fake_chat2(msgs, tools=None, stream_cb=None):
            seen_sets2.append({t["function"]["name"] for t in tools} if tools else set())
            return responses2.pop(0)

        with patch.object(self.a, "_chat", side_effect=fake_chat2):
            reply2 = self.a.run_turn("帮我看个特别隐蔽的东西")
        self.assertEqual(reply2, "已切换到 Safari 工具。")
        self.assertIn("browser_tabs", seen_sets2[2])
        self.assertNotIn("pdf_tools", seen_sets2[2])
        self.assertLess(len(seen_sets2[2]), 20)

        # 3) Unknown hallucinated tool name must never explode to 40+ tools
        base = self.a._fallback_core_tools()
        updated, hint = self.a._recover_unloaded_tools(base, ["get_magic_rate"])
        self.assertLessEqual(len(updated), 6)
        self.assertIn("load_tools", hint)

    def test_search_web_progressive_relaxation_recovers_from_over_filtering(self):
        attempts = []

        def fake_search_bing(q, limit=6, use_cn=True, freshness=""):
            if use_cn:
                attempts.append((q, freshness))
            if freshness or "site:" in q:
                return []
            return [{"title": "100 SGD to HKD", "url": "https://fx.example.com/sgd-hkd", "snippet": "100 SGD = 580 HKD"}]

        with patch.object(self.a, "_search_brave", return_value=[]), \
             patch.object(self.a, "_search_bing", side_effect=fake_search_bing), \
             patch.object(self.a, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a, "_try_instant_answer", return_value=None), \
             patch.object(self.a, "_open_url_in_browser", side_effect=AssertionError("Should not fall back to browser")):
            res = self.a.execute_tool("search_web", {
                "query": "100新加坡元兑换港币",
                "site_filter": "bankofchina.com",
                "freshness": "day",
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["relaxed"], ["dropped_freshness", "dropped_site_filter"])
        self.assertNotIn("site_filter", res)
        self.assertNotIn("freshness", res)
        self.assertEqual(
            attempts,
            [
                ("site:bankofchina.com 100新加坡元兑换港币", "day"),
                ("site:bankofchina.com 100新加坡元兑换港币", ""),
                ("100新加坡元兑换港币", ""),
            ],
        )

    def test_brave_parser_and_bing_poison_filter(self):
        brave_html = (
            '<div class="snippet" data-type="web">'
            '<cite class="snippet-url">https:// docs.python.org › 3 › library › asyncio.html</cite>'
            '<div class="title search-snippet-title">asyncio — Python Docs</div>'
            '<div class="generic-snippet"><div class="content">Write concurrent code using async/await.</div></div>'
            '</div>'
        )
        with patch.object(self.a, "_fetch_html", return_value=brave_html):
            res = self.a._search_brave("site:docs.python.org asyncio")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["url"], "https://docs.python.org/3/library/asyncio.html")
        self.assertIn("concurrent code", res[0]["snippet"])

        # Bing poison filter must drop unrelated results for currency queries
        poisoned = [
            {"title": "快递100-查快递", "url": "https://www.kuaidi100.com/", "snippet": "查快递寄快递"},
            {"title": "The 100 (TV Series)", "url": "https://www.imdb.com/title/tt2661044/", "snippet": "TV drama"},
        ]
        self.assertFalse(self.a._bing_results_relevant(poisoned, "100新加坡元兑换港币"))
        good = [{"title": "东京天气预报", "url": "https://weatheo.com/tokyo", "snippet": "东京今日气温 15°C"}]
        self.assertTrue(self.a._bing_results_relevant(good, "东京天气"))

    def test_instant_answers_weather_fx_stocks_gold_crypto_time(self):
        from agent.tools.instant_data import fetch_instant_answer

        def fake_fetch(url, **kwargs):
            if "open.er-api.com/v6/latest/SGD" in url:
                return json.dumps({"rates": {"HKD": 6.115}, "time_last_update_utc": "Sun, 06 Dec 2026 00:00:01 +0000"})
            if "open.er-api.com/v6/latest/USD" in url:
                return json.dumps({"rates": {"CNY": 7.25}})
            if "gold-api.com/price/XAU" in url:
                return json.dumps({"price": 3110.34768, "updatedAt": "2026-12-06T16:00:00Z"})
            if "coingecko.com" in url:
                return json.dumps({"bitcoin": {"usd": 95000, "cny": 688750, "usd_24h_change": 3.25}})
            if "smartbox.gtimg.cn" in url:
                return 'v_hint="sz~002352~\\u987a\\u4e30\\u63a7\\u80a1~sfkg~GP-A"'
            if "qt.gtimg.cn/q=usNVDA" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "英伟达", "NVDA.OQ", "138.81", "150.57", "140.05"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "2026-12-04 16:00:01", "-11.76", "-7.81", "141.18", "136.51"
                return 'v_usNVDA="' + "~".join(fields) + '";'
            if "qt.gtimg.cn/q=sz002352" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "顺丰控股", "002352", "42.50", "41.00", "41.20"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "20261204150000", "1.50", "3.66", "43.00", "41.10"
                return 'v_sz002352="' + "~".join(fields) + '";'
            if "wttr.in/" in url:
                return json.dumps({
                    "current_condition": [{"temp_C": "13", "FeelsLikeC": "12", "humidity": "85", "windspeedKmph": "14", "lang_zh": [{"value": "小雨"}]}],
                    "nearest_area": [{"areaName": [{"value": "Tokyo"}], "country": [{"value": "Japan"}]}],
                    "weather": [{"mintempC": "10", "maxtempC": "16"}, {"mintempC": "9", "maxtempC": "15"}],
                })
            return None

        t_ans = fetch_instant_answer("纽约现在几点", fake_fetch)
        self.assertIn("America/New_York", t_ans)

        fx_ans = fetch_instant_answer("100新加坡元现在可以兑换多少港币", fake_fetch)
        self.assertIn("611.50 HKD", fx_ans)

        g_ans = fetch_instant_answer("今天国际金价多少", fake_fetch)
        self.assertIn("$3,110.35", g_ans)
        self.assertIn("¥725.00 元/克", g_ans)

        c_ans = fetch_instant_answer("比特币现在价格是多少", fake_fetch)
        self.assertIn("$95,000.00", c_ans)
        self.assertIn("+3.25%", c_ans)

        s_ans = fetch_instant_answer("英伟达股价现在多少", fake_fetch)
        self.assertIn("英伟达", s_ans)
        self.assertIn("138.81 USD", s_ans)

        s2_ans = fetch_instant_answer("顺丰控股股价多少", fake_fetch)
        self.assertIn("顺丰控股", s2_ans)
        self.assertIn("42.50 CNY", s2_ans)

        w_ans = fetch_instant_answer("现在东京掉天气怎么样", fake_fetch)
        self.assertIn("13°C", w_ans)
        self.assertIn("小雨", w_ans)

    def test_link_dump_guard_blocks_lazy_url_list_and_allows_real_answers(self):
        lazy_reply = (
            "根据查询结果，以下是东京的天气预报信息：\n"
            "1. **AccuWeather**: [查看当前条件](https://www.accuweather.com/zh/jp/tokyo)\n"
            "2. **Ventusky**: [查看14天预报](https://www.ventusky.com/zh/tokyo)\n"
            "3. **中国天气网**: [查看10天预报](https://www.weather.com.cn/weather/103010100.shtml)\n"
            "4. **WeatherNews**: [查看东京天气](https://weathernews.jp/onebox/tenki/tokyo/)\n"
        )
        self.assertTrue(self.a._looks_link_dump(lazy_reply, ["search_web"], "现在东京天气怎么样"))
        # Real answer containing actual temperature must pass
        good_reply = "东京当前气温 13°C，小雨，今日 10°C ~ 16°C。参考：[AccuWeather](https://www.accuweather.com/zh/jp/tokyo)"
        self.assertFalse(self.a._looks_link_dump(good_reply, ["search_web"], "现在东京天气怎么样"))
        # If the user explicitly asked for links, allow link lists
        self.assertFalse(self.a._looks_link_dump(lazy_reply, ["search_web"], "给我几个东京天气网站的链接"))

    def test_youtube_search_works_without_ytdlp(self):
        fake_yt_html = (
            'var ytInitialData = {"contents":{"videoRenderer":{"videoId":"rfscVS0vtbw",'
            '"title":{"runs":[{"text":"Learn Python - Full Course"}]},'
            '"viewCountText":{"simpleText":"45,123,456 views"}}}};'
        )
        with patch("shutil.which", return_value=None), \
             patch.object(self.a, "_fetch_html", return_value=fake_yt_html), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")) as mock_open:
            res = self.a.execute_tool("search_video", {"site": "youtube", "query": "python tutorial", "sort": "views"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["opened"]["title"], "Learn Python - Full Course")
        self.assertEqual(res["opened"]["view_count"], 45123456)
        self.assertIn("watch?v=rfscVS0vtbw", res["opened"]["url"])
        mock_open.assert_called_once()

    def test_japanese_language_detection_fast_path_folders_and_slash_lang(self):
        # 1) Trilingual language detection
        self.assertEqual(ag.detect_lang("東京の今の天気は？"), "ja")
        self.assertEqual(ag.detect_lang("東京天気"), "ja")
        self.assertEqual(ag.detect_lang("今天东京的天气怎么样"), "zh")
        self.assertEqual(ag.detect_lang("What is the weather in Tokyo?"), "en")
        self.assertEqual(ag.detect_lang("hello", pref="ja"), "ja")

        # 2) Pure Japanese chat stays lightweight; Japanese tasks route cleanly
        self.assertTrue(self.a._is_chat_turn("こんにちは、元気ですか？"))
        self.assertFalse(self.a._is_chat_turn("東京の今の天気は？"))
        self.assertFalse(self.a._is_chat_turn("デスクトップのPDFを結合して"))
        sel = self.a._select_tools("デスクトップのPDFを結合して")
        names = {t["function"]["name"] for t in sel}
        self.assertIn("pdf_tools", names)

        # 3) Japanese folder alias mapping
        resolved = self.a._resolve("デスクトップ/demo.txt", must_exist=False)
        self.assertEqual(resolved, os.path.realpath(os.path.join(os.path.expanduser("~"), "Desktop", "demo.txt")))

        # 4) Japanese zero-LLM fast-path (open/close/bookmarks/clipboard/Safari tabs)
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            r_open = self.a.run_turn("YouTubeを開いて")
        self.assertEqual(r_open, "https://www.youtube.com を開きました")

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")):
            r_close = self.a.run_turn("サファリを閉じて")
        self.assertEqual(r_close, "Safari を終了しました")

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_load_bookmarks", return_value=[{"name": "Docs", "url": "https://docs.python.org"}]):
            r_bm = self.a.run_turn("ブックマーク一覧")
        self.assertIn("ブックマーク 1 件", r_bm)

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="clip-ja", stderr="")):
            r_clip = self.a.run_turn("クリップボードを読んで")
        self.assertEqual(r_clip, "clip-ja")

        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_is_safari_running", return_value=True), \
             patch.object(self.a, "_run_safari_applescript", return_value=("GitHub\thttps://github.com\n", "")):
            r_tab = self.a.run_turn("Safariの現在のタブ")
        self.assertIn("Safari 現在のタブ", r_tab)
        self.assertIn("https://github.com", r_tab)

        # Complex Japanese sentences must NOT be hijacked by fast path
        self.assertIsNone(self.a._try_fast_path("YouTubeを開いて要約して"))
        self.assertIsNone(self.a._try_fast_path("デスクトップを開いて"))

        # 5) /lang command switches UI messages to Japanese and back to auto + REPL banner smoke check
        sw = self.a._handle_slash_command("/lang ja")
        self.assertIn("言語モードを設定しました", sw)
        self.assertIn("組み込みコマンド", self.a._handle_slash_command("/help"))
        self.assertIn("リセット", self.a._handle_slash_command("/clear"))
        with patch("builtins.input", side_effect=EOFError):
            self.a.repl()
        self.a._handle_slash_command("/lang auto")
        with patch("builtins.input", side_effect=EOFError):
            self.a.repl()

    def test_japanese_instant_data_and_ocr_language_support(self):
        from agent.tools.instant_data import fetch_instant_answer
        from agent.tools import macos_native

        # Vision OCR Swift helper includes ja-JP
        self.assertIn('"ja-JP"', macos_native._VISION_OCR_SWIFT)

        def fake_fetch(url, **kwargs):
            if "open.er-api.com/v6/latest/USD" in url:
                return json.dumps({"rates": {"JPY": 152.5, "CNY": 7.25}})
            if "gold-api.com/price/XAU" in url:
                return json.dumps({"price": 3110.34768})
            if "coingecko.com" in url:
                return json.dumps({"bitcoin": {"usd": 90000, "cny": 650000, "jpy": 13725000, "usd_24h_change": 2.1}})
            if "qt.gtimg.cn/q=usTM" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "丰田汽车", "TM.N", "217.22", "212.10", "216.50"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "2026-12-04 16:00:01", "5.12", "2.41", "218.00", "215.00"
                return 'v_usTM="' + "~".join(fields) + '";'
            if "wttr.in/" in url and "lang=ja" in url:
                return json.dumps({
                    "current_condition": [{"temp_C": "13", "FeelsLikeC": "11", "humidity": "85", "windspeedKmph": "10", "lang_ja": [{"value": "小雨"}]}],
                    "nearest_area": [{"areaName": [{"value": "Tokyo"}], "country": [{"value": "Japan"}]}],
                    "weather": [{"mintempC": "9", "maxtempC": "15"}],
                })
            return None

        self.assertIn("Asia/Tokyo", fetch_instant_answer("東京は今何時ですか", fake_fetch))
        self.assertIn("15,250.00 JPY", fetch_instant_answer("100ドルは日本円でいくら？", fake_fetch))
        self.assertIn("円/g", fetch_instant_answer("今日の金価格はいくら？", fake_fetch))
        self.assertIn("JPY", fetch_instant_answer("ビットコインの現在価格は？", fake_fetch))
        self.assertIn("217.22 USD", fetch_instant_answer("トヨタの株価は？", fake_fetch))
        w_ja = fetch_instant_answer("東京の今の天気は？", fake_fetch)
        self.assertIn("13°C", w_ja)
        self.assertIn("小雨", w_ja)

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
            r1 = self.a._handle_slash_command("/profile add deepseek openai https://api.deepseek.com/v1 deepseek-chat sk-test-ds-123")
            self.assertIn("deepseek", r1)
            self.assertEqual(self.a.backend, "openai")
            self.assertEqual(self.a.model, "deepseek-chat")
            self.assertEqual(self.a.api_key, "sk-test-ds-123")
            self.assertEqual(vault["deepseek"], "sk-test-ds-123")

            # Verify plaintext JSON does NOT contain the API key
            with open(self.a.profiles_file, "r", encoding="utf-8") as fh:
                raw_json = fh.read()
            self.assertNotIn("sk-test-ds-123", raw_json)

            # Add Claude profile and switch back and forth with /use
            r2 = self.a._handle_slash_command("/profile add claude anthropic https://api.anthropic.com claude-sonnet-4-5 sk-ant-999")
            self.assertIn("claude", r2)
            self.assertEqual(self.a.backend, "anthropic")
            self.assertEqual(self.a.api_key, "sk-ant-999")

            r3 = self.a._handle_slash_command("/use deepseek")
            self.assertIn("deepseek", r3)
            self.assertEqual(self.a.backend, "openai")
            self.assertEqual(self.a.api_key, "sk-test-ds-123")

            listing = self.a._handle_slash_command("/profile")
            self.assertIn("* deepseek", listing)
            self.assertIn("claude", listing)
            self.assertNotIn("sk-test-ds-123", listing)

            # Remove profile deletes Keychain entry and falls back to ollama
            r4 = self.a._handle_slash_command("/profile rm deepseek")
            self.assertIn("Removed", r4)
            self.assertNotIn("deepseek", vault)
            self.assertEqual(self.a.profile_name, "ollama")
            self.assertEqual(self.a.backend, "ollama")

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
        with patch.object(oa_agent, "_urlopen_api", side_effect=fake_urlopen_oa):
            resp = oa_agent._chat(msgs, tools=oa_agent._fallback_core_tools())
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
        with patch.object(oa_agent, "_urlopen_api", return_value=FakeHTTPResp(sse_oa)):
            sresp = oa_agent._chat([{"role": "user", "content": "hi"}], tools=None, stream_cb=streamed.append)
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

        with patch.object(cl_agent, "_urlopen_api", side_effect=fake_urlopen_cl):
            cresp = cl_agent._chat(msgs, tools=cl_agent._fallback_core_tools())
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
        with patch.object(cl_agent, "_urlopen_api", return_value=FakeHTTPResp(sse_cl)):
            csresp = cl_agent._chat([{"role": "user", "content": "hi"}], tools=None, stream_cb=cl_streamed.append)
        self.assertEqual("".join(cl_streamed), "Hi Claude!")
        self.assertEqual(csresp["message"]["content"], "Hi Claude!")

    def test_p0_applescript_escaping_and_injection_rejection(self):
        from agent.tools.browser import _escape_applescript_string

        # 1) Escaper neutralizes quotes, backslashes, and all ASCII control characters via valid AppleScript
        escaped = _escape_applescript_string('Evil"App\\Name\n\r\t\x00')
        self.assertEqual(escaped, 'Evil\\"App\\\\Name\\n\\r\\t" & (character id 0) & "')
        self.assertFalse(any(ord(c) < 32 or ord(c) == 127 for c in escaped))

        # 2) close_app rejects control-char injection payloads before calling subprocess
        with patch("subprocess.run", side_effect=AssertionError("Must not run osascript on control chars")):
            bad = self.a.execute_tool("close_app", {"name": 'Safari"\ndo shell script "id"\n--'})
        self.assertIn("invalid control characters", bad.get("error", ""))

        # 3) close_app safely escapes quotes and backslashes when calling osascript
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")

        with patch("subprocess.run", side_effect=fake_run):
            ok = self.a.execute_tool("close_app", {"name": 'Demo"App\\1'})
        self.assertTrue(ok.get("ok"))
        self.assertEqual(captured["cmd"][:2], ["osascript", "-e"])
        self.assertIn('tell application "Demo\\"App\\\\1"', captured["cmd"][2])

    def test_p1_web_caches_thread_safe_under_concurrent_load(self):
        from concurrent.futures import ThreadPoolExecutor

        def fake_curl(url, timeout, max_bytes, headers, proxy):
            return f"<html><body>page:{url}</body></html>"

        def fake_bing(q, use_cn=False, limit=8, freshness=""):
            return [{"title": f"Result {q}", "url": f"https://example.org/{q}", "snippet": f"detail {q}"}]

        errors = []
        with patch.object(self.a, "_http_proxy", return_value=""), \
             patch.object(self.a, "_curl_once", side_effect=fake_curl), \
             patch.object(self.a, "_search_brave", return_value=[]), \
             patch.object(self.a, "_search_bing", side_effect=fake_bing), \
             patch.object(self.a, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a, "_try_instant_answer", return_value=None):

            def worker(idx):
                try:
                    for step in range(15):
                        k = (idx * 15 + step) % 90  # intentionally exceeds 64-entry eviction cap
                        html_out = self.a._fetch_html(f"https://example.org/p/{k}")
                        self.assertEqual(html_out, f"<html><body>page:https://example.org/p/{k}</body></html>")
                        s_out = self.a.execute_tool("search_web", {"query": f"topic{k}"})
                        self.assertTrue(s_out["ok"])
                        self.assertEqual(s_out["count"], 1)
                        url, _, _ = self.a._resolve_site_url(f"Site{k}")
                        self.assertTrue(url.startswith("https://example.org/"))
                except Exception as exc:
                    errors.append(exc)

            with ThreadPoolExecutor(max_workers=10) as ex:
                list(ex.map(worker, range(10)))

        self.assertEqual(errors, [])
        self.assertLessEqual(len(self.a._html_cache), 64)
        self.assertLessEqual(len(self.a._search_cache), 64)
        self.assertLessEqual(len(self.a._site_cache), 128)

    def test_p1_offline_network_parsers_positive_and_negative(self):
        from agent.tools.instant_data import _format_gtimg_quote

        # 1) _search_bing HTML block parsing (positive with wrapped URL + negative poisoned & empty HTML)
        real_url = "https://www.python.org/downloads/"
        b64 = base64.urlsafe_b64encode(real_url.encode()).decode().rstrip("=")
        bing_good_html = (
            '<ol id="b_results">'
            f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{b64}">Download <b>Python</b></a></h2>'
            '<p>Official &amp; latest Python releases.</p></li>'
            f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{b64}">Duplicate Python</a></h2><p>dup</p></li>'
            '</ol>'
        )
        with patch.object(self.a, "_fetch_html", return_value=bing_good_html):
            b_res = self.a._search_bing("Python download", use_cn=True)
        self.assertEqual(len(b_res), 1)
        self.assertEqual(b_res[0]["url"], real_url)
        self.assertEqual(b_res[0]["title"], "Download Python")
        self.assertIn("Official & latest", b_res[0]["snippet"])

        # Negative: Bing query-truncation poison ("100" -> 快递100) must be rejected
        bing_poison_html = (
            '<li class="b_algo"><h2><a href="https://www.kuaidi100.com/">快递100-查快递</a></h2><p>查快递寄快递</p></li>'
            '<li class="b_algo"><h2><a href="https://www.imdb.com/title/tt2661044/">The 100</a></h2><p>TV series</p></li>'
        )
        with patch.object(self.a, "_fetch_html", return_value=bing_poison_html):
            self.assertEqual(self.a._search_bing("100新加坡元兑换港币", use_cn=True), [])
        with patch.object(self.a, "_fetch_html", return_value="<html><body>No results</body></html>"):
            self.assertEqual(self.a._search_bing("Python", use_cn=True), [])

        # 2) _search_brave HTML parsing (cloaked cite breadcrumb + truncated ellipsis + direct href + negative)
        brave_html = (
            '<div class="snippet" data-type="web">'
            '<a href="/go/v1/abc"><cite class="snippet-url">https:// docs.python.org › 3 › library › ... › asyncio</cite>'
            '<div class="title search-snippet-title">Asyncio Guide</div></a>'
            '<div class="generic-snippet"><div class="content">Async I/O &amp; coroutines.</div></div></div>'
            '<div class="snippet" data-type="web">'
            '<a href="https://realpython.com/async-io-python/">'
            '<div class="title search-snippet-title">Real Python Async</div></a>'
            '<div class="snippet-description">Hands-on tutorial.</div></div>'
            '<div class="snippet" data-type="web"><div class="broken">missing title</div></div>'
        )
        with patch.object(self.a, "_fetch_html", return_value=brave_html):
            br_res = self.a._search_brave("asyncio")
        self.assertEqual(len(br_res), 2)
        self.assertEqual(br_res[0]["url"], "https://docs.python.org/3/library")
        self.assertEqual(br_res[0]["snippet"], "Async I/O & coroutines.")
        self.assertEqual(br_res[1]["url"], "https://realpython.com/async-io-python/")
        with patch.object(self.a, "_fetch_html", return_value="<html><body>Empty page</body></html>"):
            self.assertEqual(self.a._search_brave("asyncio"), [])

        # 3) _search_duckduckgo HTML parsing (standard block, bare result__a fallback, negative)
        ddg_html = (
            '<div class="result results_links results_links_deep">'
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F">Python 3 Docs</a>'
            '<a class="result__snippet">Standard library &amp; reference.</a></div></div>'
        )
        with patch.object(self.a, "_fetch_html", return_value=ddg_html):
            ddg_res = self.a._search_duckduckgo("python")
        self.assertEqual(len(ddg_res), 1)
        self.assertEqual(ddg_res[0]["url"], "https://docs.python.org/3/")
        self.assertIn("Standard library & reference", ddg_res[0]["snippet"])

        ddg_bare = '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">Example A</a>'
        with patch.object(self.a, "_fetch_html", return_value=ddg_bare):
            ddg_res2 = self.a._search_duckduckgo("example")
        self.assertEqual(len(ddg_res2), 1)
        self.assertEqual(ddg_res2[0]["url"], "https://example.com/a")
        with patch.object(self.a, "_fetch_html", return_value="<html><body>captcha</body></html>"):
            self.assertEqual(self.a._search_duckduckgo("python"), [])

        # 4) _yt_web_search videoRenderer parsing (positive with unicode & dedup + negative)
        yt_html = (
            '"videoRenderer":{"videoId":"abcDEF12345","title":{"runs":[{"text":"\\u97f3\\u697d Mix"}]},'
            '"viewCountText":{"simpleText":"1,234,567 views"}},'
            '"videoRenderer":{"videoId":"abcDEF12345","title":{"runs":[{"text":"Dup"}]},'
            '"viewCountText":{"simpleText":"999 views"}},'
            '"videoRenderer":{"videoId":"xyz98765432","title":{"runs":[{"text":"Second Video"}]}}'
        )
        with patch.object(self.a, "_fetch_html", return_value=yt_html), \
             patch.object(self.a, "_search_brave", return_value=[]):
            yt_res = self.a._yt_web_search("music", count=5)
        self.assertEqual(len(yt_res), 2)
        self.assertEqual(yt_res[0]["title"], "音楽 Mix")
        self.assertEqual(yt_res[0]["view_count"], 1234567)
        self.assertIn("watch?v=abcDEF12345", yt_res[0]["url"])
        self.assertIsNone(yt_res[1]["view_count"])
        with patch.object(self.a, "_fetch_html", return_value="<html>no videos</html>"), \
             patch.object(self.a, "_search_brave", return_value=[]):
            self.assertEqual(self.a._yt_web_search("music"), [])

        # 5) instant_data._format_gtimg_quote (stocks, indices, malformed/zero negative cases)
        def make_gtimg(code, name, sym, cur, chg, pct):
            f = [""] * 40
            f[1], f[2], f[3], f[4], f[5] = name, sym, cur, "100.00", "101.00"
            f[30], f[31], f[32], f[33], f[34] = "2026-12-07 15:00:00", chg, pct, "110.00", "99.00"
            return f'v_{code}="' + "~".join(f) + '";'

        self.assertIn("1513.00 CNY", _format_gtimg_quote("sh600519", make_gtimg("sh600519", "贵州茅台", "600519", "1513.00", "28.00", "1.89")))
        self.assertIn("334.40 HKD", _format_gtimg_quote("hk00700", make_gtimg("hk00700", "腾讯控股", "00700", "334.40", "-7.40", "-2.17")))
        self.assertIn("24186.78点", _format_gtimg_quote("usIXIC", make_gtimg("usIXIC", "纳斯达克", ".IXIC", "24186.78", "-586.24", "-2.37")))
        self.assertIsNone(_format_gtimg_quote("sh600519", ""))
        self.assertIsNone(_format_gtimg_quote("sh600519", 'v_sh600519="short~only";'))
        self.assertIsNone(_format_gtimg_quote("sh600519", make_gtimg("sh600519", "停牌", "600519", "0.00", "0", "0")))

        # 6) Unwrap negative/edge inputs & _html_to_text noise stripping
        self.assertEqual(self.a._unwrap_bing_url("https://www.bing.com/ck/a?u=a1!!!invalid"), "https://www.bing.com/ck/a?u=a1!!!invalid")
        self.assertEqual(self.a._unwrap_ddg_url("https://plain.example.com"), "https://plain.example.com")
        self.assertEqual(self.a._html_to_text("<script>bad()</script><style>body{}</style><p>Clean</p>"), "Clean")

    def test_p2_data_driven_trilingual_routing_equivalence(self):
        from agent.config import TOOL_GROUP_KEYWORDS, TOOL_GROUPS

        # Every tool group must have an en/zh/ja keyword spec and compiled regex
        self.assertEqual(set(TOOL_GROUP_KEYWORDS), set(TOOL_GROUPS))
        self.assertEqual(set(ag.TOOL_GROUP_RE), set(TOOL_GROUPS))

        # Positive trilingual routing samples across every major group
        samples = [
            ("read notes.txt", "read_file"),
            ("扫描桌面目录", "scan_folder"),
            ("デスクトップのファイルを読んで", "read_file"),
            ("find recent pdfs using spotlight", "spotlight_search"),
            ("最近3天内修改的文档", "spotlight_search"),
            ("スポットライトで検索", "spotlight_search"),
            ("rename files in folder", "regex_replace"),
            ("批量重命名这些文件", "regex_replace"),
            ("ファイル名を一括リネーム", "regex_replace"),
            ("read slides.pptx", "read_document"),
            ("查看这份表格", "read_document"),
            ("スライドの資料を確認", "read_document"),
            ("OCR screenshot.png", "ocr_image"),
            ("识别图片文字", "ocr_image"),
            ("スクショの文字認識", "ocr_image"),
            ("merge pdf files", "pdf_tools"),
            ("合并两个pdf", "pdf_tools"),
            ("PDFを結合して", "pdf_tools"),
            ("create zip archive", "create_archive"),
            ("压缩这个目录", "create_archive"),
            ("フォルダを圧縮して", "create_archive"),
            ("convert docx to pdf", "convert_file"),
            ("把课件转成pdf", "convert_file"),
            ("PDFに変換して", "convert_file"),
            ("resize photo.png", "process_image"),
            ("把这张图片缩小", "process_image"),
            ("画像をリサイズ", "process_image"),
            ("backup my folder", "backup_folder"),
            ("备份桌面", "backup_folder"),
            ("バックアップを作成", "backup_folder"),
            ("read clipboard", "clipboard"),
            ("看看剪贴板", "clipboard"),
            ("クリップボードを確認", "clipboard"),
            ("remember my preference", "remember"),
            ("记住我喜欢简洁回复", "remember"),
            ("これを覚えておいて", "remember"),
            ("check Tokyo weather", "search_web"),
            ("100新加坡元兑换港币", "search_web"),
            ("東京の今の天気は？", "search_web"),
            ("download https://example.com/a.zip", "download_file"),
            ("下载这个文件", "download_file"),
            ("このファイルをダウンロード", "download_file"),
            ("show current tab", "browser_tabs"),
            ("查看Safari浏览历史", "browser_history"),
            ("Safariの閲覧履歴を調べて", "browser_history"),
            ("play piano video on youtube", "search_video"),
            ("去B站看视频", "search_video"),
            ("ユーチューブで動画再生", "search_video"),
            ("list my bookmarks", "bookmarks"),
            ("查看我的书签", "bookmarks"),
            ("ブックマーク一覧", "bookmarks"),
            ("open Safari app", "app_control"),
            ("关闭微信", "app_control"),
            ("サファリを起動", "app_control"),
        ]
        for query, expected_tool in samples:
            self.assertFalse(self.a._is_chat_turn(query), f"Expected tool turn: {query}")
            sel = self.a._select_tools(query)
            self.assertIsNotNone(sel, f"No tools selected for: {query}")
            names = {t["function"]["name"] for t in sel}
            self.assertIn(expected_tool, names, f"{expected_tool} missing for: {query}")

        # Negative pure-chat controls across EN / ZH / JA must remain lightweight chat turns
        for chat_msg in (
            "Hello, how are you?",
            "Tell me a short joke",
            "你好，今天心情不错",
            "给我讲个冷笑话",
            "こんにちは、元気ですか？",
            "面白いジョークを言って",
        ):
            self.assertTrue(self.a._is_chat_turn(chat_msg), f"Should stay pure chat: {chat_msg}")

    def test_p2_fetch_policy_and_structure_drift_degradation(self):
        # 1) Unified _fetch_with_policy retries transient failures cleanly
        calls = {"n": 0}

        def flaky_curl(url, timeout, max_bytes, headers, proxy):
            calls["n"] += 1
            return None if calls["n"] == 1 else "<html><body>recovered</body></html>"

        with patch.object(self.a, "_http_proxy", return_value=""), \
             patch.object(self.a, "_curl_once", side_effect=flaky_curl):
            body = self.a._fetch_html("https://retry-demo.example.org/p", retries=2)
        self.assertEqual(body, "<html><body>recovered</body></html>")
        self.assertEqual(calls["n"], 2)

        # 2) Receiving HTML without expected engine markers attaches explicit degradation_notice
        redesigned_html = "<html><body><div class='totally-new-layout'>No old markers here</div></body></html>"
        with patch.object(self.a, "_fetch_html", return_value=redesigned_html), \
             patch.object(self.a, "_try_instant_answer", return_value=None), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            res = self.a.execute_tool("search_web", {"query": "redesign_drift_probe"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 0)
        self.assertTrue(res.get("degraded"))
        self.assertIn("markup may have changed", res.get("degradation_notice", ""))

        # 3) YouTube search without videoRenderer marker also surfaces degradation notice
        with patch("shutil.which", return_value=None), \
             patch.object(self.a, "_fetch_html", return_value=redesigned_html), \
             patch.object(self.a, "_open_url_in_browser", return_value=(True, "")):
            yt_res = self.a.execute_tool("search_web", {"site": "youtube", "query": "yt_drift_probe"})
        self.assertTrue(yt_res.get("degraded"))
        self.assertIn("youtube_web", yt_res.get("degradation_notice", ""))

    def test_apple_datetime_parser_and_rrule_expansion(self):
        import datetime as _dt
        from agent.tools.apple_apps import (
            _expand_rrule_occurrences,
            _format_notes_html,
            _parse_datetime_spec,
        )

        ref = _dt.datetime(2026, 12, 7, 20, 0)  # Monday
        self.assertEqual(_parse_datetime_spec("2026-12-08 15:30", now=ref)["parts"], [2026, 12, 8, 15, 30])
        self.assertTrue(_parse_datetime_spec("2026-12-08 15:30", now=ref)["has_time"])
        self.assertFalse(_parse_datetime_spec("2026-12-08", now=ref)["has_time"])
        self.assertEqual(_parse_datetime_spec("tomorrow 14:15", now=ref)["parts"], [2026, 12, 8, 14, 15])
        self.assertEqual(_parse_datetime_spec("明天下午3点", now=ref)["parts"], [2026, 12, 8, 15, 0])
        self.assertEqual(_parse_datetime_spec("明天上午9点半", now=ref)["parts"], [2026, 12, 8, 9, 30])
        self.assertEqual(_parse_datetime_spec("后天", now=ref)["parts"][:3], [2026, 12, 9])
        self.assertEqual(_parse_datetime_spec("明日の10:45", now=ref)["parts"], [2026, 12, 8, 10, 45])
        self.assertEqual(_parse_datetime_spec("+3d 08:00", now=ref)["parts"], [2026, 12, 10, 8, 0])
        self.assertEqual(_parse_datetime_spec("16:45", now=ref)["parts"], [2026, 12, 7, 16, 45])
        with self.assertRaises(ValueError):
            _parse_datetime_spec("not-a-valid-date", now=ref)

        # Notes HTML escapes unsafe tags and quotes cleanly
        html_out = _format_notes_html('Trip <2026> & "Plan"', "Line 1 <script>alert(1)</script>\n\nLine 2")
        self.assertIn("<h1>Trip &lt;2026&gt; &amp; &quot;Plan&quot;</h1>", html_out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_out)
        self.assertIn("<div><br></div>", html_out)

        # Calendar recurrence expansion: weekly Mon/Wed with an excluded date
        ev_weekly = {
            "uid": "u-wk",
            "title": "Team Standup",
            "calendar": "Work",
            "start": "2026-11-02 10:00",
            "end": "2026-11-02 10:30",
            "all_day": False,
            "location": "Zoom",
            "notes": "",
            "recurrence": "FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE",
            "excluded_dates": ["2026-12-09 10:00"],
        }
        occs = _expand_rrule_occurrences(
            ev_weekly,
            _dt.datetime(2026, 12, 7, 0, 0),
            _dt.datetime(2026, 12, 15, 0, 0),
        )
        starts = [o["start"] for o in occs]
        self.assertEqual(starts, ["2026-12-07 10:00", "2026-12-14 10:00"])
        self.assertTrue(all(o["recurring"] for o in occs))

        # Daily with COUNT limit
        ev_daily = {
            "uid": "u-day",
            "title": "Check-in",
            "calendar": "Work",
            "start": "2026-12-07 09:00",
            "end": "2026-12-07 09:15",
            "recurrence": "FREQ=DAILY;INTERVAL=2;COUNT=3",
        }
        d_occs = _expand_rrule_occurrences(
            ev_daily,
            _dt.datetime(2026, 12, 7, 0, 0),
            _dt.datetime(2026, 12, 20, 0, 0),
        )
        self.assertEqual([o["start"] for o in d_occs], ["2026-12-07 09:00", "2026-12-09 09:00", "2026-12-11 09:00"])

    def test_finder_selection_reveal_and_pdf_merge_combo(self):
        from pypdf import PdfWriter

        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")
        pdf1 = os.path.join(self.tmpdir, "part1.pdf")
        pdf2 = os.path.join(self.tmpdir, "part2.pdf")
        for p in (pdf1, pdf2):
            w = PdfWriter()
            w.add_blank_page(width=200, height=200)
            with open(p, "wb") as fh:
                w.write(fh)

        # 1) finder_selection enriches JXA output with size/ext/display_path
        with patch.object(
            self.a, "_run_jxa",
            return_value=({"ok": True, "paths": [pdf1, pdf2], "current_folder": self.tmpdir}, ""),
        ):
            sel = self.a.execute_tool("finder_selection", {})
        self.assertTrue(sel["ok"])
        self.assertEqual(sel["count"], 2)
        self.assertEqual(sel["paths"], [os.path.realpath(pdf1), os.path.realpath(pdf2)])
        self.assertEqual(sel["selected"][0]["ext"], "pdf")
        self.assertGreater(sel["selected"][0]["size"], 0)

        # 2) reveal_in_finder resolves loose name and calls `open -R`
        seen_cmds = []

        def fake_open(cmd, **kw):
            seen_cmds.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("subprocess.run", side_effect=fake_open):
            rev = self.a.execute_tool("reveal_in_finder", {"path": "part1"})
        self.assertTrue(rev["ok"])
        self.assertEqual(seen_cmds[0], ["open", "-R", os.path.realpath(pdf1)])

        # 3) Multi-step combo: "把 Finder 选中的几个 PDF 合并" loads BOTH finder_selection + pdf_tools on Round 1
        merged_out = os.path.join(self.tmpdir, "merged.pdf")
        seen_tool_sets = []
        replies = iter([
            {"message": {"content": "", "tool_calls": [{"function": {"name": "finder_selection", "arguments": {}}}]}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "pdf_tools", "arguments": {"action": "merge", "files": [os.path.realpath(pdf1), os.path.realpath(pdf2)], "dst": merged_out}}}]}},
            {"message": {"content": "已把 Finder 选中的 2 个 PDF 合并为 merged.pdf。"}},
        ])

        def fake_chat(msgs, tools=None, stream_cb=None):
            seen_tool_sets.append({t["function"]["name"] for t in (tools or [])})
            return next(replies)

        with patch.object(self.a, "_chat", side_effect=fake_chat), \
             patch.object(self.a, "_run_jxa", return_value=({"ok": True, "paths": [pdf1, pdf2], "current_folder": self.tmpdir}, "")), \
             patch.object(self.a, "_ask", return_value=True):
            reply = self.a.run_turn("把 Finder 选中的几个 PDF 合并")
        self.assertIn("merged.pdf", reply)
        self.assertTrue(os.path.isfile(merged_out))
        self.assertIn("finder", seen_tool_sets[0])
        self.assertIn("pdf_tools", seen_tool_sets[0])
        self.assertLess(len(seen_tool_sets[0]), 12)

    def test_apple_notes_reminders_and_calendar_workflows(self):
        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")

        # 1) Automation -1743 TCC error surfaces localized System Settings guidance
        with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="execution error: Not authorized to send Apple events to Notes. (-1743)")):
            self.a.active_lang = "zh"
            tcc_err_zh = self.a.execute_tool("apple_notes", {"action": "list"})
            self.a.active_lang = "en"
            tcc_err_en = self.a.execute_tool("apple_notes", {"action": "list"})
            self.a.active_lang = "ja"
            tcc_err_ja = self.a.execute_tool("apple_notes", {"action": "list"})
        self.assertIn("自动化权限", tcc_err_zh["error"])
        self.assertIn("Automation permission", tcc_err_en["error"])
        self.assertIn("オートメーション権限", tcc_err_ja["error"])
        self.assertIn("Notes", tcc_err_en["error"])
        self.a.active_lang = "en"

        # 2) Notes create: cancel vs confirm + JSON argv payload (zero source interpolation)
        with patch.object(self.a, "_ask", return_value=False):
            cancelled = self.a.execute_tool("apple_notes", {"action": "create", "title": "Secret", "body": "Body"})
        self.assertTrue(cancelled.get("cancelled"))

        captured_jxa_cmds = []

        def fake_jxa_subproc(cmd, **kw):
            captured_jxa_cmds.append(cmd)
            payload = json.loads(cmd[-1])
            if payload.get("action") == "create" and "html_body" in payload:
                return MagicMock(returncode=0, stdout=json.dumps({"ok": True, "id": "note-1", "title": payload["title"], "folder": "Notes"}), stderr="")
            return MagicMock(returncode=0, stdout=json.dumps({"ok": True}), stderr="")

        malicious_title = 'Quote" \\ \n do shell script "whoami"'
        with patch.object(self.a, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_jxa_subproc):
            created = self.a.execute_tool("apple_notes", {"action": "create", "title": malicious_title, "body": "Line 1\nLine 2"})
        self.assertTrue(created["ok"])
        # User payload is strictly passed in argv[-1], never interpolated into script source (cmd[4])
        self.assertNotIn("whoami", captured_jxa_cmds[0][4])
        sent_payload = json.loads(captured_jxa_cmds[0][-1])
        self.assertEqual(sent_payload["title"], malicious_title)
        self.assertIn("&quot;", sent_payload["html_body"])

        # 3) Reminders: create + complete (ambiguous protection vs exact match)
        with patch.object(self.a, "_ask", return_value=True), \
             patch.object(self.a, "_run_jxa", return_value=({"ok": True, "id": "r-1", "title": "提交报销单", "list": "工作", "due": "2026-12-08 15:00"}, "")) as mock_jxa:
            r_add = self.a.execute_tool("apple_reminders", {"action": "create", "title": "提交报销单", "due": "2026-12-08 15:00", "priority": "high", "list_name": "工作"})
        self.assertTrue(r_add["ok"])
        self.assertEqual(mock_jxa.call_args[1]["payload"]["priority"], 1)
        self.assertTrue(mock_jxa.call_args[1]["payload"]["has_time"])

        # Ambiguous complete must fail WITHOUT invoking _ask
        ambig_items = [
            {"id": "r-1", "title": "买牛奶", "list": "家庭", "due": ""},
            {"id": "r-2", "title": "买牛奶和鸡蛋", "list": "家庭", "due": ""},
        ]
        with patch.object(self.a, "_run_jxa", return_value=({"ok": True, "reminders": ambig_items}, "")), \
             patch.object(self.a, "_ask") as mock_ask:
            amb = self.a.execute_tool("apple_reminders", {"action": "complete", "title": "牛奶"})
        self.assertIn("error", amb)
        self.assertEqual(len(amb.get("candidates", [])), 2)
        mock_ask.assert_not_called()

        # Unique complete prompts _ask and calls complete_by_id
        with patch.object(
            self.a, "_run_jxa",
            side_effect=[
                ({"ok": True, "reminders": [ambig_items[0]]}, ""),
                ({"ok": True, "id": "r-1", "title": "买牛奶", "list": "家庭"}, ""),
            ],
        ), patch.object(self.a, "_ask", return_value=True):
            done = self.a.execute_tool("apple_reminders", {"action": "complete", "title": "买牛奶"})
        self.assertTrue(done["ok"])

        # 4) Calendar: events with recurring expansion + create validation
        raw_cal = {
            "ok": True,
            "events": [
                {"uid": "e1", "title": "Product Review", "calendar": "Work", "start": "2026-12-08 15:00", "end": "2026-12-08 16:00", "all_day": False, "location": "Room A", "notes": "", "recurrence": ""},
                {"uid": "e2", "title": "Weekly Sync", "calendar": "Work", "start": "2026-11-03 10:00", "end": "2026-11-03 10:30", "all_day": False, "location": "", "notes": "", "recurrence": "FREQ=WEEKLY;INTERVAL=1"},
            ],
        }
        with patch.object(self.a, "_run_jxa", return_value=(raw_cal, "")):
            evs = self.a.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-08", "days": 1})
        self.assertTrue(evs["ok"])
        self.assertEqual([e["title"] for e in evs["events"]], ["Weekly Sync", "Product Review"])
        self.assertTrue(evs["events"][0]["recurring"])

        # Create calendar event defaults end to +1 hour and validates end > start
        bad_ev = self.a.execute_tool("apple_calendar", {"action": "create", "title": "Bad", "start": "2026-12-08 15:00", "end": "2026-12-08 14:00"})
        self.assertIn("end time", bad_ev["error"].lower())
        with patch.object(self.a, "_ask", return_value=True), \
             patch.object(self.a, "_run_jxa", return_value=({"ok": True, "uid": "u-new", "title": "Demo", "calendar": "Work", "start": "2026-12-08 15:00", "end": "2026-12-08 16:00"}, "")) as mock_cal:
            ok_ev = self.a.execute_tool("apple_calendar", {"action": "create", "title": "Demo", "start": "2026-12-08 15:00"})
        self.assertTrue(ok_ev["ok"])
        self.assertEqual(mock_cal.call_args[1]["payload"]["end_parts"], [2026, 12, 8, 16, 0])

        # Verify audit log recorded write operations
        with open(self.a.audit_log, "r", encoding="utf-8") as fh:
            audit_lines = [json.loads(ln) for ln in fh if ln.strip()]
        audited_tools = {rec["tool"] for rec in audit_lines}
        self.assertTrue({"apple_notes", "apple_reminders", "apple_calendar"}.issubset(audited_tools))

    def test_apple_shortcuts_list_run_inputs_and_safety(self):
        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")
        sample_file = os.path.join(self.tmpdir, "photo.txt")
        with open(sample_file, "w", encoding="utf-8") as fh:
            fh.write("img")

        # 1) List + query filter + folders
        with patch.object(self.a, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="Dark Mode\nSummarize Clipboard\nDaily Brief\n", stderr="")):
            lst = self.a.execute_tool("apple_shortcuts", {"action": "list", "query": "dark"})
        self.assertTrue(lst["ok"])
        self.assertEqual(lst["shortcuts"], ["Dark Mode"])

        # 2) Control-character injection rejected
        with patch.object(self.a, "_shortcuts_bin", return_value="/usr/bin/shortcuts"):
            bad = self.a.execute_tool("apple_shortcuts", {"action": "run", "name": "Bad\nName"})
        self.assertIn("invalid control characters", bad["error"])

        # 3) Nonexistent shortcut returns fuzzy candidates without invoking _ask
        with patch.object(self.a, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch.object(self.a, "_list_shortcuts_raw", return_value=(["Dark Mode", "Daily Brief"], "")), \
             patch.object(self.a, "_ask") as mock_ask:
            miss = self.a.execute_tool("apple_shortcuts", {"action": "run", "name": "Dark"})
        self.assertIn("not found", miss["error"].lower())
        self.assertEqual(miss["candidates"], ["Dark Mode"])
        mock_ask.assert_not_called()

        # 4) Confirmed run passes input_text temp file + input_files, captures output, and cleans up temp files
        captured_cmds = []
        created_tmps = []

        def fake_run_shortcut(cmd, **kw):
            captured_cmds.append(list(cmd))
            # Inspect input temp file exists during execution, write output file at -o path
            for idx, tok in enumerate(cmd):
                if tok == "-i" and idx + 1 < len(cmd) and "mac-agent-sc-in-" in cmd[idx + 1]:
                    created_tmps.append(cmd[idx + 1])
                    self.assertTrue(os.path.isfile(cmd[idx + 1]))
                if tok == "-o" and idx + 1 < len(cmd):
                    created_tmps.append(cmd[idx + 1])
                    with open(cmd[idx + 1], "w", encoding="utf-8") as fh:
                        fh.write("Shortcut output OK")
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch.object(self.a, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch.object(self.a, "_list_shortcuts_raw", return_value=(["Dark Mode", "Daily Brief"], "")), \
             patch.object(self.a, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_run_shortcut):
            ran = self.a.execute_tool("apple_shortcuts", {
                "action": "run",
                "name": "dark mode",  # case-insensitive exact match → "Dark Mode"
                "input_text": "hello shortcut",
                "input_files": ["photo.txt"],
            })
        self.assertTrue(ran["ok"])
        self.assertEqual(ran["name"], "Dark Mode")
        self.assertEqual(ran["output"], "Shortcut output OK")
        self.assertIn(os.path.realpath(sample_file), captured_cmds[0])
        self.assertEqual(len(created_tmps), 2)
        for tmp in created_tmps:
            self.assertFalse(os.path.exists(tmp), f"Temp file not cleaned up: {tmp}")

    def test_apple_productivity_trilingual_routing_fast_path_and_protocols(self):
        import io

        # 1) Trilingual surgical routing for all 5 new groups
        samples = [
            ("show selected files in Finder", "finder"),
            ("在访达里定位这个文件", "finder"),
            ("Finderで選択中のPDFを結合して", "finder"),
            ("search my notes for passport", "apple_notes"),
            ("新建一条备忘录：明天买牛奶", "apple_notes"),
            ("メモを検索して", "apple_notes"),
            ("add a reminder to submit report", "apple_reminders"),
            ("加一个明天上午9点的待办提醒", "apple_reminders"),
            ("リマインダー一覧を見せて", "apple_reminders"),
            ("check tomorrow's calendar schedule", "apple_calendar"),
            ("查一下今明两天有什么日程", "apple_calendar"),
            ("明日の予定を教えて", "apple_calendar"),
            ("run my Dark Mode shortcut", "apple_shortcuts"),
            ("列出我的快捷指令", "apple_shortcuts"),
            ("ショートカット一覧を表示", "apple_shortcuts"),
        ]
        for query, expected_tool in samples:
            self.assertFalse(self.a._is_chat_turn(query), f"Should route to tools: {query}")
            sel = self.a._select_tools(query)
            self.assertIsNotNone(sel)
            names = {t["function"]["name"] for t in sel}
            self.assertIn(expected_tool, names, f"{expected_tool} missing for: {query}")

        # 2) load_tools("apple") and aliases expand the apple pack cleanly
        for alias in ("apple", "finder", "notes", "reminders", "calendar", "shortcuts"):
            res = self.a._tool_load_tools({"pack": alias})
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack"], "apple")
            self.assertIn("apple_calendar", res["loaded_tools"])

        # 3) Fast-path triggers for simple Finder selection & Shortcuts list, NOT compound tasks
        with patch.object(
            self.a, "execute_tool",
            return_value={"ok": True, "count": 1, "selected": [{"display_path": "a.pdf", "is_dir": False}], "current_folder": "."},
        ):
            self.assertIn("a.pdf", self.a._try_fast_path("查看访达选中的文件"))
            self.assertIn("a.pdf", self.a._try_fast_path("show finder selection"))
            self.assertIn("a.pdf", self.a._try_fast_path("Finderで選択中のファイル"))
        self.assertIsNone(self.a._try_fast_path("把 Finder 选中的几个 PDF 合并"))

        with patch.object(self.a, "execute_tool", return_value={"ok": True, "count": 2, "shortcuts": ["Morning", "Night"]}):
            self.assertIn("Morning", self.a._try_fast_path("列出我的快捷指令"))
            self.assertIn("Night", self.a._try_fast_path("list shortcuts"))
            self.assertIn("Morning", self.a._try_fast_path("ショートカット一覧"))

        # 4) Protocol adapter round-trip check (OpenAI + Anthropic) with new Apple tool schemas & results
        class FakeResp:
            def __init__(self, payload):
                self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))
            def read(self):
                return self._buf.read()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        apple_tools = self.a._merge_tool_names([], ["finder", "apple_calendar", "apple_shortcuts"])
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "check today's schedule"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c_cal", "function": {"name": "apple_calendar", "arguments": {"action": "events", "days": 2}}}]},
            {"role": "tool", "tool_call_id": "c_cal", "content": json.dumps({"ok": True, "count": 1, "events": [{"title": "Standup", "start": "2026-12-08 10:00"}]})},
        ]

        oa = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="openai", base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-test")
        seen_oa = {}
        with patch.object(oa, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_oa.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"choices": [{"message": {"role": "assistant", "content": "You have Standup tomorrow."}}]}))[1]):
            r_oa = oa._chat(msgs, tools=apple_tools)
        self.assertIn("Standup", r_oa["message"]["content"])
        self.assertEqual([t["function"]["name"] for t in seen_oa["body"]["tools"]], ["finder", "apple_calendar", "apple_shortcuts"])

        cl = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5", api_key="sk-ant")
        seen_cl = {}
        with patch.object(cl, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_cl.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"content": [{"type": "text", "text": "You have Standup tomorrow."}]}))[1]):
            r_cl = cl._chat(msgs, tools=apple_tools)
        self.assertIn("Standup", r_cl["message"]["content"])
        self.assertEqual([t["name"] for t in seen_cl["body"]["tools"]], ["finder", "apple_calendar", "apple_shortcuts"])
        self.assertEqual(seen_cl["body"]["messages"][-1]["content"][0]["type"], "tool_result")

    def test_open_app_with_files_manage_apps_and_window_layout(self):
        from agent.tools.mac_control import _compute_window_rect

        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")
        img = os.path.join(self.tmpdir, "photo.png")
        with open(img, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")

        # 1) open_app with path/paths resolves aliases & loose filenames
        seen_cmds = []

        def fake_open(cmd, **kw):
            seen_cmds.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("subprocess.run", side_effect=fake_open):
            r1 = self.a.execute_tool("open_app", {"name": "VSCode", "path": "."})
            r2 = self.a.execute_tool("open_app", {"name": "Photoshop", "paths": ["photo"]})
        self.assertTrue(r1["ok"])
        self.assertEqual(seen_cmds[0], ["open", "-a", "Visual Studio Code", self.a.root])
        self.assertTrue(r2["ok"])
        self.assertEqual(seen_cmds[1], ["open", "-a", "Adobe Photoshop 2025", os.path.realpath(img)])
        bad_open = self.a.execute_tool("open_app", {"name": "Safari\nEvil"})
        self.assertIn("invalid control characters", bad_open["error"])

        # 2) manage_apps: list, frontmost, activate, hide (blocks critical OS process)
        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "count": 2, "frontmost": "Safari", "apps": [{"name": "Safari", "frontmost": True, "hidden": False}]}, "")):
            ml = self.a.execute_tool("manage_apps", {"action": "list"})
        self.assertTrue(ml["ok"])
        self.assertEqual(ml["frontmost"], "Safari")

        blocked_hide = self.a.execute_tool("manage_apps", {"action": "hide", "name": "loginwindow"})
        self.assertIn("safety", blocked_hide["error"].lower())

        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "name": "Visual Studio Code"}, "")) as mock_ma:
            act = self.a.execute_tool("manage_apps", {"action": "activate", "name": "vscode"})
        self.assertTrue(act["ok"])
        self.assertEqual(mock_ma.call_args[0][2]["name"], "Visual Studio Code")

        # 3) Window geometry math on real visible screen frame (0, 33, 1470, 847)
        left = _compute_window_rect("左半屏", 0, 33, 1470, 847)
        self.assertEqual((left["x"], left["y"], left["width"], left["height"]), (0, 33, 735, 847))
        right = _compute_window_rect("right", 0, 33, 1470, 847)
        self.assertEqual((right["x"], right["y"], right["width"], right["height"]), (735, 33, 735, 847))
        full = _compute_window_rect("最大化", 0, 33, 1470, 847)
        self.assertEqual((full["x"], full["y"], full["width"], full["height"]), (0, 33, 1470, 847))
        center = _compute_window_rect("居中", 0, 33, 1470, 847)
        self.assertGreater(center["x"], 0)
        self.assertLess(center["width"], 1470)

        # 4) window_layout execution & Accessibility (-25211) error guidance
        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "app": "Safari", "layout": "left", "bounds": {"x": 0, "y": 33, "width": 735, "height": 847}}, "")) as mock_wl:
            wl = self.a.execute_tool("window_layout", {"app": "Safari", "layout": "左半屏"})
        self.assertTrue(wl["ok"])
        self.assertEqual(mock_wl.call_args[0][2]["fractions"], [0.0, 0.0, 0.5, 1.0])

        with patch.object(self.a, "_run_jxa", return_value=(None, "System Events 执行失败：osascript is not allowed assistive access. (-25211)")):
            self.a.active_lang = "zh"
            acc_zh = self.a.execute_tool("window_layout", {"layout": "right"})
            self.a.active_lang = "en"
            acc_en = self.a.execute_tool("window_layout", {"layout": "right"})
            self.a.active_lang = "ja"
            acc_ja = self.a.execute_tool("window_layout", {"layout": "right"})
        self.assertIn("辅助功能", acc_zh["error"])
        self.assertIn("Accessibility permission", acc_en["error"])
        self.assertIn("アクセシビリティ権限", acc_ja["error"])
        self.a.active_lang = "en"

    def test_mac_system_control_volume_dark_mode_notify_sleep_caffeinate(self):
        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")
        self.a.caffeinate_state_file = os.path.join(self.tmpdir, "caffeinate.json")

        # 1) Volume clamping & validation
        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "volume": 100, "muted": False}, "")) as mock_vol:
            v = self.a.execute_tool("mac_system_control", {"action": "set_volume", "volume": 150})
        self.assertTrue(v["ok"])
        self.assertEqual(mock_vol.call_args[0][2]["volume"], 100)
        self.assertIn("error", self.a.execute_tool("mac_system_control", {"action": "set_volume", "volume": "loud"}))

        # 2) Dark mode & system notification (JSON argv payload, zero injection)
        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "dark_mode": True, "theme": "dark"}, "")):
            dm = self.a.execute_tool("mac_system_control", {"action": "dark_mode", "mode": "深色"})
        self.assertTrue(dm["ok"])
        self.assertTrue(dm["dark_mode"])

        self.assertIn("error", self.a.execute_tool("mac_system_control", {"action": "notify", "title": "Hi"}))
        seen_notify_cmds = []

        def fake_notify(cmd, **kw):
            seen_notify_cmds.append(cmd)
            return MagicMock(returncode=0, stdout=json.dumps({"ok": True, "title": "Alert", "message": "Done"}), stderr="")

        with patch("subprocess.run", side_effect=fake_notify):
            nf = self.a.execute_tool("mac_system_control", {"action": "notify", "title": 'Alert "1"', "message": 'Body\ndo shell script "id"'})
        self.assertTrue(nf["ok"])
        self.assertNotIn("do shell script", seen_notify_cmds[0][4])

        # 3) Sleep MUST require _ask confirmation
        with patch.object(self.a, "_ask", return_value=False), \
             patch("subprocess.run") as mock_sub:
            sl_no = self.a.execute_tool("mac_system_control", {"action": "sleep"})
        self.assertTrue(sl_no.get("cancelled"))
        mock_sub.assert_not_called()

        with patch.object(self.a, "_ask", return_value=True), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")) as mock_sub:
            sl_ok = self.a.execute_tool("mac_system_control", {"action": "sleep"})
        self.assertTrue(sl_ok["ok"])
        self.assertEqual(mock_sub.call_args[0][0][-1], "sleepnow")

        # 4) Caffeinate lifecycle: cancel, confirm start, status, stop
        with patch.object(self.a, "_ask", return_value=False):
            caf_no = self.a.execute_tool("mac_system_control", {"action": "caffeinate", "minutes": 45})
        self.assertTrue(caf_no.get("cancelled"))

        fake_proc = MagicMock(pid=987654)
        with patch.object(self.a, "_ask", return_value=True), \
             patch("subprocess.Popen", return_value=fake_proc) as mock_popen:
            caf_ok = self.a.execute_tool("mac_system_control", {"action": "caffeinate", "minutes": 45})
        self.assertTrue(caf_ok["ok"])
        self.assertEqual(caf_ok["pid"], 987654)
        self.assertEqual(mock_popen.call_args[0][0][-3:], ["-di", "-t", "2700"])
        self.assertTrue(os.path.isfile(self.a.caffeinate_state_file))

        with patch("os.kill") as mock_kill, \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="caffeinate\n", stderr="")):
            st = self.a.execute_tool("mac_system_control", {"action": "caffeinate_status"})
            self.assertTrue(st["active"])
            self.assertEqual(st["pid"], 987654)
            stopped = self.a.execute_tool("mac_system_control", {"action": "caffeinate_stop"})
            self.assertTrue(stopped["stopped"])
            self.assertFalse(os.path.exists(self.a.caffeinate_state_file))
            self.assertGreaterEqual(mock_kill.call_count, 2)

    def test_system_status_parsers_and_tool(self):
        from agent.tools.mac_control import (
            _parse_cpu_usage,
            _parse_pmset_battery,
            _parse_vm_stat_memory,
            _parse_wifi_info,
        )

        # Battery: laptop discharging vs desktop AC-only
        b1 = _parse_pmset_battery(
            "Now drawing from 'Battery Power'\n"
            " -InternalBattery-0 (id=123)\t82%; discharging; 5:14 remaining present: true\n"
        )
        self.assertTrue(b1["present"])
        self.assertEqual(b1["percent"], 82)
        self.assertEqual(b1["state"], "discharging")
        self.assertEqual(b1["remaining"], "5h 14m remaining")

        b2 = _parse_pmset_battery("Now drawing from 'AC Power'\n")
        self.assertFalse(b2["present"])
        self.assertEqual(b2["power_source"], "AC Power")

        # Memory: Apple Silicon 16384-byte pages + compressor
        vm = (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages active: 262144.\n"
            "Pages wired down: 131072.\n"
            "Pages occupied by compressor: 131072.\n"
        )
        mem = _parse_vm_stat_memory(vm, 16 * (1024 ** 3))
        self.assertEqual(mem["page_size"], 16384)
        self.assertEqual(mem["total_gb"], 16.0)
        self.assertEqual(mem["used_gb"], 8.0)
        self.assertEqual(mem["available_gb"], 8.0)
        self.assertEqual(mem["used_percent"], 50.0)

        # CPU: top format + ps fallback
        c1 = _parse_cpu_usage(top_raw="CPU usage: 14.5% user, 5.5% sys, 80.0% idle", cores=10, load_avg=(1.2, 1.5, 1.4), brand="Apple M4")
        self.assertEqual(c1["used_percent"], 20.0)
        self.assertEqual(c1["brand"], "Apple M4")
        c2 = _parse_cpu_usage(ps_raw="%CPU\n100.0\n60.0\n", cores=8)
        self.assertEqual(c2["used_percent"], 20.0)

        # Wi-Fi: normal SSID + macOS Sequoia redacted fallback
        w1 = _parse_wifi_info(
            ports_raw="Hardware Port: Wi-Fi\nDevice: en0\n",
            airport_raw="Current Wi-Fi Network: Office5G\n",
            ip_raw="192.168.1.42\n",
            ifconfig_raw="\tstatus: active\n",
        )
        self.assertTrue(w1["connected"])
        self.assertEqual(w1["ssid"], "Office5G")
        self.assertEqual(w1["ip"], "192.168.1.42")

        w2 = _parse_wifi_info(
            ports_raw="",
            airport_raw="",
            ip_raw="",
            ifconfig_raw="\tinet 10.0.0.8 netmask 0xffffff00\n\tstatus: active\n",
        )
        self.assertTrue(w2["connected"])
        self.assertEqual(w2["ip"], "10.0.0.8")

        # Tool dispatch
        with patch.object(self.a, "_run_status_cmd", return_value="Now drawing from 'AC Power'\n -InternalBattery-0\t95%; charged; 0:00 remaining\n"):
            st = self.a.execute_tool("system_status", {"section": "battery"})
        self.assertTrue(st["ok"])
        self.assertEqual(st["battery"]["percent"], 95)
        self.assertIn("error", self.a.execute_tool("system_status", {"section": "gpu"}))

    def test_capture_screen_modes_ocr_chain_and_cleanup(self):
        self.a.audit_log = os.path.join(self.tmpdir, "audit.log")

        # 1) Fullscreen + save=True requires _ask confirmation (cancel -> cancelled & confirmed=False; allow -> saved & audited)
        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch.object(self.a, "_ask", return_value=False) as mock_ask_no, \
             patch("subprocess.run") as mock_sub_no:
            cancelled = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "screen.png"})
        self.assertTrue(cancelled.get("cancelled"))
        self.assertEqual(cancelled.get("capture_type"), "fullscreen")
        mock_ask_no.assert_called_once()
        mock_sub_no.assert_not_called()

        def fake_cap_ok(cmd, **kw):
            out_path = cmd[-1]
            with open(out_path, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nfakeimg")
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch.object(self.a, "_ask", return_value=True) as mock_ask_yes, \
             patch("subprocess.run", side_effect=fake_cap_ok) as mock_run:
            saved = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "screen.png"})
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["capture_type"], "fullscreen")
        self.assertIn("fullscreen screenshot", saved["action"].lower())
        mock_ask_yes.assert_called_once()
        self.assertTrue(os.path.isfile(os.path.join(self.tmpdir, "screen.png")))
        self.assertEqual(mock_run.call_args[0][0][:2], ["/usr/sbin/screencapture", "-x"])

        # 2) Interactive selection + direct Apple Vision OCR (exempt from _ask; transient temp PNG cleaned; ocr_text excluded from audit!)
        cap_paths = []

        def fake_cap_ocr(cmd, **kw):
            cap_paths.append(cmd[-1])
            with open(cmd[-1], "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nfakeocr")
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch.object(self.a, "_ask") as mock_ask_sel, \
             patch("subprocess.run", side_effect=fake_cap_ocr) as mock_run, \
             patch("agent.tools.mac_control.native_vision_ocr", return_value={"text": "エラー: 接続が拒否されました"}):
            ocr_cap = self.a.execute_tool("capture_screen", {"mode": "selection", "ocr": True})
        self.assertTrue(ocr_cap["ok"])
        self.assertFalse(ocr_cap["saved"])
        self.assertEqual(ocr_cap["engine"], "apple_vision")
        self.assertIn("接続が拒否されました", ocr_cap["ocr_text"])
        mock_ask_sel.assert_not_called()
        self.assertIn("-i", mock_run.call_args[0][0])
        self.assertFalse(os.path.exists(cap_paths[0]), "Transient OCR capture must be cleaned up")

        # Verify audit log: cancelled has confirmed=False, confirmed has capture_type='fullscreen', and OCR text is never logged
        with open(self.a.audit_log, "r", encoding="utf-8") as fh:
            cap_audits = [json.loads(ln) for ln in fh if ln.strip()]
        self.assertFalse(cap_audits[0]["confirmed"])
        self.assertEqual(cap_audits[0]["result"]["capture_type"], "fullscreen")
        self.assertTrue(cap_audits[1]["confirmed"])
        self.assertEqual(cap_audits[1]["result"]["capture_type"], "fullscreen")
        self.assertNotIn("ocr_text", cap_audits[2]["result"])
        self.assertNotIn("接続が拒否されました", json.dumps(cap_audits, ensure_ascii=False))

        # 3) Window mode with delay + Esc cancellation + permission error + sandbox rejection
        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")) as mock_esc:
            esc = self.a.execute_tool("capture_screen", {"mode": "window", "delay": 3, "ocr": True})
        self.assertTrue(esc.get("cancelled"))
        self.assertIn("-w", mock_esc.call_args[0][0])
        self.assertIn("-T", mock_esc.call_args[0][0])

        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="screencapture: could not create image from display")):
            self.a.active_lang = "zh"
            perm_zh = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
            self.a.active_lang = "en"
            perm_en = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
            self.a.active_lang = "ja"
            perm_ja = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
        self.assertIn("录屏权限", perm_zh["error"])
        self.assertIn("Screen Recording permission", perm_en["error"])
        self.assertIn("画面収録権限", perm_ja["error"])
        self.a.active_lang = "en"

        outside = self.a.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "/etc/evil.png"})
        self.assertIn("outside allowed write scope", outside["error"])

    def test_mac_control_trilingual_routing_fast_path_and_protocols(self):
        import io

        # 1) Trilingual routing for apps, windows, system control, status, and screenshot OCR
        samples = [
            ("list running apps", "app_control"),
            ("当前前台是哪个软件", "app_control"),
            ("起動中のアプリを見せて", "app_control"),
            ("tile Safari to left half of screen", "window_layout"),
            ("把 Safari 放到左半屏", "window_layout"),
            ("Safariのウィンドウを右半分にして", "window_layout"),
            ("set volume to 50 and toggle dark mode", "mac_system_control"),
            ("把音量调到40并切换深色模式", "mac_system_control"),
            ("音量を下げてダークモードにして", "mac_system_control"),
            ("check battery and disk space", "system_status"),
            ("查看电脑电量和磁盘剩余空间", "system_status"),
            ("バッテリーと空き容量を確認して", "system_status"),
            ("take a screenshot and extract the error text", "capture_screen"),
            ("截一下屏把里面的日文报错提取出来翻译", "capture_screen"),
            ("スクリーンショットを撮って文字を抽出して", "capture_screen"),
        ]
        for query, expected_tool in samples:
            self.assertFalse(self.a._is_chat_turn(query), f"Should route to tools: {query}")
            sel = self.a._select_tools(query)
            self.assertIsNotNone(sel)
            names = {t["function"]["name"] for t in sel}
            self.assertIn(expected_tool, names, f"{expected_tool} missing for: {query}")

        # 2) Pack aliases map cleanly to 'system'
        for alias in ("window", "volume", "battery", "screenshot", "sleep"):
            res = self.a._tool_load_tools({"pack": alias})
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack"], "system")
            self.assertIn("capture_screen", res["loaded_tools"])

        # 3) Fast-path for running apps & dark mode toggle across EN / ZH / JA
        with patch.object(self.a, "execute_tool", return_value={"ok": True, "count": 2, "frontmost": "Safari", "apps": [{"name": "Safari", "frontmost": True}, {"name": "Finder", "frontmost": False}]}):
            self.assertIn("Safari", self.a._try_fast_path("正在运行哪些软件"))
            self.assertIn("Safari", self.a._try_fast_path("list running apps"))
            self.assertIn("Safari", self.a._try_fast_path("起動中のアプリ"))

        with patch.object(self.a, "execute_tool", return_value={"ok": True, "dark_mode": True}):
            self.assertIn("深色模式", self.a._try_fast_path("切换深色模式"))
            self.assertIn("Dark Mode", self.a._try_fast_path("toggle dark mode"))
            self.assertIn("ダークモード", self.a._try_fast_path("ダークモード切替"))

        # 4) Protocol adapter round-trip check (OpenAI + Anthropic) with new system/window/capture schemas
        class FakeResp:
            def __init__(self, payload):
                self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))
            def read(self):
                return self._buf.read()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        sys_tools = self.a._merge_tool_names([], ["window_layout", "system_status", "capture_screen"])
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "capture screen and OCR"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c_cap", "function": {"name": "capture_screen", "arguments": {"mode": "selection", "ocr": True}}}]},
            {"role": "tool", "tool_call_id": "c_cap", "content": json.dumps({"ok": True, "mode": "selection", "engine": "apple_vision", "ocr_text": "TimeoutError: port 8080"})},
        ]

        oa = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="openai", base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-test")
        seen_oa = {}
        with patch.object(oa, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_oa.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"choices": [{"message": {"role": "assistant", "content": "Port 8080 timed out."}}]}))[1]):
            r_oa = oa._chat(msgs, tools=sys_tools)
        self.assertIn("8080", r_oa["message"]["content"])
        self.assertEqual([t["function"]["name"] for t in seen_oa["body"]["tools"]], ["window_layout", "system_status", "capture_screen"])

        cl = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5", api_key="sk-ant")
        seen_cl = {}
        with patch.object(cl, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_cl.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"content": [{"type": "text", "text": "Port 8080 timed out."}]}))[1]):
            r_cl = cl._chat(msgs, tools=sys_tools)
        self.assertIn("8080", r_cl["message"]["content"])
        self.assertEqual([t["name"] for t in seen_cl["body"]["tools"]], ["window_layout", "system_status", "capture_screen"])
        self.assertEqual(seen_cl["body"]["messages"][-1]["content"][0]["type"], "tool_result")

    def test_trilingual_completeness_en_zh_ja_across_all_new_features(self):
        import datetime as _dt
        import re as _re
        from agent.tools.apple_apps import _parse_datetime_spec
        from agent.tools.mac_control import _compute_window_rect

        # 1) EN / ZH / JA flexible datetime expressions (including am/pm and CJK 時/分)
        ref = _dt.datetime(2026, 12, 7, 20, 0)
        self.assertEqual(_parse_datetime_spec("tomorrow at 3pm", now=ref)["parts"], [2026, 12, 8, 15, 0])
        self.assertEqual(_parse_datetime_spec("today 9am", now=ref)["parts"], [2026, 12, 7, 9, 0])
        self.assertEqual(_parse_datetime_spec("tomorrow 3:30 pm", now=ref)["parts"], [2026, 12, 8, 15, 30])
        self.assertEqual(_parse_datetime_spec("3pm", now=ref)["parts"], [2026, 12, 7, 15, 0])
        self.assertEqual(_parse_datetime_spec("2026年12月8日 15時30分", now=ref)["parts"], [2026, 12, 8, 15, 30])
        self.assertEqual(_parse_datetime_spec("2026年12月8日 午後3時半", now=ref)["parts"], [2026, 12, 8, 15, 30])
        self.assertEqual(_parse_datetime_spec("明日の午後3時半", now=ref)["parts"], [2026, 12, 8, 15, 30])
        self.assertEqual(_parse_datetime_spec("明後日午前9時", now=ref)["parts"], [2026, 12, 9, 9, 0])
        self.assertEqual(_parse_datetime_spec("明天下午3点半", now=ref)["parts"], [2026, 12, 8, 15, 30])

        # 2) Previously tricky natural EN / ZH / JA routing phrasings
        tricky = [
            ("put Safari on the left", "window_layout"),
            ("keep my Mac awake for 1 hour", "mac_system_control"),
            ("capture this area and OCR it", "capture_screen"),
            ("スクショ撮ってエラーを翻訳して", "capture_screen"),
            ("Safariを全画面にして", "window_layout"),
            ("Macをスリープしないようにして", "mac_system_control"),
            ("フォトショップでデスクトップの画像を開いて", "app_control"),
            ("把 Safari 全屏最大化", "window_layout"),
            ("让电脑保持不休眠两小时", "mac_system_control"),
        ]
        for q, exp in tricky:
            sel = self.a._select_tools(q) or []
            names = {t["function"]["name"] for t in sel}
            self.assertIn(exp, names, f"{exp} missing for: {q}")

        # 3) Japanese aliases for window layout, dark mode, capture mode, and apps
        self.assertEqual(_compute_window_rect("全画面", 0, 33, 1470, 847)["width"], 1470)
        self.assertEqual(_compute_window_rect("左3分の1", 0, 33, 1470, 847)["width"], 490)
        self.assertEqual(self.a._resolve_app_alias("フォトショップ"), "Adobe Photoshop 2025")
        self.assertEqual(self.a._resolve_app_alias("VSコード"), "Visual Studio Code")
        with patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "dark_mode": True, "theme": "dark"}, "")) as mock_dm:
            self.a.execute_tool("mac_system_control", {"action": "dark_mode", "mode": "ダーク"})
        self.assertEqual(mock_dm.call_args[0][2]["mode"], "dark")

        # 4) Interactive _ask confirmation plans follow active_lang cleanly (no Chinese leakage in EN/JA!)
        for lang, must_contain, forbid_zh in (
            ("en", "Create Apple Reminder", True),
            ("zh", "新建提醒事项", False),
            ("ja", "リマインダーを新規作成", False),
        ):
            self.a.active_lang = lang
            seen_steps = []
            with patch.object(self.a, "_ask", side_effect=lambda steps: (seen_steps.extend(steps), False)[1]):
                self.a.execute_tool("apple_reminders", {"action": "create", "title": "Buy milk", "due": "tomorrow at 9am"})
            joined = " ".join(seen_steps)
            self.assertIn(must_contain, joined)
            if forbid_zh:
                self.assertIsNone(_re.search(r"[\u4e00-\u9fff]", joined), f"Chinese leaked in EN plan: {joined}")
        self.a.active_lang = "en"

        # 5) Fast-path explicit light mode vs toggle
        with patch.object(self.a, "execute_tool", return_value={"ok": True, "dark_mode": False}) as mock_ex:
            self.a._try_fast_path("切换浅色模式")
        self.assertEqual(mock_ex.call_args[0][1]["mode"], "light")

    def test_v110_architecture_consolidation_and_legacy_aliases(self):
        from agent.config import TOOL_GROUPS, TOOL_PACKS
        from agent.tools import _LEGACY_TOOL_ALIASES

        # 1) Exactly 39 canonical, non-duplicated tools; every pack & group references only valid canonical tools
        tool_names = [t["function"]["name"] for t in ag.TOOLS]
        self.assertEqual(len(tool_names), 39)
        self.assertEqual(len(tool_names), len(set(tool_names)))
        valid_set = set(tool_names)
        for pack, members in TOOL_PACKS.items():
            for m in members:
                self.assertIn(m, valid_set, f"Invalid tool {m} in pack {pack}")
        for grp, members in TOOL_GROUPS.items():
            for m in members:
                self.assertIn(m, valid_set, f"Invalid tool {m} in group {grp}")

        # 2) Every legacy alias resolves to a real canonical tool
        for old_name, (canon, _preset) in _LEGACY_TOOL_ALIASES.items():
            self.assertNotIn(old_name, valid_set, f"Retired tool {old_name} should not remain in TOOLS")
            self.assertIn(canon, valid_set, f"Alias {old_name} targets unknown tool {canon}")

        # 3) Declarative parallel safety separates read-only actions from mutating/UI actions
        self.assertTrue(self.a._is_parallel_safe("clipboard", {"action": "read"}))
        self.assertFalse(self.a._is_parallel_safe("clipboard", {"action": "write", "text": "x"}))
        self.assertTrue(self.a._is_parallel_safe("bookmarks", {"action": "list"}))
        self.assertFalse(self.a._is_parallel_safe("bookmarks", {"action": "delete", "name": "x"}))
        self.assertTrue(self.a._is_parallel_safe("finder", {"action": "selection"}))
        self.assertFalse(self.a._is_parallel_safe("finder", {"action": "reveal", "path": "a.txt"}))
        self.assertTrue(self.a._is_parallel_safe("app_control", {"action": "list"}))
        self.assertFalse(self.a._is_parallel_safe("app_control", {"action": "open", "name": "Safari"}))
        self.assertTrue(self.a._is_parallel_safe("read_document", {"path": "a.pdf"}))
        self.assertTrue(self.a._is_parallel_safe("system_status", {}))
        # Legacy aliases also respect parallel safety accurately
        self.assertTrue(self.a._is_parallel_safe("read_clipboard", {}))
        self.assertFalse(self.a._is_parallel_safe("write_clipboard", {"text": "hi"}))

        # 4) Unified read_document dispatches .docx / .xlsx / .pdf / .rtf cleanly by extension
        docx_path = os.path.join(self.tmpdir, "memo.docx")
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Hello Unified Doc Reader</w:t></w:r></w:p></w:body></w:document>',
            )
        doc_res = self.a.execute_tool("read_document", {"path": "memo.docx"})
        self.assertIn("Hello Unified Doc Reader", doc_res["content"])
        # Legacy read_word alias returns identical content
        leg_res = self.a.execute_tool("read_word", {"path": "memo.docx"})
        self.assertIn("Hello Unified Doc Reader", leg_res["content"])

        # 5) Unified lookup_creator supports open_search_page=True and legacy search_creator alias
        with patch.object(self.a, "_open_and_audit", return_value={"ok": True, "action": "opened"}) as mock_open:
            r_new = self.a.execute_tool("lookup_creator", {"site": "youtube", "name": "Linus", "open_search_page": True})
            r_old = self.a.execute_tool("search_creator", {"site": "youtube", "name": "Linus"})
        self.assertTrue(r_new["ok"])
        self.assertTrue(r_old["ok"])
        self.assertEqual(mock_open.call_count, 2)

    def test_r3_pure_python_parsers_geometry_priority_and_state_edge_cases(self):
        import datetime as _dt
        from agent.tools.apple_apps import AppleProductivityMixin
        from agent.tools.apple_parsing import (
            _add_months,
            _expand_rrule_occurrences,
            _parse_datetime_spec,
            _parse_time_fragment,
        )
        from agent.tools.mac_control import (
            _parse_cpu_usage,
            _parse_pmset_battery,
            _parse_vm_stat_memory,
            _parse_wifi_info,
        )
        from agent.tools.system import _LAYOUT_FRACTIONS, _compute_window_rect, _normalize_layout

        # 1) _add_months: month-end clamping, leap year, and year rollover
        self.assertEqual(_add_months(_dt.datetime(2026, 1, 31, 9, 0), 1), _dt.datetime(2026, 2, 28, 9, 0))
        self.assertEqual(_add_months(_dt.datetime(2024, 1, 31, 9, 0), 1), _dt.datetime(2024, 2, 29, 9, 0))
        self.assertEqual(_add_months(_dt.datetime(2026, 3, 31, 9, 0), 1), _dt.datetime(2026, 4, 30, 9, 0))
        self.assertEqual(_add_months(_dt.datetime(2026, 11, 30, 9, 0), 2), _dt.datetime(2027, 1, 30, 9, 0))

        # 2) _parse_time_fragment & _parse_datetime_spec edge/negative cases
        ref = _dt.datetime(2026, 12, 7, 12, 0)
        self.assertEqual(_parse_time_fragment("12am"), (0, 0))
        self.assertEqual(_parse_time_fragment("12pm"), (12, 0))
        self.assertEqual(_parse_time_fragment("12:30 am"), (0, 30))
        self.assertIsNone(_parse_time_fragment(""))
        self.assertIsNone(_parse_time_fragment("no time here"))
        self.assertEqual(_parse_datetime_spec("yesterday", now=ref)["parts"][:3], [2026, 12, 6])
        self.assertEqual(_parse_datetime_spec("昨日 08:15", now=ref)["parts"], [2026, 12, 6, 8, 15])
        for bad in ("", "2026-02-30", "2026-12-08 25:99", "tomorrow banana"):
            with self.assertRaises(ValueError):
                _parse_datetime_spec(bad, now=ref)

        # 3) _expand_rrule_occurrences: MONTHLY clamping, YEARLY, UNTIL cutoff, unsupported FREQ, bad input
        ev_monthly = {
            "uid": "m1", "title": "Month End", "calendar": "Work",
            "start": "2026-01-31 10:00", "end": "2026-01-31 11:00",
            "recurrence": "FREQ=MONTHLY;UNTIL=20260405",
        }
        m_occs = _expand_rrule_occurrences(ev_monthly, _dt.datetime(2026, 1, 1), _dt.datetime(2026, 6, 1))
        self.assertEqual([o["start"] for o in m_occs], ["2026-01-31 10:00", "2026-02-28 10:00", "2026-03-28 10:00"])

        ev_yearly = {
            "uid": "y1", "title": "Anniversary", "calendar": "Personal",
            "start": "2024-02-29 09:00", "end": "2024-02-29 10:00",
            "recurrence": "FREQ=YEARLY;COUNT=3",
        }
        y_occs = _expand_rrule_occurrences(ev_yearly, _dt.datetime(2024, 1, 1), _dt.datetime(2028, 1, 1))
        self.assertEqual([o["start"] for o in y_occs], ["2024-02-29 09:00", "2025-02-28 09:00", "2026-02-28 09:00"])

        ev_biweekly = {
            "uid": "bw1", "title": "Biweekly", "calendar": "Work",
            "start": "2026-12-07 14:00", "end": "2026-12-07 15:00",
            "recurrence": "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR;UNTIL=20261225T235959Z",
            "excluded_dates": ["2026-12-11 14:00"],
        }
        bw_occs = _expand_rrule_occurrences(ev_biweekly, _dt.datetime(2026, 12, 1), _dt.datetime(2027, 1, 1))
        self.assertEqual([o["start"] for o in bw_occs], ["2026-12-07 14:00", "2026-12-21 14:00", "2026-12-25 14:00"])

        self.assertEqual(_expand_rrule_occurrences({"start": "bad"}, _dt.datetime(2026, 1, 1), _dt.datetime(2026, 2, 1)), [])
        self.assertEqual(
            _expand_rrule_occurrences({"start": "2026-12-01 10:00", "end": "2026-12-01 11:00", "recurrence": "FREQ=HOURLY"}, _dt.datetime(2026, 12, 1), _dt.datetime(2026, 12, 2)),
            [],
        )

        # 4) Window layout normalization & boundary math across all 14 layouts on secondary monitor offset
        self.assertEqual(_normalize_layout("  Left-Half "), "left")
        self.assertEqual(_normalize_layout("右3分の2"), "right_two_thirds")
        self.assertEqual(_normalize_layout("unknown_layout"), "")
        vis_x, vis_y, vis_w, vis_h = 1470, 25, 1920, 1055
        for lay in _LAYOUT_FRACTIONS:
            rect = _compute_window_rect(lay, vis_x, vis_y, vis_w, vis_h)
            self.assertGreaterEqual(rect["x"], vis_x)
            self.assertGreaterEqual(rect["y"], vis_y)
            self.assertLessEqual(rect["x"] + rect["width"], vis_x + vis_w + 1)
            self.assertLessEqual(rect["y"] + rect["height"], vis_y + vis_h + 1)
            self.assertGreater(rect["width"], 0)
            self.assertGreater(rect["height"], 0)
        with self.assertRaises(ValueError):
            _compute_window_rect("diagonal_split", 0, 0, 1440, 900)

        # 5) Reminder priority mapping (ints, numeric strings, EN/ZH/JA labels, invalid)
        p = AppleProductivityMixin._parse_priority
        self.assertEqual(p(0), 0)
        self.assertEqual(p(1), 1)
        self.assertEqual(p(2), 1)
        self.assertEqual(p(6), 5)
        self.assertEqual(p(8), 9)
        self.assertEqual(p("5"), 5)
        self.assertEqual(p("urgent"), 1)
        self.assertEqual(p("紧急"), 1)
        self.assertEqual(p("中"), 5)
        self.assertEqual(p("低"), 9)
        self.assertEqual(p("なし"), 0)
        self.assertEqual(p("nonsense"), 0)
        self.assertEqual(p(None), 0)

        # 6) Hardware status parser negative / empty edge cases
        self.assertEqual(_parse_pmset_battery(""), {"present": False, "power_source": "unknown"})
        mem_zero = _parse_vm_stat_memory("", 0)
        self.assertEqual(mem_zero["total_gb"], 0.0)
        self.assertEqual(mem_zero["used_percent"], 0.0)
        cpu_empty = _parse_cpu_usage(top_raw="", ps_raw="bad\nnotnum\n", cores=4, brand="Apple M4")
        self.assertEqual(cpu_empty["cores"], 4)
        self.assertEqual(cpu_empty["used_percent"], 0.0)
        wifi_off = _parse_wifi_info(airport_raw="You are not associated with an AirPort network.", ifconfig_raw="\tstatus: inactive\n")
        self.assertFalse(wifi_off["connected"])
        self.assertEqual(wifi_off["ssid"], "")

        # 7) Caffeinate state edge cases: corrupt file, dead PID, and reused non-caffeinate PID protection
        st_file = os.path.join(self.tmpdir, "caf_edge.json")
        self.a.caffeinate_state_file = st_file
        self.assertIsNone(self.a._read_caffeinate_state())
        with open(st_file, "w", encoding="utf-8") as fh:
            fh.write("{corrupt json")
        self.assertIsNone(self.a._read_caffeinate_state())
        with open(st_file, "w", encoding="utf-8") as fh:
            json.dump({"pid": 999991, "minutes": 10}, fh)
        with patch("os.kill", side_effect=ProcessLookupError):
            self.assertIsNone(self.a._read_caffeinate_state())
        # Reused PID belonging to python3 must NOT receive SIGTERM!
        with patch("os.kill") as mock_kill, \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="python3\n", stderr="")):
            stopped, _prev = self.a._stop_managed_caffeinate()
        self.assertFalse(stopped)
        self.assertEqual(mock_kill.call_count, 1)  # only the liveness probe os.kill(pid, 0), never SIGTERM
        self.assertFalse(os.path.exists(st_file))

    def test_r4_legacy_tool_aliases_exhaustive_equivalence_and_precedence(self):
        from agent.tools import _LEGACY_TOOL_ALIASES

        # Every single alias in _LEGACY_TOOL_ALIASES must have an explicit 1:1 equivalence case here
        alias_cases = {
            "read_pdf": ("_tool_read_document", {"path": "a.pdf"}, "read_document", {"path": "a.pdf"}),
            "read_word": ("_tool_read_document", {"path": "a.docx"}, "read_document", {"path": "a.docx"}),
            "read_rtf": ("_tool_read_document", {"path": "a.rtf"}, "read_document", {"path": "a.rtf"}),
            "read_slides": ("_tool_read_document", {"path": "a.pptx", "slides": "1-2"}, "read_document", {"path": "a.pptx", "slides": "1-2"}),
            "read_excel": ("_tool_read_document", {"path": "a.xlsx", "sheet": "S1"}, "read_document", {"path": "a.xlsx", "sheet": "S1"}),
            "read_clipboard": ("_tool_clipboard", {}, "clipboard", {"action": "read"}),
            "write_clipboard": ("_tool_clipboard", {"text": "abc"}, "clipboard", {"action": "write", "text": "abc"}),
            "open_app": ("_tool_app_control", {"name": "Safari"}, "app_control", {"action": "open", "name": "Safari"}),
            "close_app": ("_tool_app_control", {"name": "Safari"}, "app_control", {"action": "close", "name": "Safari"}),
            "manage_apps": ("_tool_app_control", {"action": "frontmost"}, "app_control", {"action": "frontmost"}),
            "open_tab": ("_tool_open_url", {"url": "https://example.com"}, "open_url", {"url": "https://example.com"}),
            "add_bookmark": ("_tool_bookmarks", {"name": "GH", "url": "https://github.com"}, "bookmarks", {"action": "add", "name": "GH", "url": "https://github.com"}),
            "list_bookmarks": ("_tool_bookmarks", {"query": "gh"}, "bookmarks", {"action": "list", "query": "gh"}),
            "open_bookmark": ("_tool_bookmarks", {"name": "GH"}, "bookmarks", {"action": "open", "name": "GH"}),
            "delete_bookmark": ("_tool_bookmarks", {"name": "GH"}, "bookmarks", {"action": "delete", "name": "GH"}),
            "finder_selection": ("_tool_finder", {}, "finder", {"action": "selection"}),
            "reveal_in_finder": ("_tool_finder", {"path": "a.txt"}, "finder", {"action": "reveal", "path": "a.txt"}),
            "search_creator": ("_tool_lookup_creator", {"site": "youtube", "name": "Linus"}, "lookup_creator", {"site": "youtube", "name": "Linus", "open_search_page": True}),
        }

        # Guard: fails immediately if _LEGACY_TOOL_ALIASES gains/loses an entry without updating tests
        self.assertEqual(set(alias_cases), set(_LEGACY_TOOL_ALIASES))

        for legacy_name, (handler_attr, legacy_args, canon_name, canon_args) in alias_cases.items():
            seen = []

            def fake_handler(received, _seen=seen):
                _seen.append(dict(received))
                return {"ok": True, "echo": received}

            with patch.object(self.a, handler_attr, side_effect=fake_handler):
                res_legacy = self.a.execute_tool(legacy_name, dict(legacy_args))
                res_canon = self.a.execute_tool(canon_name, dict(canon_args))
            self.assertEqual(res_legacy, res_canon, f"Alias mismatch: {legacy_name} vs {canon_name}")
            self.assertEqual(seen[0], seen[1], f"Merged args mismatch for {legacy_name}")

        # Preset merge precedence: explicit caller args override preset without mutating caller dict
        caller = {"action": "activate", "name": "Safari"}
        canon, merged = self.a._resolve_tool_call("open_app", caller)
        self.assertEqual(canon, "app_control")
        self.assertEqual(merged, {"action": "activate", "name": "Safari"})
        self.assertEqual(caller, {"action": "activate", "name": "Safari"})

        canon2, merged2 = self.a._resolve_tool_call("search_creator", {"site": "youtube", "name": "x", "open_search_page": False})
        self.assertEqual(canon2, "lookup_creator")
        self.assertFalse(merged2["open_search_page"])

        canon3, merged3 = self.a._resolve_tool_call("read_clipboard", None)
        self.assertEqual((canon3, merged3), ("clipboard", {"action": "read"}))

    def test_s2_jxa_registry_and_syntax_sanity_check(self):
        from agent.tools.osascript_util import (
            JXA_SCRIPTS,
            check_jxa_syntax,
            run_jxa,
            verify_jxa_syntax_jsc,
        )

        expected_keys = {
            "finder_selection", "apple_notes", "apple_reminders", "apple_calendar",
            "manage_apps", "window_layout", "system_control",
        }
        self.assertTrue(expected_keys.issubset(set(JXA_SCRIPTS)))
        for name, src in JXA_SCRIPTS.items():
            ok, err = check_jxa_syntax(src)
            self.assertTrue(ok, f"Structural sanity check failed for {name}: {err}")
            if sys.platform == "darwin":
                ok_jsc, err_jsc = verify_jxa_syntax_jsc(src)
                self.assertTrue(ok_jsc, f"JavaScriptCore compile failed for {name}: {err_jsc}")

        # Broken scripts must fail run_jxa BEFORE invoking subprocess.run
        with patch("subprocess.run") as mock_sub:
            data1, err1 = run_jxa("const x = 1;", app_name="Test")
            data2, err2 = run_jxa("function run(a) { if (true) { return 1; }", app_name="Test")
        self.assertIsNone(data1)
        self.assertIn("entry point", err1)
        self.assertIsNone(data2)
        self.assertIn("unclosed", err2.lower())
        mock_sub.assert_not_called()

    def test_v111_real_world_ux_bugfixes(self):
        from agent.tools.instant_data import _extract_weather_city, fetch_instant_answer
        from agent.tools.mac_control import _parse_pmset_battery

        # 1) spotlight_search accepts both schema names (scope/ext/days/limit) & legacy names
        sample_py = os.path.join(self.tmpdir, "sample_demo.py")
        with open(sample_py, "w", encoding="utf-8") as fh:
            fh.write("# header\ndef alpha():\n    return 1\n\ndef beta(x):\n    return x\n")

        seen_mdfind_cmds = []

        def fake_mdfind(cmd, **kw):
            seen_mdfind_cmds.append(cmd)
            return MagicMock(returncode=0, stdout=sample_py + "\n", stderr="")

        with patch("subprocess.run", side_effect=fake_mdfind):
            sp_schema = self.a.execute_tool("spotlight_search", {"scope": self.tmpdir, "ext": "py", "days": 7, "limit": 5})
            sp_legacy = self.a.execute_tool("spotlight_search", {"path": self.tmpdir, "file_type": "py", "modified_days": 7, "max_results": 5})
        self.assertTrue(sp_schema["ok"])
        self.assertTrue(sp_legacy["ok"])
        self.assertEqual(sp_schema["total"], 1)
        self.assertEqual(seen_mdfind_cmds[0], seen_mdfind_cmds[1])
        self.assertIn("-onlyin", seen_mdfind_cmds[0])
        self.assertIn("*.py", seen_mdfind_cmds[0][-1])
        self.assertIn("$time.today(-7)", seen_mdfind_cmds[0][-1])

        # 2) search_text supports single-file path with regex & line numbers
        st_hit = self.a.execute_tool("search_text", {"path": sample_py, "query": r"def\s+\w+", "regex": True, "show_lines": True})
        self.assertNotIn("error", st_hit)
        self.assertTrue(st_hit["local_found"])
        self.assertEqual(st_hit["total"], 2)
        self.assertEqual(len(st_hit["lines"]), 2)
        self.assertIn(":2: def alpha():", st_hit["lines"][0])
        self.assertIn(":5: def beta(x):", st_hit["lines"][1])
        st_miss = self.a.execute_tool("search_text", {"path": sample_py, "query": "nonexistent_symbol"})
        self.assertNotIn("error", st_miss)
        self.assertFalse(st_miss["local_found"])
        self.assertEqual(st_miss["matches"], [])

        # 3) Duplicate failed-tool circuit breaker stops infinite identical retry loops
        bad_turn = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "spotlight_search", "arguments": {}}}],
            }
        }
        with patch.object(self.a, "_chat", return_value=bad_turn) as mock_chat:
            reply = self.a.run_turn("spotlight search recently modified files")
        self.assertEqual(mock_chat.call_count, 3)
        self.assertIn("Stopped retrying", reply)
        self.assertTrue(
            any("Do NOT retry with identical arguments" in str(m.get("content", "")) for m in self.a.messages if m.get("role") == "system")
        )

        # 4) system_status multi-section comma/Chinese list + battery HHh MMm format
        b_rem = _parse_pmset_battery("Now drawing from 'Battery Power'\n -InternalBattery-0\t91%; discharging; 8:11 remaining present: true\n")
        self.assertEqual(b_rem["remaining"], "8h 11m remaining")
        def fake_status_cmd(cmd, timeout=5):
            if cmd[0] == "pmset":
                return "Now drawing from 'AC Power'\n -InternalBattery-0\t95%; charged; 0:00 remaining\n"
            if cmd[0] == "sysctl":
                return str(16 * (1024 ** 3))
            if cmd[0] == "vm_stat":
                return "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages active: 262144.\n"
            return ""

        with patch.object(self.a, "_run_status_cmd", side_effect=fake_status_cmd):
            ms = self.a.execute_tool("system_status", {"section": "battery,disk,memory"})
            ms_zh = self.a.execute_tool("system_status", {"section": "电量、内存"})
        self.assertTrue(ms["ok"])
        self.assertEqual(set(ms.keys()), {"ok", "battery", "disk", "memory"})
        self.assertEqual(set(ms_zh.keys()), {"ok", "battery", "memory"})
        self.assertIn("error", self.a.execute_tool("system_status", {"section": "battery,gpu"}))

        # 5) Multi-intent instant_data: world time + live weather in one query
        self.assertEqual(_extract_weather_city("东京现在几点？天气怎么样？"), "东京")
        self.assertEqual(_extract_weather_city("今天天气怎么样？"), "")
        fake_wttr = json.dumps({
            "current_condition": [{
                "temp_C": "18", "FeelsLikeC": "17", "humidity": "55",
                "windspeedKmph": "12", "lang_zh": [{"value": "晴"}],
            }],
            "weather": [{"mintempC": "12", "maxtempC": "20", "hourly": [{"chanceofrain": "10"}]}],
        })
        combo = fetch_instant_answer("东京现在几点？天气怎么样？", lambda url, timeout=4: fake_wttr if "wttr.in" in url else None)
        self.assertIsNotNone(combo)
        self.assertIn("实时世界时间（东京", combo)
        self.assertIn("实时天气", combo)
        self.assertIn("18°C", combo)

        # 6) Cityless weather suppresses 7-link weather homepage dump in search_web
        fake_portals = [{"title": f"Weather Portal {i}", "url": f"https://weather{i}.example.com", "snippet": "..."} for i in range(7)]
        with patch.object(self.a, "_run_search_engines", return_value=("bing", fake_portals)):
            w_res = self.a.execute_tool("search_web", {"query": "今天天气怎么样？"})
        self.assertTrue(w_res["ok"])
        self.assertTrue(w_res.get("instant_answer", "").startswith("实时天气提示："))
        self.assertEqual(w_res["results"], [])
        self.assertEqual(w_res["count"], 0)
        self.assertEqual(w_res["engine"], "instant_data")
        self.assertFalse(w_res.get("degraded", False))

    def test_v111_round2_ux_hardening(self):
        from agent.tools.instant_data import fetch_instant_answer
        from agent.tools.macos_native import markdown_to_html

        # 1) Recover malformed Ollama/Qwen `ronics\n{...}\n</tool_call>` into real tool calls
        demo_txt = os.path.join(self.tmpdir, "demo.txt")
        with open(demo_txt, "w", encoding="utf-8") as fh:
            fh.write("secret-42\n")
        malformed_reply = {
            "message": {
                "role": "assistant",
                "content": 'ronics\n{"name": "read_file", "arguments": {"path": "demo.txt"}}\n</tool_call>',
                "tool_calls": [],
            }
        }
        final_reply = {"message": {"role": "assistant", "content": "The file says secret-42.", "tool_calls": []}}
        with patch.object(self.a, "_chat", side_effect=[malformed_reply, final_reply]) as mock_chat:
            ans = self.a.run_turn("read demo.txt")
        self.assertEqual(mock_chat.call_count, 2)
        self.assertIn("secret-42", ans)
        # Normal prose containing JSON example must NOT be hijacked as a tool call
        prose_example = 'Here is an example schema: {"name": "read_file", "arguments": {"path": "x"}} explained in detail for users.'
        self.assertEqual(self.a._extract_raw_tool_calls(prose_example, {"read_file"}), [])
        # Unparseable </tool_call> leak is caught by _looks_fabricated
        self.assertTrue(self.a._looks_fabricated('broken {"name": "read_file" </tool_call>'))
        # _looks_incomplete catches promised tool calls, but allows honest refusals
        self.assertTrue(self.a._looks_incomplete("接下来，我会调用 convert_file 工具完成转换。"))
        self.assertFalse(self.a._looks_incomplete("本助手不支持执行终端命令，无法执行 rm 命令。"))

        # 2) pdf_tools(action='merge') auto-routes image inputs to images_to_pdf + native md->html/pdf
        img1 = os.path.join(self.tmpdir, "p1.png")
        img2 = os.path.join(self.tmpdir, "p2.png")
        with open(img1, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        with open(img2, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        with patch.object(self.a, "_ask", return_value=True), \
             patch("agent.tools.documents.native_images_to_pdf", return_value={"ok": True, "pages": 2}) as mock_i2p:
            m_res = self.a.execute_tool("pdf_tools", {"action": "merge", "files": ["p1.png", "p2.png"], "dst": "album.pdf"})
        self.assertTrue(m_res["ok"])
        self.assertEqual(m_res["pages"], 2)
        mock_i2p.assert_called_once()
        # Mixed PDF + image returns helpful error pointing to images_to_pdf
        fake_pdf = os.path.join(self.tmpdir, "a.pdf")
        with open(fake_pdf, "wb") as fh:
            fh.write(b"%PDF-1.4\n")
        mix_res = self.a.execute_tool("pdf_tools", {"action": "merge", "files": ["a.pdf", "p1.png"], "dst": "mix.pdf"})
        self.assertIn("images_to_pdf", mix_res["error"])

        md_html = markdown_to_html("# Title\n\n- **Bold** `code`\n- <script>x</script>\n", title="Notes")
        self.assertIn("<h1>Title</h1>", md_html)
        self.assertIn("<strong>Bold</strong>", md_html)
        self.assertIn("<code>code</code>", md_html)
        self.assertNotIn("<script>", md_html)

        md_src = os.path.join(self.tmpdir, "notes.md")
        with open(md_src, "w", encoding="utf-8") as fh:
            fh.write("# Hello\n\n- One\n")
        with patch.object(self.a, "_ask", return_value=True):
            c_html = self.a.execute_tool("convert_file", {"src": "notes.md", "dst": "notes.html"})
        self.assertTrue(c_html["ok"])
        self.assertEqual(c_html["engine"], "native_markdown")
        self.assertTrue(os.path.isfile(os.path.join(self.tmpdir, "notes.html")))
        with patch.object(self.a, "_ask", return_value=True), \
             patch("agent.tools.documents.native_convert_to_pdf", return_value={"ok": True, "engine": "macos_native", "pages": 1}) as mock_mdpdf:
            c_pdf = self.a.execute_tool("convert_file", {"src": "notes.md", "dst": "notes.pdf"})
        self.assertTrue(c_pdf["ok"])
        mock_mdpdf.assert_called_once()

        # 3) Pure time-word query ignored in apple_reminders & apple_calendar (real keywords kept)
        with patch.object(self.a, "_run_jxa", return_value=({"ok": True, "count": 1, "reminders": [{"title": "Buy milk"}]}, "")) as mock_rem:
            self.a.execute_tool("apple_reminders", {"action": "list", "query": "今天"})
            self.assertEqual(mock_rem.call_args.kwargs["payload"]["query"], "")
            self.a.execute_tool("apple_reminders", {"action": "list", "query": "护照"})
            self.assertEqual(mock_rem.call_args.kwargs["payload"]["query"], "护照")

        sample_ev = {"uid": "e1", "title": "Standup", "calendar": "Work", "start": "2026-12-07 10:00", "end": "2026-12-07 10:30"}
        with patch.object(self.a, "_run_jxa", return_value=({"ok": True, "events": [sample_ev]}, "")):
            cal_today = self.a.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-07", "days": 1, "query": "today"})
            cal_miss = self.a.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-07", "days": 1, "query": "Dentist"})
        self.assertEqual(cal_today["count"], 1)
        self.assertEqual(cal_miss["count"], 0)

        # 4) Honest security refusal on system path write does not trigger read-refusal retry loop
        w_sys = self.a.execute_tool("write_file", {"path": "/etc/hosts", "content": ""})
        self.assertIn("outside allowed write scope", w_sys["error"])
        self.assertIn("sudo", w_sys["error"])
        honest_refusal = {"message": {"role": "assistant", "content": "权限不足，禁止修改系统目录 /etc/hosts。", "tool_calls": []}}
        with patch.object(self.a, "_chat", return_value=honest_refusal) as mock_chat:
            r_ref = self.a.run_turn("把 /etc/hosts 清空")
        self.assertEqual(mock_chat.call_count, 1)
        self.assertIn("/etc/hosts", r_ref)

        # 5) Japanese instant_data emits pure Japanese without Chinese phrasing + cityless JA weather
        def fake_ja_fetch(url, **kw):
            if "gold-api.com/price/XAU" in url:
                return json.dumps({"price": 3110.34768})
            if "open.er-api.com/v6/latest/USD" in url:
                return json.dumps({"rates": {"JPY": 152.5, "CNY": 7.25}})
            if "wttr.in/" in url:
                return json.dumps({
                    "current_condition": [{"temp_C": "18", "FeelsLikeC": "17", "humidity": "70", "windspeedKmph": "12", "lang_ja": [{"value": "曇り"}]}],
                    "weather": [{"mintempC": "12", "maxtempC": "20"}],
                })
            return None

        ja_combo = fetch_instant_answer("今のニューヨークの時刻と天気、あと金価格は？", fake_ja_fetch)
        self.assertIn("現在時刻（ニューヨーク", ja_combo)
        self.assertIn("リアルタイム天気", ja_combo)
        self.assertIn("リアルタイム貴金属価格", ja_combo)
        self.assertIn("円/g", ja_combo)
        for zh_leak in ("实时", "约合", "元/克", "来源"):
            self.assertNotIn(zh_leak, ja_combo)

        with patch.object(self.a, "_run_search_engines", return_value=("bing", [{"title": "W", "url": "https://w.example", "snippet": "..."}])):
            ja_cityless = self.a.execute_tool("search_web", {"query": "今日の天気は？"})
        self.assertTrue(ja_cityless.get("instant_answer", "").startswith("天気確認："))
        self.assertEqual(ja_cityless["results"], [])

        # 6) Trilingual zero-LLM volume fast-path (read-only only; set-volume must not hijack)
        with patch.object(self.a, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a, "_run_mac_jxa", return_value=({"ok": True, "volume": 56, "muted": True}, "")):
            self.assertEqual(self.a.run_turn("当前音量是多少"), "当前音量：56%（已静音）。")
            self.assertEqual(self.a.run_turn("what's my current volume"), "Current volume: 56% (muted).")
            self.assertEqual(self.a.run_turn("今の音量は？"), "現在の音量: 56%（ミュート中）。")
        self.assertIsNone(self.a._try_fast_path("把音量调到 50"))


if __name__ == "__main__":
    unittest.main()
