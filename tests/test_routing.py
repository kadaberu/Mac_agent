"""Offline routing tests."""

import datetime as _dt
import os
import unittest
from unittest.mock import MagicMock, patch

from agent_case import AgentCase
import agent as ag


class TestRouting(AgentCase):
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
            self.assertFalse(self.a.guards._is_chat_turn(q), f"Should not be pure chat: {q}")
            sel = self.a.guards._select_tools(q)
            self.assertIsNotNone(sel, f"Should select tools for: {q}")
            names = {t["function"]["name"] for t in sel}
            self.assertIn("search_web", names, f"search_web missing for: {q}")
            self.assertIn("fetch_web", names, f"fetch_web missing for: {q}")

    def test_pure_chat_stays_lightweight(self):
        self.assertTrue(self.a.guards._is_chat_turn("你好，今天心情不错"))
        self.assertTrue(self.a.guards._is_chat_turn("给我讲个冷笑话"))

    def test_fast_path_skips_llm_for_simple_open(self):
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called on fast path")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("打开 YouTube")
        self.assertIn("https://www.youtube.com", reply)

    def test_surgical_tool_routing_keeps_tool_count_small(self):
        sel = self.a.guards._select_tools("用必应搜索 Python")
        names = {t["function"]["name"] for t in sel}
        self.assertIn("search_web", names)
        self.assertLessEqual(len(names), 6)

    def test_fast_path_fuzzy_opens_unlisted_website(self):
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_resolve_site_url", return_value=("https://www.douban.com/", "豆瓣", [])), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("打开 豆瓣")
        self.assertIn("https://www.douban.com/", reply)

    def test_english_fast_path_open_close_bookmarks_clipboard(self):
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            r1 = self.a.run_turn("open YouTube")
        self.assertEqual(r1, "Opened https://www.youtube.com")

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_resolve_site_url", return_value=("https://huggingface.co/", "Hugging Face", [])), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            r2 = self.a.run_turn("open HuggingFace")
        self.assertIn("https://huggingface.co/", r2)

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")):
            r3 = self.a.run_turn("close Safari")
        self.assertEqual(r3, "Closed Safari")

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_load_bookmarks", return_value=[{"name": "Docs", "url": "https://docs.python.org"}]):
            r4 = self.a.run_turn("list my bookmarks")
        self.assertIn("1 bookmark(s)", r4)
        self.assertIn("https://docs.python.org", r4)

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="hello clip", stderr="")):
            r5 = self.a.run_turn("read clipboard")
        self.assertEqual(r5, "hello clip")

        # Complex English sentences must NOT be hijacked by fast path
        self.assertIsNone(self.a.fast_path._try_fast_path("open python.org and summarize"))
        self.assertIsNone(self.a.fast_path._try_fast_path("open report.pdf"))

    def test_surgical_routing_for_new_tools(self):
        sel_spot = {t["function"]["name"] for t in self.a.guards._select_tools("在电脑里全盘找上周修改过的电路 PDF")}
        self.assertIn("spotlight_search", sel_spot)
        sel_ocr = {t["function"]["name"] for t in self.a.guards._select_tools("OCR 识别 桌面/截图.png 里的文字")}
        self.assertIn("ocr_image", sel_ocr)
        sel_pdf = {t["function"]["name"] for t in self.a.guards._select_tools("合并 桌面/a.pdf 和 桌面/b.pdf")}
        self.assertIn("pdf_tools", sel_pdf)
        sel_ppt = {t["function"]["name"] for t in self.a.guards._select_tools("把 桌面/课件.ppt 转为 PDF")}
        self.assertIn("convert_file", sel_ppt)
        self.assertIn("read_document", sel_ppt)
        sel_rx = {t["function"]["name"] for t in self.a.guards._select_tools("用正则批量替换 docs 里的版本号")}
        self.assertIn("regex_replace", sel_rx)

    def test_realtime_weather_routing_and_lean_tool_needed_escalation(self):
        # Realtime weather query routes straight to web_search (3 tools, not 40!)
        self.assertFalse(self.a.guards._is_chat_turn("今天东京的天气怎么样"))
        sel = self.a.guards._select_tools("今天东京的天气怎么样")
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

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat):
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

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat):
            reply = self.a.run_turn("帮我处理一下神秘材料")
        self.assertEqual(reply, "文档工具已就绪。")
        self.assertEqual(seen_sets[0], set())
        self.assertIn("load_tools", seen_sets[1])
        self.assertNotIn("pdf_tools", seen_sets[1])
        self.assertIn("pdf_tools", seen_sets[2])
        self.assertIn("read_document", seen_sets[2])
        self.assertLess(len(seen_sets[2]), 20)

        # 2) Calling an unloaded real tool triggers surgical pack load (never all 40+)
        self.a.session.messages = [self.a.session.messages[0]]
        seen_sets2 = []
        responses2 = [
            {"message": {"content": "TOOL_NEEDED"}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "browser_tabs", "arguments": {"action": "list"}}}]}},
            {"message": {"content": "已切换到 Safari 工具。"}},
        ]
        def fake_chat2(msgs, tools=None, stream_cb=None):
            seen_sets2.append({t["function"]["name"] for t in tools} if tools else set())
            return responses2.pop(0)

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat2):
            reply2 = self.a.run_turn("帮我看个特别隐蔽的东西")
        self.assertEqual(reply2, "已切换到 Safari 工具。")
        self.assertIn("browser_tabs", seen_sets2[2])
        self.assertNotIn("pdf_tools", seen_sets2[2])
        self.assertLess(len(seen_sets2[2]), 20)

        # 3) Unknown hallucinated tool name must never explode to 40+ tools
        base = self.a._fallback_core_tools()
        updated, hint = self.a.guards._recover_unloaded_tools(base, ["get_magic_rate"])
        self.assertLessEqual(len(updated), 6)
        self.assertIn("load_tools", hint)

    def test_link_dump_guard_blocks_lazy_url_list_and_allows_real_answers(self):
        lazy_reply = (
            "根据查询结果，以下是东京的天气预报信息：\n"
            "1. **AccuWeather**: [查看当前条件](https://www.accuweather.com/zh/jp/tokyo)\n"
            "2. **Ventusky**: [查看14天预报](https://www.ventusky.com/zh/tokyo)\n"
            "3. **中国天气网**: [查看10天预报](https://www.weather.com.cn/weather/103010100.shtml)\n"
            "4. **WeatherNews**: [查看东京天气](https://weathernews.jp/onebox/tenki/tokyo/)\n"
        )
        self.assertTrue(self.a.guards._looks_link_dump(lazy_reply, ["search_web"], "现在东京天气怎么样"))
        # Real answer containing actual temperature must pass
        good_reply = "东京当前气温 13°C，小雨，今日 10°C ~ 16°C。参考：[AccuWeather](https://www.accuweather.com/zh/jp/tokyo)"
        self.assertFalse(self.a.guards._looks_link_dump(good_reply, ["search_web"], "现在东京天气怎么样"))
        # If the user explicitly asked for links, allow link lists
        self.assertFalse(self.a.guards._looks_link_dump(lazy_reply, ["search_web"], "给我几个东京天气网站的链接"))

    def test_japanese_language_detection_fast_path_folders_and_slash_lang(self):
        # 1) Trilingual language detection
        self.assertEqual(ag.detect_lang("東京の今の天気は？"), "ja")
        self.assertEqual(ag.detect_lang("東京天気"), "ja")
        self.assertEqual(ag.detect_lang("今天东京的天气怎么样"), "zh")
        self.assertEqual(ag.detect_lang("What is the weather in Tokyo?"), "en")
        self.assertEqual(ag.detect_lang("hello", pref="ja"), "ja")

        # 2) Pure Japanese chat stays lightweight; Japanese tasks route cleanly
        self.assertTrue(self.a.guards._is_chat_turn("こんにちは、元気ですか？"))
        self.assertFalse(self.a.guards._is_chat_turn("東京の今の天気は？"))
        self.assertFalse(self.a.guards._is_chat_turn("デスクトップのPDFを結合して"))
        sel = self.a.guards._select_tools("デスクトップのPDFを結合して")
        names = {t["function"]["name"] for t in sel}
        self.assertIn("pdf_tools", names)

        # 3) Japanese folder alias mapping
        resolved = self.a.workspace._resolve("デスクトップ/demo.txt", must_exist=False)
        self.assertEqual(resolved, os.path.realpath(os.path.join(os.path.expanduser("~"), "Desktop", "demo.txt")))

        # 4) Japanese zero-LLM fast-path (open/close/bookmarks/clipboard/Safari tabs)
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            r_open = self.a.run_turn("YouTubeを開いて")
        self.assertEqual(r_open, "https://www.youtube.com を開きました")

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")):
            r_close = self.a.run_turn("サファリを閉じて")
        self.assertEqual(r_close, "Safari を終了しました")

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_load_bookmarks", return_value=[{"name": "Docs", "url": "https://docs.python.org"}]):
            r_bm = self.a.run_turn("ブックマーク一覧")
        self.assertIn("ブックマーク 1 件", r_bm)

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout="clip-ja", stderr="")):
            r_clip = self.a.run_turn("クリップボードを読んで")
        self.assertEqual(r_clip, "clip-ja")

        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_is_safari_running", return_value=True), \
             patch.object(self.a.tools.handlers, "_run_safari_applescript", return_value=("GitHub\thttps://github.com\n", "")):
            r_tab = self.a.run_turn("Safariの現在のタブ")
        self.assertIn("Safari 現在のタブ", r_tab)
        self.assertIn("https://github.com", r_tab)

        # Complex Japanese sentences must NOT be hijacked by fast path
        self.assertIsNone(self.a.fast_path._try_fast_path("YouTubeを開いて要約して"))
        self.assertIsNone(self.a.fast_path._try_fast_path("デスクトップを開いて"))

        # 5) /lang command switches UI messages to Japanese and back to auto + REPL banner smoke check
        sw = self.a.cli._handle_slash_command("/lang ja")
        self.assertIn("言語モードを設定しました", sw)
        self.assertIn("組み込みコマンド", self.a.cli._handle_slash_command("/help"))
        self.assertIn("リセット", self.a.cli._handle_slash_command("/clear"))
        with patch("builtins.input", side_effect=EOFError):
            self.a.cli.repl()
        self.a.cli._handle_slash_command("/lang auto")
        with patch("builtins.input", side_effect=EOFError):
            self.a.cli.repl()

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
            self.assertFalse(self.a.guards._is_chat_turn(query), f"Expected tool turn: {query}")
            sel = self.a.guards._select_tools(query)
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
            self.assertTrue(self.a.guards._is_chat_turn(chat_msg), f"Should stay pure chat: {chat_msg}")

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
            sel = self.a.guards._select_tools(q) or []
            names = {t["function"]["name"] for t in sel}
            self.assertIn(exp, names, f"{exp} missing for: {q}")

        # 3) Japanese aliases for window layout, dark mode, capture mode, and apps
        self.assertEqual(_compute_window_rect("全画面", 0, 33, 1470, 847)["width"], 1470)
        self.assertEqual(_compute_window_rect("左3分の1", 0, 33, 1470, 847)["width"], 490)
        self.assertEqual(self.a.tools.handlers._resolve_app_alias("フォトショップ"), "Adobe Photoshop 2025")
        self.assertEqual(self.a.tools.handlers._resolve_app_alias("VSコード"), "Visual Studio Code")
        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "dark_mode": True, "theme": "dark"}, "")) as mock_dm:
            self.a.tools.execute_tool("mac_system_control", {"action": "dark_mode", "mode": "ダーク"})
        self.assertEqual(mock_dm.call_args[0][2]["mode"], "dark")

        # 4) Interactive _ask confirmation plans follow active_lang cleanly (no Chinese leakage in EN/JA!)
        for lang, must_contain, forbid_zh in (
            ("en", "Create Apple Reminder", True),
            ("zh", "新建提醒事项", False),
            ("ja", "リマインダーを新規作成", False),
        ):
            self.a.session.active_lang = lang
            seen_steps = []
            with patch.object(self.a.workspace, "_ask", side_effect=lambda steps: (seen_steps.extend(steps), False)[1]):
                self.a.tools.execute_tool("apple_reminders", {"action": "create", "title": "Buy milk", "due": "tomorrow at 9am"})
            joined = " ".join(seen_steps)
            self.assertIn(must_contain, joined)
            if forbid_zh:
                self.assertIsNone(_re.search(r"[\u4e00-\u9fff]", joined), f"Chinese leaked in EN plan: {joined}")
        self.a.session.active_lang = "en"

        # 5) Fast-path explicit light mode vs toggle
        with patch.object(self.a.tools, "execute_tool", return_value={"ok": True, "dark_mode": False}) as mock_ex:
            self.a.fast_path._try_fast_path("切换浅色模式")
        self.assertEqual(mock_ex.call_args[0][1]["mode"], "light")
