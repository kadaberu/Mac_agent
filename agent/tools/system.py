"""macOS application lifecycle control, window tiling, clipboard, and persistent memory."""

import datetime as _dt
import os
import re
import subprocess

from ..config import APP_ALIASES, BLOCKED_APPS, MAX_READ_CHARS, MEMORY_FILE
from .osascript_util import (
    JXA_PROCESS_HELPERS,
    escape_applescript_string,
    has_ascii_control_chars,
    register_jxa_script,
)

# Normalized screen fractions (x, y, width, height) relative to NSScreen.visibleFrame
_LAYOUT_FRACTIONS = {
    "left": (0.0, 0.0, 0.5, 1.0),
    "right": (0.5, 0.0, 0.5, 1.0),
    "top": (0.0, 0.0, 1.0, 0.5),
    "bottom": (0.0, 0.5, 1.0, 0.5),
    "maximize": (0.0, 0.0, 1.0, 1.0),
    "center": (0.15, 0.1, 0.7, 0.8),
    "top_left": (0.0, 0.0, 0.5, 0.5),
    "top_right": (0.5, 0.0, 0.5, 0.5),
    "bottom_left": (0.0, 0.5, 0.5, 0.5),
    "bottom_right": (0.5, 0.5, 0.5, 0.5),
    "left_third": (0.0, 0.0, 1.0 / 3.0, 1.0),
    "right_third": (2.0 / 3.0, 0.0, 1.0 / 3.0, 1.0),
    "left_two_thirds": (0.0, 0.0, 2.0 / 3.0, 1.0),
    "right_two_thirds": (1.0 / 3.0, 0.0, 2.0 / 3.0, 1.0),
}

_LAYOUT_ALIASES = {
    "left": "left", "left_half": "left", "左": "left", "左半屏": "left", "左侧": "left", "左半分": "left",
    "right": "right", "right_half": "right", "右": "right", "右半屏": "right", "右侧": "right", "右半分": "right",
    "top": "top", "top_half": "top", "上半屏": "top", "上半分": "top",
    "bottom": "bottom", "bottom_half": "bottom", "下半屏": "bottom", "下半分": "bottom",
    "maximize": "maximize", "max": "maximize", "full": "maximize", "fullscreen": "maximize",
    "全屏": "maximize", "最大化": "maximize", "铺满": "maximize", "フルスクリーン": "maximize", "全画面": "maximize",
    "center": "center", "centre": "center", "centered": "center", "居中": "center", "中央": "center",
    "top_left": "top_left", "左上": "top_left", "左上角": "top_left",
    "top_right": "top_right", "右上": "top_right", "右上角": "top_right",
    "bottom_left": "bottom_left", "左下": "bottom_left", "左下角": "bottom_left",
    "bottom_right": "bottom_right", "右下": "bottom_right", "右下角": "bottom_right",
    "left_third": "left_third", "左三分之一": "left_third", "左3分の1": "left_third",
    "right_third": "right_third", "右三分之一": "right_third", "右3分の1": "right_third",
    "left_two_thirds": "left_two_thirds", "左三分之二": "left_two_thirds", "左3分の2": "left_two_thirds",
    "right_two_thirds": "right_two_thirds", "右三分之二": "right_two_thirds", "右3分の2": "right_two_thirds",
    "info": "info", "status": "info", "信息": "info", "情報": "info",
}

