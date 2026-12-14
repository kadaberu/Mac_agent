"""Offline mac control tests."""

import datetime as _dt
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from agent_case import AgentCase
import agent as ag


class TestMacControl(AgentCase):
    def test_close_app_resolves_alias_and_escapes_applescript(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")

        with patch("subprocess.run", side_effect=fake_run):
            res = self.a.tools.execute_tool("app_control", {"action": "close", "name": "微信"})
        self.assertTrue(res.get("ok"))
        self.assertIn('tell application "WeChat"', captured["cmd"][2])

    def test_p0_applescript_escaping_and_injection_rejection(self):
        from agent.tools.browser import _escape_applescript_string

        # 1) Escaper neutralizes quotes, backslashes, and all ASCII control characters via valid AppleScript
        escaped = _escape_applescript_string('Evil"App\\Name\n\r\t\x00')
        self.assertEqual(escaped, 'Evil\\"App\\\\Name\\n\\r\\t" & (character id 0) & "')
        self.assertFalse(any(ord(c) < 32 or ord(c) == 127 for c in escaped))

        # 2) close_app rejects control-char injection payloads before calling subprocess
        with patch("subprocess.run", side_effect=AssertionError("Must not run osascript on control chars")):
            bad = self.a.tools.execute_tool("app_control", {"action": "close", "name": 'Safari"\ndo shell script "id"\n--'})
        self.assertIn("invalid control characters", bad.get("error", ""))

        # 3) close_app safely escapes quotes and backslashes when calling osascript
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout="closed", stderr="")

        with patch("subprocess.run", side_effect=fake_run):
            ok = self.a.tools.execute_tool("app_control", {"action": "close", "name": 'Demo"App\\1'})
        self.assertTrue(ok.get("ok"))
        self.assertEqual(captured["cmd"][:2], ["osascript", "-e"])
        self.assertIn('tell application "Demo\\"App\\\\1"', captured["cmd"][2])

    def test_open_app_with_files_manage_apps_and_window_layout(self):
        from agent.tools.mac_control import _compute_window_rect

        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
        img = os.path.join(self.tmpdir, "photo.png")
        with open(img, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n")

        # 1) open_app with path/paths resolves aliases & loose filenames
        seen_cmds = []

        def fake_open(cmd, **kw):
            seen_cmds.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("subprocess.run", side_effect=fake_open):
            r1 = self.a.tools.execute_tool("app_control", {"action": "open", "name": "VSCode", "path": "."})
            r2 = self.a.tools.execute_tool("app_control", {"action": "open", "name": "Photoshop", "paths": ["photo"]})
        self.assertTrue(r1["ok"])
        self.assertEqual(seen_cmds[0], ["open", "-a", "Visual Studio Code", self.a.runtime.root])
        self.assertTrue(r2["ok"])
        self.assertEqual(seen_cmds[1], ["open", "-a", "Adobe Photoshop 2025", os.path.realpath(img)])
        bad_open = self.a.tools.execute_tool("app_control", {"action": "open", "name": "Safari\nEvil"})
        self.assertIn("invalid control characters", bad_open["error"])

        # 2) manage_apps: list, frontmost, activate, hide (blocks critical OS process)
        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "count": 2, "frontmost": "Safari", "apps": [{"name": "Safari", "frontmost": True, "hidden": False}]}, "")):
            ml = self.a.tools.execute_tool("app_control", {"action": "list"})
        self.assertTrue(ml["ok"])
        self.assertEqual(ml["frontmost"], "Safari")

        blocked_hide = self.a.tools.execute_tool("app_control", {"action": "hide", "name": "loginwindow"})
        self.assertIn("safety", blocked_hide["error"].lower())

        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "name": "Visual Studio Code"}, "")) as mock_ma:
            act = self.a.tools.execute_tool("app_control", {"action": "activate", "name": "vscode"})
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
        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "app": "Safari", "layout": "left", "bounds": {"x": 0, "y": 33, "width": 735, "height": 847}}, "")) as mock_wl:
            wl = self.a.tools.execute_tool("window_layout", {"app": "Safari", "layout": "左半屏"})
        self.assertTrue(wl["ok"])
        self.assertEqual(mock_wl.call_args[0][2]["fractions"], [0.0, 0.0, 0.5, 1.0])

        with patch.object(self.a.tools.handlers, "_run_jxa", return_value=(None, "System Events 执行失败：osascript is not allowed assistive access. (-25211)")):
            self.a.session.active_lang = "zh"
            acc_zh = self.a.tools.execute_tool("window_layout", {"layout": "right"})
            self.a.session.active_lang = "en"
            acc_en = self.a.tools.execute_tool("window_layout", {"layout": "right"})
            self.a.session.active_lang = "ja"
            acc_ja = self.a.tools.execute_tool("window_layout", {"layout": "right"})
        self.assertIn("辅助功能", acc_zh["error"])
        self.assertIn("Accessibility permission", acc_en["error"])
        self.assertIn("アクセシビリティ権限", acc_ja["error"])
        self.a.session.active_lang = "en"

    def test_mac_system_control_volume_dark_mode_notify_sleep_caffeinate(self):
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
        self.a.tools.handlers.caffeinate_state_file = os.path.join(self.tmpdir, "caffeinate.json")

        # 1) Volume clamping & validation
        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "volume": 100, "muted": False}, "")) as mock_vol:
            v = self.a.tools.execute_tool("mac_system_control", {"action": "set_volume", "volume": 150})
        self.assertTrue(v["ok"])
        self.assertEqual(mock_vol.call_args[0][2]["volume"], 100)
        self.assertIn("error", self.a.tools.execute_tool("mac_system_control", {"action": "set_volume", "volume": "loud"}))

        # 2) Dark mode & system notification (JSON argv payload, zero injection)
        with patch.object(self.a.tools.handlers, "_run_mac_jxa", return_value=({"ok": True, "dark_mode": True, "theme": "dark"}, "")):
            dm = self.a.tools.execute_tool("mac_system_control", {"action": "dark_mode", "mode": "深色"})
        self.assertTrue(dm["ok"])
        self.assertTrue(dm["dark_mode"])

        self.assertIn("error", self.a.tools.execute_tool("mac_system_control", {"action": "notify", "title": "Hi"}))
        seen_notify_cmds = []

        def fake_notify(cmd, **kw):
            seen_notify_cmds.append(cmd)
            return MagicMock(returncode=0, stdout=json.dumps({"ok": True, "title": "Alert", "message": "Done"}), stderr="")

        with patch("subprocess.run", side_effect=fake_notify):
            nf = self.a.tools.execute_tool("mac_system_control", {"action": "notify", "title": 'Alert "1"', "message": 'Body\ndo shell script "id"'})
        self.assertTrue(nf["ok"])
        self.assertNotIn("do shell script", seen_notify_cmds[0][4])

        # 3) Sleep MUST require _ask confirmation
        with patch.object(self.a.workspace, "_ask", return_value=False), \
             patch("subprocess.run") as mock_sub:
            sl_no = self.a.tools.execute_tool("mac_system_control", {"action": "sleep"})
        self.assertTrue(sl_no.get("cancelled"))
        mock_sub.assert_not_called()

        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="", stderr="")) as mock_sub:
            sl_ok = self.a.tools.execute_tool("mac_system_control", {"action": "sleep"})
        self.assertTrue(sl_ok["ok"])
        self.assertEqual(mock_sub.call_args[0][0][-1], "sleepnow")

        # 4) Caffeinate lifecycle: cancel, confirm start, status, stop
        with patch.object(self.a.workspace, "_ask", return_value=False):
            caf_no = self.a.tools.execute_tool("mac_system_control", {"action": "caffeinate", "minutes": 45})
        self.assertTrue(caf_no.get("cancelled"))

        fake_proc = MagicMock(pid=987654)
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("subprocess.Popen", return_value=fake_proc) as mock_popen:
            caf_ok = self.a.tools.execute_tool("mac_system_control", {"action": "caffeinate", "minutes": 45})
        self.assertTrue(caf_ok["ok"])
        self.assertEqual(caf_ok["pid"], 987654)
        self.assertEqual(mock_popen.call_args[0][0][-3:], ["-di", "-t", "2700"])
        self.assertTrue(os.path.isfile(self.a.tools.handlers.caffeinate_state_file))

        with patch("os.kill") as mock_kill, \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="caffeinate\n", stderr="")):
            st = self.a.tools.execute_tool("mac_system_control", {"action": "caffeinate_status"})
            self.assertTrue(st["active"])
            self.assertEqual(st["pid"], 987654)
            stopped = self.a.tools.execute_tool("mac_system_control", {"action": "caffeinate_stop"})
            self.assertTrue(stopped["stopped"])
            self.assertFalse(os.path.exists(self.a.tools.handlers.caffeinate_state_file))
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
        with patch.object(self.a.tools.handlers, "_run_status_cmd", return_value="Now drawing from 'AC Power'\n -InternalBattery-0\t95%; charged; 0:00 remaining\n"):
            st = self.a.tools.execute_tool("system_status", {"section": "battery"})
        self.assertTrue(st["ok"])
        self.assertEqual(st["battery"]["percent"], 95)
        self.assertIn("error", self.a.tools.execute_tool("system_status", {"section": "gpu"}))

    def test_capture_screen_modes_ocr_chain_and_cleanup(self):
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")

        # 1) Fullscreen + save=True requires _ask confirmation (cancel -> cancelled & confirmed=False; allow -> saved & audited)
        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch.object(self.a.workspace, "_ask", return_value=False) as mock_ask_no, \
             patch("subprocess.run") as mock_sub_no:
            cancelled = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "screen.png"})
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
             patch.object(self.a.workspace, "_ask", return_value=True) as mock_ask_yes, \
             patch("subprocess.run", side_effect=fake_cap_ok) as mock_run:
            saved = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "screen.png"})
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
             patch.object(self.a.workspace, "_ask") as mock_ask_sel, \
             patch("subprocess.run", side_effect=fake_cap_ocr) as mock_run, \
             patch("agent.tools.mac_control.native_vision_ocr", return_value={"text": "エラー: 接続が拒否されました"}):
            ocr_cap = self.a.tools.execute_tool("capture_screen", {"mode": "selection", "ocr": True})
        self.assertTrue(ocr_cap["ok"])
        self.assertFalse(ocr_cap["saved"])
        self.assertEqual(ocr_cap["engine"], "apple_vision")
        self.assertIn("接続が拒否されました", ocr_cap["ocr_text"])
        mock_ask_sel.assert_not_called()
        self.assertIn("-i", mock_run.call_args[0][0])
        self.assertFalse(os.path.exists(cap_paths[0]), "Transient OCR capture must be cleaned up")

        # Verify audit log: cancelled has confirmed=False, confirmed has capture_type='fullscreen', and OCR text is never logged
        with open(self.a.runtime.audit_log, "r", encoding="utf-8") as fh:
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
            esc = self.a.tools.execute_tool("capture_screen", {"mode": "window", "delay": 3, "ocr": True})
        self.assertTrue(esc.get("cancelled"))
        self.assertIn("-w", mock_esc.call_args[0][0])
        self.assertIn("-T", mock_esc.call_args[0][0])

        with patch("shutil.which", return_value="/usr/sbin/screencapture"), \
             patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="screencapture: could not create image from display")):
            self.a.session.active_lang = "zh"
            perm_zh = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
            self.a.session.active_lang = "en"
            perm_en = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
            self.a.session.active_lang = "ja"
            perm_ja = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "ocr": True})
        self.assertIn("录屏权限", perm_zh["error"])
        self.assertIn("Screen Recording permission", perm_en["error"])
        self.assertIn("画面収録権限", perm_ja["error"])
        self.a.session.active_lang = "en"

        outside = self.a.tools.execute_tool("capture_screen", {"mode": "fullscreen", "dst": "/etc/evil.png"})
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
            self.assertFalse(self.a.guards._is_chat_turn(query), f"Should route to tools: {query}")
            sel = self.a.guards._select_tools(query)
            self.assertIsNotNone(sel)
            names = {t["function"]["name"] for t in sel}
            self.assertIn(expected_tool, names, f"{expected_tool} missing for: {query}")

        # 2) Pack aliases map cleanly to 'system'
        for alias in ("window", "volume", "battery", "screenshot", "sleep"):
            res = self.a.tools.handlers._tool_load_tools({"pack": alias})
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack"], "system")
            self.assertIn("capture_screen", res["loaded_tools"])

        # 3) Fast-path for running apps & dark mode toggle across EN / ZH / JA
        with patch.object(self.a.tools, "execute_tool", return_value={"ok": True, "count": 2, "frontmost": "Safari", "apps": [{"name": "Safari", "frontmost": True}, {"name": "Finder", "frontmost": False}]}):
            self.assertIn("Safari", self.a.fast_path._try_fast_path("正在运行哪些软件"))
            self.assertIn("Safari", self.a.fast_path._try_fast_path("list running apps"))
            self.assertIn("Safari", self.a.fast_path._try_fast_path("起動中のアプリ"))

        with patch.object(self.a.tools, "execute_tool", return_value={"ok": True, "dark_mode": True}):
            self.assertIn("深色模式", self.a.fast_path._try_fast_path("切换深色模式"))
            self.assertIn("Dark Mode", self.a.fast_path._try_fast_path("toggle dark mode"))
            self.assertIn("ダークモード", self.a.fast_path._try_fast_path("ダークモード切替"))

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

        sys_tools = self.a.tools._merge_tool_names([], ["window_layout", "system_status", "capture_screen"])
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "capture screen and OCR"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c_cap", "function": {"name": "capture_screen", "arguments": {"mode": "selection", "ocr": True}}}]},
            {"role": "tool", "tool_call_id": "c_cap", "content": json.dumps({"ok": True, "mode": "selection", "engine": "apple_vision", "ocr_text": "TimeoutError: port 8080"})},
        ]

        oa = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="openai", base_url="https://api.deepseek.com/v1", model="deepseek-chat", api_key="sk-test")
        seen_oa = {}
        with patch.object(oa.llm, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_oa.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"choices": [{"message": {"role": "assistant", "content": "Port 8080 timed out."}}]}))[1]):
            r_oa = oa.llm._chat(msgs, tools=sys_tools)
        self.assertIn("8080", r_oa["message"]["content"])
        self.assertEqual([t["function"]["name"] for t in seen_oa["body"]["tools"]], ["window_layout", "system_status", "capture_screen"])

        cl = ag.Agent(self.tmpdir, profiles_file=os.path.join(self.tmpdir, "p.json"), backend="anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5", api_key="sk-ant")
        seen_cl = {}
        with patch.object(cl.llm, "_urlopen_api", side_effect=lambda req, timeout=180: (seen_cl.setdefault("body", json.loads(req.data.decode("utf-8"))), FakeResp({"content": [{"type": "text", "text": "Port 8080 timed out."}]}))[1]):
            r_cl = cl.llm._chat(msgs, tools=sys_tools)
        self.assertIn("8080", r_cl["message"]["content"])
        self.assertEqual([t["name"] for t in seen_cl["body"]["tools"]], ["window_layout", "system_status", "capture_screen"])
        self.assertEqual(seen_cl["body"]["messages"][-1]["content"][0]["type"], "tool_result")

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
        self.a.tools.handlers.caffeinate_state_file = st_file
        self.assertIsNone(self.a.tools.handlers._read_caffeinate_state())
        with open(st_file, "w", encoding="utf-8") as fh:
            fh.write("{corrupt json")
        self.assertIsNone(self.a.tools.handlers._read_caffeinate_state())
        with open(st_file, "w", encoding="utf-8") as fh:
            json.dump({"pid": 999991, "minutes": 10}, fh)
        with patch("os.kill", side_effect=ProcessLookupError):
            self.assertIsNone(self.a.tools.handlers._read_caffeinate_state())
        # Reused PID belonging to python3 must NOT receive SIGTERM!
        with patch("os.kill") as mock_kill, \
             patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="python3\n", stderr="")):
            stopped, _prev = self.a.tools.handlers._stop_managed_caffeinate()
        self.assertFalse(stopped)
        self.assertEqual(mock_kill.call_count, 1)  # only the liveness probe os.kill(pid, 0), never SIGTERM
        self.assertFalse(os.path.exists(st_file))
