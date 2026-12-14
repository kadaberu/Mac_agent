"""Offline apple apps tests."""

import datetime as _dt
import json
import os
import sys
from unittest.mock import MagicMock, patch

from agent_case import AgentCase
import agent as ag


class TestAppleApps(AgentCase):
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

        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
        pdf1 = os.path.join(self.tmpdir, "part1.pdf")
        pdf2 = os.path.join(self.tmpdir, "part2.pdf")
        for p in (pdf1, pdf2):
            w = PdfWriter()
            w.add_blank_page(width=200, height=200)
            with open(p, "wb") as fh:
                w.write(fh)

        # 1) finder_selection enriches JXA output with size/ext/display_path
        with patch.object(
            self.a.tools.handlers, "_run_jxa",
            return_value=({"ok": True, "paths": [pdf1, pdf2], "current_folder": self.tmpdir}, ""),
        ):
            sel = self.a.tools.execute_tool("finder", {"action": "selection"})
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
            rev = self.a.tools.execute_tool("finder", {"action": "reveal", "path": "part1"})
        self.assertTrue(rev["ok"])
        self.assertEqual(seen_cmds[0], ["open", "-R", os.path.realpath(pdf1)])

        # 3) Multi-step combo: "把 Finder 选中的几个 PDF 合并" loads BOTH finder_selection + pdf_tools on Round 1
        merged_out = os.path.join(self.tmpdir, "merged.pdf")
        seen_tool_sets = []
        replies = iter([
            {"message": {"content": "", "tool_calls": [{"function": {"name": "finder", "arguments": {"action": "selection"}}}]}},
            {"message": {"content": "", "tool_calls": [{"function": {"name": "pdf_tools", "arguments": {"action": "merge", "files": [os.path.realpath(pdf1), os.path.realpath(pdf2)], "dst": merged_out}}}]}},
            {"message": {"content": "已把 Finder 选中的 2 个 PDF 合并为 merged.pdf。"}},
        ])

        def fake_chat(msgs, tools=None, stream_cb=None):
            seen_tool_sets.append({t["function"]["name"] for t in (tools or [])})
            return next(replies)

        with patch.object(self.a.llm, "_chat", side_effect=fake_chat), \
             patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "paths": [pdf1, pdf2], "current_folder": self.tmpdir}, "")), \
             patch.object(self.a.workspace, "_ask", return_value=True):
            reply = self.a.run_turn("把 Finder 选中的几个 PDF 合并")
        self.assertIn("merged.pdf", reply)
        self.assertTrue(os.path.isfile(merged_out))
        self.assertIn("finder", seen_tool_sets[0])
        self.assertIn("pdf_tools", seen_tool_sets[0])
        self.assertLess(len(seen_tool_sets[0]), 12)

    def test_apple_notes_reminders_and_calendar_workflows(self):
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")

        # 1) Automation -1743 TCC error surfaces localized System Settings guidance
        with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="execution error: Not authorized to send Apple events to Notes. (-1743)")):
            self.a.session.active_lang = "zh"
            tcc_err_zh = self.a.tools.execute_tool("apple_notes", {"action": "list"})
            self.a.session.active_lang = "en"
            tcc_err_en = self.a.tools.execute_tool("apple_notes", {"action": "list"})
            self.a.session.active_lang = "ja"
            tcc_err_ja = self.a.tools.execute_tool("apple_notes", {"action": "list"})
        self.assertIn("自动化权限", tcc_err_zh["error"])
        self.assertIn("Automation permission", tcc_err_en["error"])
        self.assertIn("オートメーション権限", tcc_err_ja["error"])
        self.assertIn("Notes", tcc_err_en["error"])
        self.a.session.active_lang = "en"

        # 2) Notes create: cancel vs confirm + JSON argv payload (zero source interpolation)
        with patch.object(self.a.workspace, "_ask", return_value=False):
            cancelled = self.a.tools.execute_tool("apple_notes", {"action": "create", "title": "Secret", "body": "Body"})
        self.assertTrue(cancelled.get("cancelled"))

        captured_jxa_cmds = []

        def fake_jxa_subproc(cmd, **kw):
            captured_jxa_cmds.append(cmd)
            payload = json.loads(cmd[-1])
            if payload.get("action") == "create" and "html_body" in payload:
                return MagicMock(returncode=0, stdout=json.dumps({"ok": True, "id": "note-1", "title": payload["title"], "folder": "Notes"}), stderr="")
            return MagicMock(returncode=0, stdout=json.dumps({"ok": True}), stderr="")

        malicious_title = 'Quote" \\ \n do shell script "whoami"'
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_jxa_subproc):
            created = self.a.tools.execute_tool("apple_notes", {"action": "create", "title": malicious_title, "body": "Line 1\nLine 2"})
        self.assertTrue(created["ok"])
        # User payload is strictly passed in argv[-1], never interpolated into script source (cmd[4])
        self.assertNotIn("whoami", captured_jxa_cmds[0][4])
        sent_payload = json.loads(captured_jxa_cmds[0][-1])
        self.assertEqual(sent_payload["title"], malicious_title)
        self.assertIn("&quot;", sent_payload["html_body"])

        # 3) Reminders: create + complete (ambiguous protection vs exact match)
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "id": "r-1", "title": "提交报销单", "list": "工作", "due": "2026-12-08 15:00"}, "")) as mock_jxa:
            r_add = self.a.tools.execute_tool("apple_reminders", {"action": "create", "title": "提交报销单", "due": "2026-12-08 15:00", "priority": "high", "list_name": "工作"})
        self.assertTrue(r_add["ok"])
        self.assertEqual(mock_jxa.call_args[1]["payload"]["priority"], 1)
        self.assertTrue(mock_jxa.call_args[1]["payload"]["has_time"])

        # Ambiguous complete must fail WITHOUT invoking _ask
        ambig_items = [
            {"id": "r-1", "title": "买牛奶", "list": "家庭", "due": ""},
            {"id": "r-2", "title": "买牛奶和鸡蛋", "list": "家庭", "due": ""},
        ]
        with patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "reminders": ambig_items}, "")), \
             patch.object(self.a.workspace, "_ask") as mock_ask:
            amb = self.a.tools.execute_tool("apple_reminders", {"action": "complete", "title": "牛奶"})
        self.assertIn("error", amb)
        self.assertEqual(len(amb.get("candidates", [])), 2)
        mock_ask.assert_not_called()

        # Unique complete prompts _ask and calls complete_by_id
        with patch.object(
            self.a.tools.handlers, "_run_jxa",
            side_effect=[
                ({"ok": True, "reminders": [ambig_items[0]]}, ""),
                ({"ok": True, "id": "r-1", "title": "买牛奶", "list": "家庭"}, ""),
            ],
        ), patch.object(self.a.workspace, "_ask", return_value=True):
            done = self.a.tools.execute_tool("apple_reminders", {"action": "complete", "title": "买牛奶"})
        self.assertTrue(done["ok"])

        # 4) Calendar: events with recurring expansion + create validation
        raw_cal = {
            "ok": True,
            "events": [
                {"uid": "e1", "title": "Product Review", "calendar": "Work", "start": "2026-12-08 15:00", "end": "2026-12-08 16:00", "all_day": False, "location": "Room A", "notes": "", "recurrence": ""},
                {"uid": "e2", "title": "Weekly Sync", "calendar": "Work", "start": "2026-11-03 10:00", "end": "2026-11-03 10:30", "all_day": False, "location": "", "notes": "", "recurrence": "FREQ=WEEKLY;INTERVAL=1"},
            ],
        }
        with patch.object(self.a.tools.handlers, "_run_jxa", return_value=(raw_cal, "")):
            evs = self.a.tools.execute_tool("apple_calendar", {"action": "events", "start": "2026-12-08", "days": 1})
        self.assertTrue(evs["ok"])
        self.assertEqual([e["title"] for e in evs["events"]], ["Weekly Sync", "Product Review"])
        self.assertTrue(evs["events"][0]["recurring"])

        # Create calendar event defaults end to +1 hour and validates end > start
        bad_ev = self.a.tools.execute_tool("apple_calendar", {"action": "create", "title": "Bad", "start": "2026-12-08 15:00", "end": "2026-12-08 14:00"})
        self.assertIn("end time", bad_ev["error"].lower())
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch.object(self.a.tools.handlers, "_run_jxa", return_value=({"ok": True, "uid": "u-new", "title": "Demo", "calendar": "Work", "start": "2026-12-08 15:00", "end": "2026-12-08 16:00"}, "")) as mock_cal:
            ok_ev = self.a.tools.execute_tool("apple_calendar", {"action": "create", "title": "Demo", "start": "2026-12-08 15:00"})
        self.assertTrue(ok_ev["ok"])
        self.assertEqual(mock_cal.call_args[1]["payload"]["end_parts"], [2026, 12, 8, 16, 0])

        # Verify audit log recorded write operations
        with open(self.a.runtime.audit_log, "r", encoding="utf-8") as fh:
            audit_lines = [json.loads(ln) for ln in fh if ln.strip()]
        audited_tools = {rec["tool"] for rec in audit_lines}
        self.assertTrue({"apple_notes", "apple_reminders", "apple_calendar"}.issubset(audited_tools))

    def test_apple_shortcuts_list_run_inputs_and_safety(self):
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
        sample_file = os.path.join(self.tmpdir, "photo.txt")
        with open(sample_file, "w", encoding="utf-8") as fh:
            fh.write("img")

        # 1) List + query filter + folders
        with patch.object(self.a.tools.handlers, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="Dark Mode\nSummarize Clipboard\nDaily Brief\n", stderr="")):
            lst = self.a.tools.execute_tool("apple_shortcuts", {"action": "list", "query": "dark"})
        self.assertTrue(lst["ok"])
        self.assertEqual(lst["shortcuts"], ["Dark Mode"])

        # 2) Control-character injection rejected
        with patch.object(self.a.tools.handlers, "_shortcuts_bin", return_value="/usr/bin/shortcuts"):
            bad = self.a.tools.execute_tool("apple_shortcuts", {"action": "run", "name": "Bad\nName"})
        self.assertIn("invalid control characters", bad["error"])

        # 3) Nonexistent shortcut returns fuzzy candidates without invoking _ask
        with patch.object(self.a.tools.handlers, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch.object(self.a.tools.handlers, "_list_shortcuts_raw", return_value=(["Dark Mode", "Daily Brief"], "")), \
             patch.object(self.a.workspace, "_ask") as mock_ask:
            miss = self.a.tools.execute_tool("apple_shortcuts", {"action": "run", "name": "Dark"})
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

        with patch.object(self.a.tools.handlers, "_shortcuts_bin", return_value="/usr/bin/shortcuts"), \
             patch.object(self.a.tools.handlers, "_list_shortcuts_raw", return_value=(["Dark Mode", "Daily Brief"], "")), \
             patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_run_shortcut):
            ran = self.a.tools.execute_tool("apple_shortcuts", {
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
            self.assertFalse(self.a.guards._is_chat_turn(query), f"Should route to tools: {query}")
            sel = self.a.guards._select_tools(query)
            self.assertIsNotNone(sel)
            names = {t["function"]["name"] for t in sel}
            self.assertIn(expected_tool, names, f"{expected_tool} missing for: {query}")

        # 2) load_tools("apple") and aliases expand the apple pack cleanly
        for alias in ("apple", "finder", "notes", "reminders", "calendar", "shortcuts"):
            res = self.a.tools.handlers._tool_load_tools({"pack": alias})
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack"], "apple")
            self.assertIn("apple_calendar", res["loaded_tools"])

        # 3) Fast-path triggers for simple Finder selection & Shortcuts list, NOT compound tasks
        with patch.object(
            self.a.tools, "execute_tool",
            return_value={"ok": True, "count": 1, "selected": [{"display_path": "a.pdf", "is_dir": False}], "current_folder": "."},
        ):
            self.assertIn("a.pdf", self.a.fast_path._try_fast_path("查看访达选中的文件"))
            self.assertIn("a.pdf", self.a.fast_path._try_fast_path("show finder selection"))
            self.assertIn("a.pdf", self.a.fast_path._try_fast_path("Finderで選択中のファイル"))
        self.assertIsNone(self.a.fast_path._try_fast_path("把 Finder 选中的几个 PDF 合并"))

        with patch.object(self.a.tools, "execute_tool", return_value={"ok": True, "count": 2, "shortcuts": ["Morning", "Night"]}):
            self.assertIn("Morning", self.a.fast_path._try_fast_path("列出我的快捷指令"))
            self.assertIn("Night", self.a.fast_path._try_fast_path("list shortcuts"))
            self.assertIn("Morning", self.a.fast_path._try_fast_path("ショートカット一覧"))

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

        apple_tools = self.a.tools._merge_tool_names([], ["finder", "apple_calendar", "apple_shortcuts"])
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "check today's schedule"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c_cal", "function": {"name": "apple_calendar", "arguments": {"action": "events", "days": 2}}}]},
            {"role": "tool", "tool_call_id": "c_cal", "content": json.dumps({"ok": True, "count": 1, "events": [{"title": "Standup", "start": "2026-12-08 10:00"}]})},
        ]

        oa = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="openai", base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-test")
        seen_oa = {}
        with patch.object(oa.llm, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_oa.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"choices": [{"message": {"role": "assistant", "content": "You have Standup tomorrow."}}]}))[1]):
            r_oa = oa.llm._chat(msgs, tools=apple_tools)
        self.assertIn("Standup", r_oa["message"]["content"])
        self.assertEqual([t["function"]["name"] for t in seen_oa["body"]["tools"]], ["finder", "apple_calendar", "apple_shortcuts"])

        cl = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5", api_key="sk-ant")
        seen_cl = {}
        with patch.object(cl.llm, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_cl.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"content": [{"type": "text", "text": "You have Standup tomorrow."}]}))[1]):
            r_cl = cl.llm._chat(msgs, tools=apple_tools)
        self.assertIn("Standup", r_cl["message"]["content"])
        self.assertEqual([t["name"] for t in seen_cl["body"]["tools"]], ["finder", "apple_calendar", "apple_shortcuts"])
        self.assertEqual(seen_cl["body"]["messages"][-1]["content"][0]["type"], "tool_result")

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