_JXA_MANAGE_APPS = JXA_PROCESS_HELPERS + r"""
function run(argv) {
  const args = JSON.parse(argv[0]);
  const se = Application("System Events");
  const action = args.action;

  if (action === "list") {
    const procs = se.applicationProcesses.whose({ backgroundOnly: false });
    const names = procs.name();
    let bids = [], fronts = [], vis = [];
    try { bids = procs.bundleIdentifier(); } catch (e) { bids = []; }
    try { fronts = procs.frontmost(); } catch (e) { fronts = []; }
    try { vis = procs.visible(); } catch (e) { vis = []; }
    const apps = [];
    let frontApp = "";
    for (let i = 0; i < names.length; i++) {
      const n = safeStr(names[i]);
      const isFront = Boolean(fronts[i]);
      if (isFront) frontApp = n;
      apps.push({
        name: n,
        bundle_id: safeStr(bids[i]),
        frontmost: isFront,
        hidden: vis.length > i ? !Boolean(vis[i]) : false,
      });
    }
    apps.sort((a, b) => (a.frontmost === b.frontmost ? a.name.localeCompare(b.name) : (a.frontmost ? -1 : 1)));
    return JSON.stringify({ ok: true, count: apps.length, frontmost: frontApp, apps: apps });
  }

  if (action === "frontmost") {
    const p = findGuiProcess(se, "");
    if (!p) return JSON.stringify({ error: "Could not determine the frontmost app" });
    const name = safeStr(p.name());
    let bid = "", winTitle = "";
    try { bid = safeStr(p.bundleIdentifier()); } catch (e) {}
    try {
      const wins = p.windows();
      if (wins.length > 0) winTitle = safeStr(wins[0].name());
    } catch (e) {}
    return JSON.stringify({ ok: true, name: name, bundle_id: bid, window_title: winTitle });
  }

  if (action === "activate") {
    const target = safeStr(args.name).trim();
    const proc = findGuiProcess(se, target);
    const resolved = proc ? safeStr(proc.name()) : target;
    try {
      Application(resolved).activate();
    } catch (e) {
      if (proc) {
        proc.frontmost = true;
      } else {
        return JSON.stringify({ error: "Failed to switch to app (may not be installed or running): " + target });
      }
    }
    return JSON.stringify({ ok: true, name: resolved });
  }

  if (action === "hide" || action === "show") {
    const target = safeStr(args.name).trim();
    const proc = findGuiProcess(se, target);
    if (!proc) return JSON.stringify({ error: "App is not currently running: " + target });
    const resolved = safeStr(proc.name());
    proc.visible = (action === "show");
    return JSON.stringify({ ok: true, name: resolved, hidden: action === "hide" });
  }

  return JSON.stringify({ error: "Unsupported app action: " + action });
}
"""

_JXA_WINDOW_LAYOUT = "ObjC.import('AppKit');\n" + JXA_PROCESS_HELPERS + r"""
function getVisibleScreen() {
  const screens = $.NSScreen.screens;
  const primary = screens.objectAtIndex(0);
  const main = $.NSScreen.mainScreen || primary;
  const pf = primary.frame;
  const vf = main.visibleFrame;
  return {
    x: Math.round(vf.origin.x),
    y: Math.round(pf.size.height - (vf.origin.y + vf.size.height)),
    width: Math.round(vf.size.width),
    height: Math.round(vf.size.height),
  };
}

function run(argv) {
  const args = JSON.parse(argv[0]);
  const se = Application("System Events");
  const screen = getVisibleScreen();
  const proc = findGuiProcess(se, safeStr(args.app).trim());
  if (!proc) {
    return JSON.stringify({ error: args.app ? ("Running app not found: " + args.app) : "Could not determine the frontmost app" });
  }
  const appName = safeStr(proc.name());
  if (args.layout !== "info") {
    try { Application(appName).activate(); } catch (e) {}
  }
  let wins = [];
  try { wins = proc.windows(); } catch (e) {
    return JSON.stringify({ error: "Could not read windows (Accessibility permission may be required): " + e.message });
  }
  if (!wins || wins.length === 0) {
    return JSON.stringify({ error: appName + " has no resizable window open" });
  }
  const win = wins[0];
  let winTitle = "";
  try { winTitle = safeStr(win.name()); } catch (e) {}

  if (args.layout === "info") {
    const pos = win.position();
    const sz = win.size();
    return JSON.stringify({
      ok: true,
      app: appName,
      window_title: winTitle,
      window: { x: pos[0], y: pos[1], width: sz[0], height: sz[1] },
      screen: screen,
    });
  }

  const frac = args.fractions;
  const tx = Math.round(screen.x + frac[0] * screen.width);
  const ty = Math.round(screen.y + frac[1] * screen.height);
  const tw = Math.round(frac[2] * screen.width);
  const th = Math.round(frac[3] * screen.height);
  win.position = [tx, ty];
  win.size = [tw, th];
  try { win.position = [tx, ty]; } catch (e) {}
  return JSON.stringify({
    ok: true,
    app: appName,
    window_title: winTitle,
    layout: args.layout,
    bounds: { x: tx, y: ty, width: tw, height: th },
    screen: screen,
  });
}
"""

