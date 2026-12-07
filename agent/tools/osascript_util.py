"""Unified macOS AppleScript / JXA execution, escaping, trilingual TCC hints, and shared JS snippets.

All dynamic values passed to JXA are JSON-encoded into argv[0] (never interpolated into code).
"""

import json
import subprocess

from ..i18n import t

JXA_COMMON_HELPERS = r"""
function safeStr(v) { return (v === null || v === undefined) ? "" : String(v); }
"""

JXA_DATE_HELPERS = JXA_COMMON_HELPERS + r"""
function pad2(n) { return n < 10 ? "0" + n : "" + n; }
function fmtDate(d) {
  if (!d) return "";
  try {
    const dt = (d instanceof Date) ? d : new Date(d);
    if (isNaN(dt.getTime())) return "";
    return dt.getFullYear() + "-" + pad2(dt.getMonth() + 1) + "-" + pad2(dt.getDate())
      + " " + pad2(dt.getHours()) + ":" + pad2(dt.getMinutes());
  } catch (e) { return ""; }
}
function makeDate(parts) {
  if (!parts || parts.length < 3) return null;
  return new Date(parts[0], parts[1] - 1, parts[2], parts[3] || 0, parts[4] || 0, 0);
}
"""

JXA_PROCESS_HELPERS = JXA_COMMON_HELPERS + r"""
function findGuiProcess(se, target) {
  if (!target) {
    const fronts = se.applicationProcesses.whose({ frontmost: true })();
    return (fronts && fronts.length > 0) ? fronts[0] : null;
  }
  const procs = se.applicationProcesses.whose({ backgroundOnly: false })();
  const low = target.toLowerCase();
  for (let i = 0; i < procs.length; i++) {
    let n = "";
    try { n = safeStr(procs[i].name()); } catch (e) { continue; }
    if (n.toLowerCase() === low) return procs[i];
  }
  for (let i = 0; i < procs.length; i++) {
    let n = "";
    try { n = safeStr(procs[i].name()); } catch (e) { continue; }
    if (n.toLowerCase().indexOf(low) >= 0) return procs[i];
  }
  return null;
}
"""


def has_ascii_control_chars(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in (text or ""))


def escape_applescript_string(text):
    """Safely escape text for AppleScript double quotes (escapes \\, \", and ASCII control chars)."""
    out = []
    for ch in (text or ""):
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 32 or code == 127:
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    return "".join(out)


def classify_tcc_error(err, app_name="", lang="en"):
    """Map macOS Automation (-1743) and Accessibility (-25211/-1719) stderr strings to trilingual hints."""
    if not err:
        return ""
    low = err.lower()
    if "-25211" in err or "-1719" in err or "assistive" in low or "辅助功能" in err or "accessibility" in low or "アクセシビリティ" in err:
        return t("err_tcc_accessibility", lang)
    if "-1743" in err or "not authorized" in low or "未经授权" in err or "許可されていません" in err:
        return t("err_tcc_automation", lang, app=app_name or "macOS")
    return ""


def run_applescript(script, app_name="macOS", lang="en", timeout=10):
    """Execute an AppleScript snippet and return (stdout, error_message)."""
    try:
        proc = subprocess.run(["osascript", "-e", script], timeout=timeout, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        return None, f"连接 {app_name} 超时（请检查系统是否弹出自动化授权提示）"
    except Exception as exc:
        return None, f"调用 AppleScript 失败：{exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        tcc = classify_tcc_error(err, app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return None, f"{app_name} 执行失败：{err[:240]}"
    return proc.stdout, ""


def run_jxa(script, payload=None, app_name="macOS", lang="en", timeout=15):
    """Execute a static JXA script with JSON-encoded argv[0] and return (parsed_dict, error_message)."""
    cmd = ["osascript", "-l", "JavaScript", "-e", script]
    if payload is not None:
        cmd.extend(["--", json.dumps(payload, ensure_ascii=False)])
    try:
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        return None, f"连接 {app_name} 超时（请检查系统是否弹出自动化授权提示）"
    except Exception as exc:
        return None, f"调用 {app_name} 失败：{exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        tcc = classify_tcc_error(err, app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return None, f"{app_name} 执行失败：{err[:240]}"
    raw = (proc.stdout or "").strip()
    if not raw:
        return {}, ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, f"{app_name} 返回了非预期数据：{raw[:200]}"
    if isinstance(data, dict) and data.get("error"):
        tcc = classify_tcc_error(str(data["error"]), app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return data, ""
    return data, ""
