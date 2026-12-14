#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only native macOS integration & TCC permission self-check for Mac Agent.

Usage:
  python3 verify_apple.py                  # auto-detects TTY (runs selection capture interactively)
  python3 verify_apple.py --lang zh        # force zh / en / ja guidance
  python3 verify_apple.py --skip-screenshot  # non-interactive quick check (no mouse prompt)
"""

import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent as ag  # noqa: E402
from agent.i18n import normalize_lang, t  # noqa: E402
from agent.tools.osascript_util import JXA_SCRIPTS, classify_tcc_error, verify_jxa_syntax_jsc  # noqa: E402


def _format_tcc_hint(err, app_name, lang):
    if not err:
        return ""
    # Already a localized TCC message from agent.i18n
    for marker in ("System Settings ->", "系统设置 →", "システム設定 →"):
        if marker in err:
            return err
    classified = classify_tcc_error(err, app_name=app_name, lang=lang)
    if classified:
        return classified
    if app_name == "ScreenCapture" and ("permission" in err.lower() or "could not create" in err.lower()):
        return t("err_tcc_screen", lang)
    return ""


def _report(idx, label, app_name, res, summary_fn, lang):
    print(f"\n[{idx}] {label}")
    if isinstance(res, dict) and res.get("cancelled"):
        print(f"    [SKIP] {res.get('error') or 'Cancelled by user'}")
        return "skip"
    if not isinstance(res, dict) or res.get("error"):
        err = (res or {}).get("error", "Unknown error") if isinstance(res, dict) else str(res)
        hint = _format_tcc_hint(err, app_name, lang)
        print(f"    [FAIL] {err}")
        if hint and hint != err:
            print(f"    [TCC ] {hint}")
        return "fail"
    print(f"    [ OK ] {summary_fn(res)}")
    return "ok"


def run_checks(lang="zh", run_screenshot=True):
    a = ag.Agent(os.getcwd(), lang=lang)
    a.session.active_lang = lang
    counts = {"ok": 0, "fail": 0, "skip": 0}

    def record(status):
        counts[status] = counts.get(status, 0) + 1

    # 0. Embedded JXA script compile-only check (JavaScriptCore, zero side effects)
    jxa_bad = []
    for sname, ssrc in sorted(JXA_SCRIPTS.items()):
        ok_js, err_js = verify_jxa_syntax_jsc(ssrc)
        if not ok_js:
            jxa_bad.append(f"{sname}: {err_js}")
    jxa_res = {"ok": True, "count": len(JXA_SCRIPTS)} if not jxa_bad else {"error": "; ".join(jxa_bad)}
    record(_report(
        0, "Embedded JXA scripts JavaScriptCore syntax check (read-only)", "osascript", jxa_res,
        lambda r: f"all {r['count']} registered JXA scripts compiled cleanly",
        lang,
    ))

    # 1. Finder selection
    res = a.tools.execute_tool("finder", {"action": "selection"})
    record(_report(
        1, "Finder selection (read-only)", "Finder", res,
        lambda r: f"selected={r.get('count', 0)}, folder={r.get('current_folder') or '(none)'}",
        lang,
    ))

    # 2. Apple Notes list + read (read-only)
    res_notes = a.tools.execute_tool("apple_notes", {"action": "list", "limit": 3})
    def _notes_summary(r):
        notes = r.get("notes") or []
        read_note = ""
        for n in notes:
            if not n.get("locked") and n.get("id"):
                rd = a.tools.execute_tool("apple_notes", {"action": "read", "note_id": n["id"]})
                if rd.get("ok"):
                    read_note = f", read('{n.get('title', '')[:24]}')={len(rd.get('content') or '')} chars"
                break
        return f"total={r.get('total', len(notes))}, listed={len(notes)}{read_note}"

    record(_report(2, "Apple Notes list & read (read-only)", "Notes", res_notes, _notes_summary, lang))

    # 3. Apple Reminders lists
    res_rem = a.tools.execute_tool("apple_reminders", {"action": "lists"})
    record(_report(
        3, "Apple Reminders lists (read-only)", "Reminders", res_rem,
        lambda r: f"lists={r.get('count', 0)} ({', '.join(x['name'] for x in (r.get('lists') or [])[:5])})",
        lang,
    ))

    # 4. Apple Calendar today's events
    res_cal = a.tools.execute_tool("apple_calendar", {"action": "events", "days": 1})
    record(_report(
        4, "Apple Calendar today's events (read-only)", "Calendar", res_cal,
        lambda r: f"events={r.get('count', 0)} ({r.get('range_start', '')} ~ {r.get('range_end', '')})",
        lang,
    ))

    # 5. Apple Shortcuts list
    res_sc = a.tools.execute_tool("apple_shortcuts", {"action": "list"})
    record(_report(
        5, "Apple Shortcuts list (read-only)", "Shortcuts", res_sc,
        lambda r: f"shortcuts={r.get('count', 0)} ({', '.join((r.get('shortcuts') or [])[:5])})",
        lang,
    ))

    # 6. Window Layout info + frontmost app (Accessibility check)
    res_win = a.tools.execute_tool("window_layout", {"layout": "info"})
    record(_report(
        6, "Window layout info / Accessibility (read-only)", "System Events", res_win,
        lambda r: (
            f"app={r.get('app')}, win={r.get('window')}, screen={r.get('screen')}"
        ),
        lang,
    ))

    # 7. System volume + dark mode + hardware status (read-only)
    res_vol = a.tools.execute_tool("mac_system_control", {"action": "get_volume"})
    res_dm = a.tools.execute_tool("mac_system_control", {"action": "dark_mode", "mode": "status"})
    res_st = a.tools.execute_tool("system_status", {"section": "all"})
    if res_vol.get("error"):
        record(_report(7, "System volume & status (read-only)", "System Events", res_vol, lambda r: "", lang))
    else:
        batt = (res_st.get("battery") or {})
        disk = (res_st.get("disk") or {})
        mem = (res_st.get("memory") or {})
        summary_res = {
            "ok": True,
            "volume": res_vol.get("volume"),
            "muted": res_vol.get("muted"),
            "theme": res_dm.get("theme", "unknown"),
            "battery": batt.get("percent") if batt.get("present") else batt.get("power_source"),
            "disk_free_gb": disk.get("free_gb"),
            "mem_used_gb": mem.get("used_gb"),
            "mem_total_gb": mem.get("total_gb"),
        }
        record(_report(
            7, "System volume, theme & hardware status (read-only)", "System Events", summary_res,
            lambda r: (
                f"volume={r['volume']}% (muted={r['muted']}), theme={r['theme']}, "
                f"battery={r['battery']}, disk_free={r['disk_free_gb']}GB, "
                f"mem={r['mem_used_gb']}/{r['mem_total_gb']}GB"
            ),
            lang,
        ))

    # 8. Native screencapture (selection mode, save=False -> temp file auto-deleted, zero side effects)
    print("\n[8] Native screencapture (selection mode, temp-only)")
    exe = shutil.which("screencapture") or ("/usr/sbin/screencapture" if os.path.exists("/usr/sbin/screencapture") else "")
    if not exe:
        print("    [FAIL] /usr/sbin/screencapture not found")
        record("fail")
    elif not run_screenshot:
        print(f"    [SKIP] Binary ready ({exe}); run interactively without --skip-screenshot to test selection capture")
        record("skip")
    else:
        print("    -> Drag a screen region to test selection capture (or press Esc to skip)...")
        res_cap = a.tools.execute_tool("capture_screen", {"mode": "selection", "save": False, "ocr": False})
        if res_cap.get("cancelled"):
            print("    [SKIP] Selection capture cancelled (Esc)")
            record("skip")
        elif res_cap.get("error"):
            hint = _format_tcc_hint(res_cap["error"], "ScreenCapture", lang)
            print(f"    [FAIL] {res_cap['error']}")
            if hint and hint != res_cap["error"]:
                print(f"    [TCC ] {hint}")
            record("fail")
        else:
            print("    [ OK ] Selection capture succeeded and temp image was cleaned up")
            record("ok")

    print(f"\nSummary: {counts['ok']} OK, {counts['fail']} FAIL, {counts['skip']} SKIP")
    return 0 if counts["fail"] == 0 else 1


def main():
    parser = argparse.ArgumentParser(description="Read-only macOS native integration self-check for Mac Agent")
    parser.add_argument("--lang", default="zh", help="TCC guidance language: en / zh / ja (default: zh)")
    parser.add_argument("--skip-screenshot", action="store_true", help="Skip interactive selection screenshot prompt")
    args = parser.parse_args()
    lang = normalize_lang(args.lang, default="zh")
    if lang == "auto":
        lang = "zh"
    interactive_cap = (not args.skip_screenshot) and sys.stdin.isatty()
    raise SystemExit(run_checks(lang=lang, run_screenshot=interactive_cap))


if __name__ == "__main__":
    main()
