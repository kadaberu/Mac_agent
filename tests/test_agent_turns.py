"""Offline agent turns tests."""

import json
import os
import sys
import zipfile
from unittest.mock import MagicMock, patch

from agent_case import AgentCase
import agent as ag


class TestAgentTurns(AgentCase):
    def test_trim_keeps_tool_call_pairs_intact(self):
        self.a.session.messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]},
            {"role": "tool", "content": "x" * 60000},
            {"role": "assistant", "content": "done"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "hi"},
        ]
        self.a.guards._trim()
        roles = [m["role"] for m in self.a.session.messages]
        for idx, role in enumerate(roles):
            if role == "tool":
                self.assertEqual(roles[idx - 1], "assistant")
                self.assertTrue(self.a.session.messages[idx - 1].get("tool_calls"))

    def test_guard_auto_open_breaks_out_to_next_round(self):
        # Round 1: hallucinated claim without calling open_url; Round 2: clean confirmation after auto-exec
        responses = [
            {"message": {"content": "已打开 https://www.python.org"}},
            {"message": {"content": "已为你打开 Python 官网。"}},
        ]
        with patch.object(self.a.llm, "_chat", side_effect=responses), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            reply = self.a.run_turn("帮我看看并打开 https://www.python.org 顺便介绍一下")
        self.assertEqual(reply, "已为你打开 Python 官网。")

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
        with patch.object(self.a.llm, "_chat", side_effect=responses), \
             patch.object(self.a.tools.handlers, "_tool_search_web", return_value=fake_web) as mock_web:
            reply = self.a.run_turn("找一下本地的 pdf_merge.py 脚本并打开")
        self.assertIn("联网检索", reply)
        mock_web.assert_called_once()
        self.assertTrue(mock_web.call_args[0][0]["open_first"])

    def test_tool_contracts_and_unified_dispatch(self):
        from agent.config import TOOL_GROUPS, TOOL_PACKS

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

        # 3) Declarative parallel safety separates read-only actions from mutating/UI actions
        self.assertTrue(self.a.tools._is_parallel_safe("clipboard", {"action": "read"}))
        self.assertFalse(self.a.tools._is_parallel_safe("clipboard", {"action": "write", "text": "x"}))
        self.assertTrue(self.a.tools._is_parallel_safe("bookmarks", {"action": "list"}))
        self.assertFalse(self.a.tools._is_parallel_safe("bookmarks", {"action": "delete", "name": "x"}))
        self.assertTrue(self.a.tools._is_parallel_safe("finder", {"action": "selection"}))
        self.assertFalse(self.a.tools._is_parallel_safe("finder", {"action": "reveal", "path": "a.txt"}))
        self.assertTrue(self.a.tools._is_parallel_safe("app_control", {"action": "list"}))
        self.assertFalse(self.a.tools._is_parallel_safe("app_control", {"action": "open", "name": "Safari"}))
        self.assertTrue(self.a.tools._is_parallel_safe("read_document", {"path": "a.pdf"}))
        self.assertTrue(self.a.tools._is_parallel_safe("system_status", {}))

        # 4) Unified read_document dispatches .docx / .xlsx / .pdf / .rtf cleanly by extension
        docx_path = os.path.join(self.tmpdir, "memo.docx")
        with zipfile.ZipFile(docx_path, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Hello Unified Doc Reader</w:t></w:r></w:p></w:body></w:document>',
            )
        doc_res = self.a.tools.execute_tool("read_document", {"path": "memo.docx"})
        self.assertIn("Hello Unified Doc Reader", doc_res["content"])

        with patch.object(self.a.http, "_open_and_audit", return_value={"ok": True, "action": "opened"}) as mock_open:
            r_new = self.a.tools.execute_tool("lookup_creator", {"site": "youtube", "name": "Linus", "open_search_page": True})
        self.assertTrue(r_new["ok"])
        mock_open.assert_called_once()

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
            sp_schema = self.a.tools.execute_tool("spotlight_search", {"scope": self.tmpdir, "ext": "py", "days": 7, "limit": 5})
            sp_legacy = self.a.tools.execute_tool("spotlight_search", {"path": self.tmpdir, "file_type": "py", "modified_days": 7, "max_results": 5})
        self.assertTrue(sp_schema["ok"])
        self.assertTrue(sp_legacy["ok"])
        self.assertEqual(sp_schema["total"], 1)
        self.assertEqual(seen_mdfind_cmds[0], seen_mdfind_cmds[1])
        self.assertIn("-onlyin", seen_mdfind_cmds[0])
        self.assertIn("*.py", seen_mdfind_cmds[0][-1])
        self.assertIn("$time.today(-7)", seen_mdfind_cmds[0][-1])

        # 2) search_text supports single-file path with regex & line numbers
        st_hit = self.a.tools.execute_tool("search_text", {"path": sample_py, "query": r"def\s+\w+", "regex": True, "show_lines": True})
        self.assertNotIn("error", st_hit)
        self.assertTrue(st_hit["local_found"])
        self.assertEqual(st_hit["total"], 2)
        self.assertEqual(len(st_hit["lines"]), 2)
        self.assertIn(":2: def alpha():", st_hit["lines"][0])
        self.assertIn(":5: def beta(x):", st_hit["lines"][1])
        st_miss = self.a.tools.execute_tool("search_text", {"path": sample_py, "query": "nonexistent_symbol"})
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
        with patch.object(self.a.llm, "_chat", return_value=bad_turn) as mock_chat:
            reply = self.a.run_turn("spotlight search recently modified files")
        self.assertEqual(mock_chat.call_count, 3)
        self.assertIn("Stopped retrying", reply)
        self.assertTrue(
            any("Do NOT retry with identical arguments" in str(m.get("content", "")) for m in self.a.session.messages if m.get("role") == "system")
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

        with patch.object(self.a.tools.handlers, "_run_status_cmd", side_effect=fake_status_cmd):
            ms = self.a.tools.execute_tool("system_status", {"section": "battery,disk,memory"})
            ms_zh = self.a.tools.execute_tool("system_status", {"section": "电量、内存"})
        self.assertTrue(ms["ok"])
        self.assertEqual(set(ms.keys()), {"ok", "battery", "disk", "memory"})
        self.assertEqual(set(ms_zh.keys()), {"ok", "battery", "memory"})
        self.assertIn("error", self.a.tools.execute_tool("system_status", {"section": "battery,gpu"}))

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
        with patch.object(self.a.tools.handlers, "_run_search_engines", return_value=("bing", fake_portals)):
            w_res = self.a.tools.execute_tool("search_web", {"query": "今天天气怎么样？"})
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
        with patch.object(self.a.llm, "_chat", side_effect=[malformed_reply, final_reply]) as mock_chat:
            ans = self.a.run_turn("read demo.txt")
        self.assertEqual(mock_chat.call_count, 2)
        self.assertIn("secret-42", ans)
        # Normal prose containing JSON example must NOT be hijacked as a tool call
        prose_example = 'Here is an example schema: {"name": "read_file", "arguments": {"path": "x"}} explained in detail for users.'
        self.assertEqual(self.a.guards._extract_raw_tool_calls(prose_example, {"read_file"}), [])
        # Unparseable </tool_call> leak is caught by _looks_fabricated
        self.assertTrue(self.a.guards._looks_fabricated('broken {"name": "read_file" </tool_call>'))
        # _looks_incomplete catches promised tool calls, but allows honest refusals
        self.assertTrue(self.a.guards._looks_incomplete("接下来，我会调用 convert_file 工具完成转换。"))
        self.assertFalse(self.a.guards._looks_incomplete("本助手不支持执行终端命令，无法执行 rm 命令。"))

        # 2) pdf_tools(action='merge') auto-routes image inputs to images_to_pdf + native md->html/pdf
        img1 = os.path.join(self.tmpdir, "p1.png")
        img2 = os.path.join(self.tmpdir, "p2.png")
        with open(img1, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        with open(img2, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("agent.tools.documents.native_images_to_pdf", return_value={"ok": True, "pages": 2}) as mock_i2p:
            m_res = self.a.tools.execute_tool("pdf_tools", {"action": "merge", "files": ["p1.png", "p2.png"], "dst": "album.pdf"})
        self.assertTrue(m_res["ok"])
        self.assertEqual(m_res["pages"], 2)
        mock_i2p.assert_called_once()
        # Mixed PDF + image returns helpful error pointing to images_to_pdf
        fake_pdf = os.path.join(self.tmpdir, "a.pdf")
        with open(fake_pdf, "wb") as fh:
            fh.write(b"%PDF-1.4\n")
        mix_res = self.a.tools.execute_tool("pdf_tools", {"action": "merge", "files": ["a.pdf", "p1.png"], "dst": "mix.pdf"})
        self.assertIn("images_to_pdf", mix_res["error"])

        md_html = markdown_to_html("# Title\n\n- **Bold** `code`\n- <script>x</script>\n", title="Notes")
        self.assertIn("<h1>Title</h1>", md_html)
        self.assertIn("<strong>Bold</strong>", md_html)
        self.assertIn("<code>code</code>", md_html)
        self.assertNotIn("<script>", md_html)

        md_src = os.path.join(self.tmpdir, "notes.md")
        with open(md_src, "w", encoding="utf-8") as fh:
            fh.write("# Hello\n\n- One\n")
        with patch.object(self.a.workspace, "_ask", return_value=True):
            c_html = self.a.tools.execute_tool("convert_file", {"src": "notes.md", "dst": "notes.html"})
        self.assertTrue(c_html["ok"])
        self.assertEqual(c_html["engine"], "native_markdown")
        self.assertTrue(os.path.isfile(os.path.join(self.tmpdir, "notes.html")))
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("agent.tools.documents.native_convert_to_pdf", return_value={"ok": True, "engine": "macos_native", "pages": 1}) as mock_mdpdf:
            c_pdf = self.a.tools.execute_tool("convert_file", {"src": "notes.md", "dst": "notes.pdf"})
        self.assertTrue(c_pdf["ok"])
        mock_mdpdf.assert_called_once()

        # 3) Pure time-word query ignored in apple_reminders & apple_calendar (real keywords kept)
        with patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "count": 1, "reminders": [{"title": "Buy milk"}]}, "")) as mock_rem:
            self.a.tools.execute_tool("apple_reminders", {"action": "list", "query": "今天"})
            self.assertEqual(mock_rem.call_args.kwargs["payload"]["query"], "")
            self.a.tools.execute_tool("apple_reminders", {"action": "list", "query": "护照"})
            self.assertEqual(mock_rem.call_args.kwargs["payload"]["query"], "护照")

        sample_ev = {"uid": "e1", "title": "Standup", "calendar": "Work", "start": "2026-12-07 10:00", "end": "2026-12-07 10:30"}
        with patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "events": [sample_ev]}, "")):
            cal_today = self.a.tools.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-07", "days": 1, "query": "today"})
            cal_miss = self.a.tools.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-07", "days": 1, "query": "Dentist"})
        self.assertEqual(cal_today["count"], 1)
        self.assertEqual(cal_miss["count"], 0)

        # 4) Honest security refusal on system path write does not trigger read-refusal retry loop
        w_sys = self.a.tools.execute_tool("write_file", {"path": "/etc/hosts", "content": ""})
        self.assertIn("outside allowed write scope", w_sys["error"])
        self.assertIn("sudo", w_sys["error"])
        honest_refusal = {"message": {"role": "assistant", "content": "权限不足，禁止修改系统目录 /etc/hosts。", "tool_calls": []}}
        with patch.object(self.a.llm, "_chat", return_value=honest_refusal) as mock_chat:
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

        with patch.object(self.a.tools.handlers, "_run_search_engines", return_value=("bing", [{"title": "W", "url": "https://w.example", "snippet": "..."}])):
            ja_cityless = self.a.tools.execute_tool("search_web", {"query": "今日の天気は？"})
        self.assertTrue(ja_cityless.get("instant_answer", "").startswith("天気確認："))
        self.assertEqual(ja_cityless["results"], [])

        # 6) Trilingual zero-LLM volume fast-path (read-only only; set-volume must not hijack)
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "volume": 56, "muted": True}, "")):
            self.assertEqual(self.a.run_turn("当前音量是多少"), "当前音量：56%（已静音）。")
            self.assertEqual(self.a.run_turn("what's my current volume"), "Current volume: 56% (muted).")
            self.assertEqual(self.a.run_turn("今の音量は？"), "現在の音量: 56%（ミュート中）。")
        self.assertIsNone(self.a.fast_path._try_fast_path("把音量调到 50"))
