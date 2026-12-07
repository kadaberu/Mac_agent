"""Unified macOS AppleScript / JXA execution, escaping, trilingual TCC hints, and shared JS snippets.

All dynamic values passed to JXA are JSON-encoded into argv[0] (never interpolated into code).
"""

import hashlib
import json
import re
import subprocess
import threading

from ..i18n import t

# Central indexed registry of embedded JXA scripts (populated via register_jxa_script)
JXA_SCRIPTS = {}
_JXA_LOCK = threading.Lock()
_VERIFIED_JXA_HASHES = set()
_JXA_RUN_RE = re.compile(r"\bfunction\s+run\s*\(")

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
    """Safely escape text for AppleScript double quotes using valid AppleScript escapes & character id."""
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
            # AppleScript does not support \xNN escapes; concatenate valid `character id N`
            out.append(f'" & (character id {code}) & "')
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
        return None, f"Timed out connecting to {app_name} (check if macOS popped up an Automation permission prompt)"
    except Exception as exc:
        return None, f"Failed to run AppleScript: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        tcc = classify_tcc_error(err, app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return None, f"{app_name} execution failed: {err[:240]}"
    return proc.stdout, ""


def register_jxa_script(name, source):
    """Register an embedded JXA script in the central JXA_SCRIPTS index and return it."""
    with _JXA_LOCK:
        JXA_SCRIPTS[name] = source
    return source


def check_jxa_syntax(script):
    """Fast pure-Python structural sanity check for JXA scripts (non-empty, defines run(), balanced delimiters)."""
    if not isinstance(script, str) or not script.strip():
        return False, "JXA script is empty"
    if not _JXA_RUN_RE.search(script):
        return False, "JXA script is missing function run(...) entry point"
    stack = []
    pairs = {"{": "}", "(": ")", "[": "]"}
    closers = {"}", ")", "]"}
    in_str = None
    in_line_comment = False
    in_block_comment = False
    escaped = False
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in closers:
            if not stack or stack[-1] != ch:
                return False, f"JXA syntax mismatch: unexpected '{ch}'"
            stack.pop()
        i += 1
    if in_str:
        return False, f"JXA syntax error: unclosed string ({in_str})"
    if stack:
        return False, f"JXA syntax error: unclosed delimiter (expected {stack[-1]})"
    return True, ""


def verify_jxa_syntax_jsc(script, timeout=8):
    """Compile-only JXA syntax check against macOS JavaScriptCore (never executes run())."""
    ok, err = check_jxa_syntax(script)
    if not ok:
        return False, err
    checker = 'function run(a){ new Function(a[0]); return "OK"; }'
    try:
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", checker, "--", script],
            timeout=timeout, capture_output=True, text=True,
        )
    except Exception as exc:
        return False, f"JavaScriptCore check invocation failed: {exc}"
    if proc.returncode != 0 or proc.stdout.strip() != "OK":
        return False, (proc.stderr or proc.stdout or "syntax error").strip()[:200]
    return True, ""


def run_jxa(script, payload=None, app_name="macOS", lang="en", timeout=15):
    """Execute a static JXA script with JSON-encoded argv[0] and first-call syntax sanity check."""
    digest = hashlib.sha256((script or "").encode("utf-8", errors="replace")).hexdigest()
    with _JXA_LOCK:
        verified = digest in _VERIFIED_JXA_HASHES
    if not verified:
        ok, syn_err = check_jxa_syntax(script)
        if not ok:
            return None, f"{app_name} script sanity check failed: {syn_err}"
        with _JXA_LOCK:
            _VERIFIED_JXA_HASHES.add(digest)
    cmd = ["osascript", "-l", "JavaScript", "-e", script]
    if payload is not None:
        cmd.extend(["--", json.dumps(payload, ensure_ascii=False)])
    try:
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        return None, f"Timed out connecting to {app_name} (check if macOS popped up an Automation permission prompt)"
    except Exception as exc:
        return None, f"Failed to invoke {app_name}: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        tcc = classify_tcc_error(err, app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return None, f"{app_name} execution failed: {err[:240]}"
    raw = (proc.stdout or "").strip()
    if not raw:
        return {}, ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, f"{app_name} returned unexpected output: {raw[:200]}"
    if isinstance(data, dict) and data.get("error"):
        tcc = classify_tcc_error(str(data["error"]), app_name=app_name, lang=lang)
        if tcc:
            return None, tcc
        return data, ""
    return data, ""