register_jxa_script("manage_apps", _JXA_MANAGE_APPS)
register_jxa_script("window_layout", _JXA_WINDOW_LAYOUT)


def _normalize_layout(raw):
    key = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower())
    return _LAYOUT_ALIASES.get(key, "")


def _compute_window_rect(layout, vis_x, vis_y, vis_w, vis_h):
    """Pure-Python screen rectangle calculation from normalized layout fractions."""
    norm = _normalize_layout(layout)
    if norm not in _LAYOUT_FRACTIONS:
        raise ValueError(f"Unsupported window layout: {layout}")
    rx, ry, rw, rh = _LAYOUT_FRACTIONS[norm]
    return {
        "layout": norm,
        "x": round(vis_x + rx * vis_w),
        "y": round(vis_y + ry * vis_h),
        "width": round(rw * vis_w),
        "height": round(rh * vis_h),
    }


class SystemToolsMixin:
    # ---- Memory & Clipboard ----

    @staticmethod
    def _load_memory():
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as fh:
                content = fh.read().strip()
            return content if len(content) <= 3000 else content[:3000] + "\n(memory truncated)"
        except FileNotFoundError:
            return ""
        except Exception:
            return ""

    def _tool_clipboard(self, args):
        action = (args.get("action") or "read").strip().lower()
        if action == "read":
            try:
                proc = subprocess.run(["pbpaste"], timeout=10, capture_output=True, text=True)
                content = proc.stdout or ""
            except Exception as exc:
                return {"error": f"Failed to read clipboard: {exc}"}
            return {
                "content": content[:MAX_READ_CHARS],
                "truncated": len(content) > MAX_READ_CHARS,
            }
        if action == "write":
            text = args.get("text", "")
            if not isinstance(text, str):
                return {"error": "text must be a string"}
            try:
                subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=10, check=True)
            except Exception as exc:
                return {"error": f"Failed to write clipboard: {exc}"}
            result = {"ok": True, "action": "Copied text to clipboard"}
            self.context.workspace._audit("clipboard", args, result, True)
            return result
        return {"error": f"Unsupported clipboard action: {action} (expected read / write)"}

    def _tool_remember(self, args):
        text = (args.get("content") or "").strip()
        if not text:
            return {"error": "Memory content cannot be empty"}
        if len(text) > 2000:
            return {"error": "Memory entry too long (max 2000 chars)"}
        try:
            os.makedirs(os.path.dirname(MEMORY_FILE), exist_ok=True)
            with open(MEMORY_FILE, "a", encoding="utf-8") as fh:
                fh.write(f"- {_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}: {text}\n")
        except Exception as exc:
            return {"error": f"Failed to save memory: {exc}"}
        self.context.runtime.memory = self._load_memory()
        result = {"ok": True, "action": "Saved to long-term memory"}
        self.context.workspace._audit("remember", args, result, True)
        return result

    # ---- Unified Application Lifecycle Control ----

    @staticmethod
    def _resolve_app_alias(name):
        cleaned = (name or "").strip()
        alias_key = cleaned.lower().replace(" ", "")
        return APP_ALIASES.get(alias_key) or APP_ALIASES.get(cleaned.lower()) or cleaned

    @staticmethod
    def _find_app(name):
        """Search /Applications, ~/Applications, and /System/Applications for matching .app bundles."""
        name = name.rstrip("/")
        if name.lower().endswith(".app"):
            name = name[:-4]
        candidates = []
        lower_name = name.lower()
        for base in ("/Applications", os.path.expanduser("~/Applications"), "/System/Applications"):
            if not os.path.isdir(base):
                continue
            try:
                entries = sorted(os.listdir(base))
            except OSError:
                continue
            for entry in entries:
                if not entry.lower().endswith(".app"):
                    continue
                base_name = entry[:-4]
                base_lower = base_name.lower()
                if base_lower == lower_name:
                    candidates.insert(0, os.path.join(base, entry))
                elif base_lower.startswith(lower_name):
                    candidates.append(os.path.join(base, entry))
                elif len(lower_name) >= 3 and any(
                    token.startswith(lower_name) for token in base_lower.split()
                ):
                    candidates.append(os.path.join(base, entry))
        return candidates

    def _open_app_impl(self, args):
        name = self._resolve_app_alias(args.get("name") or "")
        if not name:
            return {"error": "Application name cannot be empty"}
        if has_ascii_control_chars(name):
            return {"error": "Application name contains invalid control characters"}

        raw_paths = []
        if args.get("path"):
            raw_paths.append(args.get("path"))
        extra_paths = args.get("paths") or []
        if isinstance(extra_paths, str):
            raw_paths.append(extra_paths)
        elif isinstance(extra_paths, list):
            raw_paths.extend(extra_paths)
        resolved_files = [self.context.workspace._resolve(p, must_exist=True) for p in raw_paths if isinstance(p, str) and p.strip()]
        disp_files = [self.context.workspace._display(p) for p in resolved_files]

        target = None
        if name.lower().endswith(".app") or "/" in name:
            target = self.context.workspace._resolve(name, must_exist=True) if "/" in name else None
            if target is None:
                target = name
            if not os.path.isdir(target):
                return {"error": f"Application not found: {name}"}
        try:
            if target is None:
                cmd = ["open", "-a", name] + resolved_files
                proc = subprocess.run(cmd, timeout=15, capture_output=True, text=True)
                if proc.returncode == 0:
                    if resolved_files:
                        result = {
                            "ok": True,
                            "app": name,
                            "paths": disp_files,
                            "action": f"Opened {', '.join(disp_files[:3])} in {name}",
                        }
                    else:
                        result = {"ok": True, "action": f"Opened {name}"}
                    self.context.workspace._audit("app_control", args, result, True)
                    return result
            candidates = [target] if target else self._find_app(name)
            if not candidates:
                return {"error": f"Application not found: {name}"}
            last_err = ""
            for candidate in candidates:
                cmd = (["open", "-a", candidate] + resolved_files) if resolved_files else ["open", candidate]
                proc = subprocess.run(cmd, timeout=15, capture_output=True, text=True)
                if proc.returncode == 0:
                    app_label = os.path.basename(candidate)
                    if app_label.lower().endswith(".app"):
                        app_label = app_label[:-4]
                    if resolved_files:
                        result = {
                            "ok": True,
                            "app": app_label,
                            "paths": disp_files,
                            "action": f"Opened {', '.join(disp_files[:3])} in {app_label}",
                        }
                    else:
                        result = {"ok": True, "action": f"Opened {app_label}"}
                    self.context.workspace._audit("app_control", args, result, True)
                    return result
                last_err = (proc.stderr or "").strip()[:200]
            return {"error": f"Failed to open {os.path.basename(candidates[0])}: {last_err}"}
        except Exception as exc:
            return {"error": f"Failed to open application: {exc}"}

    def _close_app_impl(self, args):
        name = self._resolve_app_alias(args.get("name") or "")
        if not name:
            return {"error": "Application name cannot be empty"}
        if has_ascii_control_chars(name):
            return {"error": "Application name contains invalid control characters"}
        check = name[:-4].lower() if name.lower().endswith(".app") else name.lower()
        if check in BLOCKED_APPS:
            return {"error": f"Blocked for safety: refusing to quit critical system app {name}"}
        escaped_name = escape_applescript_string(name)
        script = (
            f'tell application "{escaped_name}"\n'
            '    if it is running then\n'
            '        quit\n'
            '        return "closed"\n'
            '    else\n'
            '        error "app_not_running"\n'
            '    end if\n'
            'end tell'
        )
        quit_proc = None
        try:
            quit_proc = subprocess.run(
                ["osascript", "-e", script],
                timeout=15, capture_output=True, text=True,
            )
            if quit_proc.returncode == 0 and "closed" in (quit_proc.stdout or ""):
                result = {"ok": True, "action": f"Closed {name}"}
                self.context.workspace._audit("app_control", args, result, True)
                return result
        except Exception:
            pass
        try:
            proc = subprocess.run(["killall", name], timeout=10, capture_output=True, text=True)
        except Exception as exc:
            return {"error": f"Failed to close application: {exc}"}
        if proc.returncode == 0:
            result = {"ok": True, "action": f"Closed {name}"}
            self.context.workspace._audit("app_control", args, result, True)
            return result
        if quit_proc is not None and "app_not_running" in (quit_proc.stderr or ""):
            return {"error": f"{name} is not running"}
        return {"error": f"Failed to close {name} (app may not be running, or Terminal lacks Automation permission)"}

    def _tool_app_control(self, args):
        action = (args.get("action") or "list").strip().lower()
        if action == "open":
            return self._open_app_impl(args)
        if action in ("close", "quit"):
            return self._close_app_impl(args)
        if action in ("list", "frontmost"):
            data, err = self._run_mac_jxa("System Events", _JXA_MANAGE_APPS, {"action": action})
            return {"error": err} if err else data
        if action in ("activate", "focus", "switch", "hide", "show"):
            norm_action = "activate" if action in ("activate", "focus", "switch") else action
            raw_name = (args.get("name") or "").strip()
            if not raw_name:
                return {"error": "Application name is required"}
            name = self._resolve_app_alias(raw_name)
            if has_ascii_control_chars(name):
                return {"error": "Application name contains invalid control characters"}
            check = name[:-4].lower() if name.lower().endswith(".app") else name.lower()
            if norm_action == "hide" and check in (BLOCKED_APPS - {"finder"}):
                return {"error": f"Blocked for safety: refusing to hide critical system process {name}"}
            data, err = self._run_mac_jxa("System Events", _JXA_MANAGE_APPS, {"action": norm_action, "name": name})
            if err:
                return {"error": err}
            verb = {"activate": "Activated", "hide": "Hidden", "show": "Shown"}[norm_action]
            data["action"] = f"{verb}: {data.get('name') or name}"
            self.context.workspace._audit("app_control", args, data, True)
            return data
        return {"error": f"Unsupported app action: {action} (expected open / close / list / frontmost / activate / hide / show)"}

    # ---- Window Layout Arrangement ----

    def _tool_window_layout(self, args):
        raw_layout = (args.get("layout") or args.get("action") or "").strip()
        layout = _normalize_layout(raw_layout)
        if not layout:
            supported = ", ".join(sorted(_LAYOUT_FRACTIONS))
            return {"error": f"Unsupported window layout: {raw_layout or '(empty)'} (options: {supported} / info)"}

        raw_app = (args.get("app") or args.get("name") or "").strip()
        app_name = self._resolve_app_alias(raw_app) if raw_app else ""
        if app_name and has_ascii_control_chars(app_name):
            return {"error": "Application name contains invalid control characters"}

        payload = {"layout": layout, "app": app_name}
        if layout != "info":
            payload["fractions"] = list(_LAYOUT_FRACTIONS[layout])

        data, err = self._run_mac_jxa("System Events", _JXA_WINDOW_LAYOUT, payload)
        if err:
            return {"error": err}
        if layout != "info":
            data["action"] = f"Arranged {data.get('app') or app_name or 'frontmost window'} to {layout}"
            self.context.workspace._audit("window_layout", args, data, True)
        return data
