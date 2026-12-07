"""macOS deep app/window control, system toggles & hardware status, and native screencapture + Vision OCR.

All dynamic values sent to osascript (JXA) are passed as a JSON argv payload
(never interpolated into script source), keeping zero third-party dependencies.
"""

import datetime as _dt
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile

from ..config import BLOCKED_APPS, MAX_READ_CHARS
from ..i18n import t
from .browser import has_ascii_control_chars
from .macos_native import native_vision_ocr

_CAFFEINATE_STATE_DEFAULT = os.path.expanduser("~/.local-file-agent/caffeinate.json")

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

_JXA_MANAGE_APPS = r"""
function safeStr(v) { return (v === null || v === undefined) ? "" : String(v); }
function findProc(se, target) {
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
    const fronts = se.applicationProcesses.whose({ frontmost: true })();
    if (!fronts || fronts.length === 0) {
      return JSON.stringify({ error: "无法获取当前前台应用" });
    }
    const p = fronts[0];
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
    let proc = findProc(se, target);
    const resolved = proc ? safeStr(proc.name()) : target;
    try {
      Application(resolved).activate();
    } catch (e) {
      if (proc) {
        proc.frontmost = true;
      } else {
        return JSON.stringify({ error: "切换应用失败（可能未安装或未运行）：" + target });
      }
    }
    return JSON.stringify({ ok: true, name: resolved });
  }

  if (action === "hide" || action === "show") {
    const target = safeStr(args.name).trim();
    const proc = findProc(se, target);
    if (!proc) {
      return JSON.stringify({ error: "应用当前未运行：" + target });
    }
    const resolved = safeStr(proc.name());
    proc.visible = (action === "show");
    return JSON.stringify({ ok: true, name: resolved, hidden: action === "hide" });
  }

  return JSON.stringify({ error: "不支持的应用操作：" + action });
}
"""

_JXA_WINDOW_LAYOUT = r"""
ObjC.import("AppKit");
function safeStr(v) { return (v === null || v === undefined) ? "" : String(v); }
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
function resolveProcess(se, target) {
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

function run(argv) {
  const args = JSON.parse(argv[0]);
  const se = Application("System Events");
  const screen = getVisibleScreen();
  const proc = resolveProcess(se, safeStr(args.app).trim());
  if (!proc) {
    return JSON.stringify({ error: args.app ? ("找不到运行中的应用：" + args.app) : "无法获取当前前台应用" });
  }
  const appName = safeStr(proc.name());
  if (args.layout !== "info") {
    try { Application(appName).activate(); } catch (e) {}
  }
  let wins = [];
  try { wins = proc.windows(); } catch (e) {
    return JSON.stringify({ error: "无法读取窗口（可能需要辅助功能权限）：" + e.message });
  }
  if (!wins || wins.length === 0) {
    return JSON.stringify({ error: appName + " 当前没有可排布的窗口" });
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
  // 二次对齐 position，避免部分应用按比例缩放后偏移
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

_JXA_SYSTEM_CONTROL = r"""
function run(argv) {
  const args = JSON.parse(argv[0]);
  const app = Application.currentApplication();
  app.includeStandardAdditions = true;
  const action = args.action;

  if (action === "get_volume") {
    const vs = app.getVolumeSettings();
    return JSON.stringify({ ok: true, volume: Number(vs.outputVolume), muted: Boolean(vs.outputMuted) });
  }

  if (action === "set_volume") {
    const lvl = Math.max(0, Math.min(100, Math.round(Number(args.volume))));
    app.setVolume(null, { outputVolume: lvl, outputMuted: false });
    return JSON.stringify({ ok: true, volume: lvl, muted: false });
  }

  if (action === "mute" || action === "unmute" || action === "toggle_mute") {
    const cur = app.getVolumeSettings();
    const nextMuted = action === "toggle_mute" ? !Boolean(cur.outputMuted) : (action === "mute");
    app.setVolume(null, { outputMuted: nextMuted });
    return JSON.stringify({ ok: true, volume: Number(cur.outputVolume), muted: nextMuted });
  }

  if (action === "dark_mode") {
    const se = Application("System Events");
    const ap = se.appearancePreferences;
    const mode = args.mode || "toggle";
    if (mode === "status") {
      const isDark = Boolean(ap.darkMode());
      return JSON.stringify({ ok: true, dark_mode: isDark, theme: isDark ? "dark" : "light" });
    }
    const target = mode === "toggle" ? !Boolean(ap.darkMode()) : (mode === "dark");
    ap.darkMode = target;
    return JSON.stringify({ ok: true, dark_mode: target, theme: target ? "dark" : "light" });
  }

  if (action === "notify") {
    const opts = { withTitle: args.title || "Mac Agent" };
    if (args.subtitle) opts.subtitle = args.subtitle;
    if (args.sound) opts.soundName = args.sound;
    app.displayNotification(args.message || "", opts);
    return JSON.stringify({ ok: true, title: opts.withTitle, message: args.message || "" });
  }

  return JSON.stringify({ error: "不支持的系统控制操作：" + action });
}
"""


def _normalize_layout(raw):
    key = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower())
    return _LAYOUT_ALIASES.get(key, "")


def _compute_window_rect(layout, vis_x, vis_y, vis_w, vis_h):
    """Pure-Python screen rectangle calculation from normalized layout fractions."""
    norm = _normalize_layout(layout)
    if norm not in _LAYOUT_FRACTIONS:
        raise ValueError(f"不支持的窗口排布：{layout}")
    rx, ry, rw, rh = _LAYOUT_FRACTIONS[norm]
    return {
        "layout": norm,
        "x": round(vis_x + rx * vis_w),
        "y": round(vis_y + ry * vis_h),
        "width": round(rw * vis_w),
        "height": round(rh * vis_h),
    }


def _parse_pmset_battery(raw):
    """Parse `pmset -g batt` stdout into structured battery/power dictionary."""
    text = (raw or "").strip()
    if not text:
        return {"present": False, "power_source": "unknown"}
    src_m = re.search(r"drawing from '([^']+)'", text, re.I)
    power_source = src_m.group(1) if src_m else "unknown"
    pct_m = re.search(r"(\d{1,3})%\s*;\s*([^;\n]+)(?:;\s*([^\n]+))?", text)
    if not pct_m:
        return {"present": False, "power_source": power_source}
    percent = int(pct_m.group(1))
    state = pct_m.group(2).strip()
    rem = (pct_m.group(3) or "").strip()
    rem = re.sub(r"\s*present:\s*(?:true|false).*$", "", rem, flags=re.I).strip()
    return {
        "present": True,
        "power_source": power_source,
        "percent": percent,
        "state": state,
        "remaining": rem,
    }


def _parse_vm_stat_memory(vm_raw, total_bytes):
    """Parse `vm_stat` + `hw.memsize` into macOS Activity Monitor-aligned GB stats."""
    total_gb = round(total_bytes / (1024 ** 3), 2) if total_bytes else 0.0
    ps_m = re.search(r"page size of\s+(\d+)\s+bytes", vm_raw or "", re.I)
    page_size = int(ps_m.group(1)) if ps_m else 4096
    counts = {}
    for line in (vm_raw or "").splitlines():
        m = re.match(r'^"?([^":]+)"?\s*:\s*(\d+)\.', line.strip())
        if m:
            counts[m.group(1).strip().lower()] = int(m.group(2))
    active = counts.get("pages active", 0)
    wired = counts.get("pages wired down", 0)
    compressed = counts.get("pages occupied by compressor", 0)
    used_bytes = (active + wired + compressed) * page_size
    used_gb = round(used_bytes / (1024 ** 3), 2)
    avail_gb = round(max(0.0, total_gb - used_gb), 2) if total_gb else 0.0
    used_pct = round((used_gb / total_gb) * 100, 1) if total_gb else 0.0
    return {
        "total_gb": total_gb,
        "used_gb": used_gb,
        "available_gb": avail_gb,
        "used_percent": used_pct,
        "page_size": page_size,
    }


def _parse_cpu_usage(top_raw="", ps_raw="", cores=None, load_avg=None, brand=""):
    """Parse CPU usage from `top -l 1 -n 0` (preferred) or `ps -A -o %cpu` fallback."""
    info = {
        "brand": (brand or "").strip(),
        "cores": cores or os.cpu_count() or 1,
    }
    if load_avg:
        info["load_avg_1m_5m_15m"] = [round(v, 2) for v in load_avg]
    m = re.search(
        r"CPU usage:\s*([\d.]+)%\s*user,\s*([\d.]+)%\s*sys,\s*([\d.]+)%\s*idle",
        top_raw or "",
        re.I,
    )
    if m:
        user_p, sys_p, idle_p = float(m.group(1)), float(m.group(2)), float(m.group(3))
        info["user_percent"] = round(user_p, 1)
        info["sys_percent"] = round(sys_p, 1)
        info["idle_percent"] = round(idle_p, 1)
        info["used_percent"] = round(min(100.0, user_p + sys_p), 1)
        return info
    if ps_raw:
        total = 0.0
        for line in ps_raw.splitlines()[1:]:
            try:
                total += float(line.strip())
            except ValueError:
                continue
        used_p = round(min(100.0, total / max(1, info["cores"])), 1)
        info["used_percent"] = used_p
        info["idle_percent"] = round(max(0.0, 100.0 - used_p), 1)
    return info


def _parse_wifi_info(ports_raw="", airport_raw="", ip_raw="", ifconfig_raw=""):
    """Parse Wi-Fi interface, SSID, local IP, and link status cleanly."""
    device = "en0"
    if ports_raw:
        m = re.search(r"Hardware Port:\s*(?:Wi-Fi|AirPort)\s*\nDevice:\s*(\S+)", ports_raw, re.I)
        if m:
            device = m.group(1).strip()
    ssid = ""
    if airport_raw:
        m = re.search(r"Current Wi-Fi Network:\s*(.+)", airport_raw, re.I)
        if m:
            ssid = m.group(1).strip()
        elif "not associated" in airport_raw.lower():
            ssid = ""
    ip = (ip_raw or "").strip()
    status = "unknown"
    if ifconfig_raw:
        sm = re.search(r"status:\s*(\S+)", ifconfig_raw, re.I)
        if sm:
            status = sm.group(1).strip().lower()
        if not ip:
            im = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", ifconfig_raw)
            if im:
                ip = im.group(1)
    return {
        "device": device,
        "connected": status == "active" or bool(ip) or (bool(ssid) and "<redacted>" not in ssid.lower()),
        "status": status,
        "ssid": ssid or ("(macOS redacted)" if ip else ""),
        "ip": ip,
    }


class MacControlMixin:
    def _caffeinate_state_path(self):
        return getattr(self, "caffeinate_state_file", None) or _CAFFEINATE_STATE_DEFAULT

    def _run_mac_jxa(self, label, script, payload, timeout=12):
        """Run a static JXA script with Accessibility/Automation-friendly error hints."""
        lang = getattr(self, "active_lang", "en")
        data, err = self._run_jxa(label, script, payload=payload, timeout=timeout)
        if err:
            low = err.lower()
            if "-25211" in err or "-1719" in err or "assistive" in low or "辅助功能" in err or "accessibility" in low or "アクセシビリティ" in err:
                return None, t("err_tcc_accessibility", lang)
            return None, err
        if isinstance(data, dict) and data.get("error"):
            e = data["error"]
            low = e.lower()
            if "-25211" in e or "-1719" in e or "assistive" in low or "辅助功能" in e or "アクセシビリティ" in e:
                return None, t("err_tcc_accessibility", lang)
            return None, e
        return data, ""

    # ---- 1) Running Apps & Focus / Hide ----

    def _tool_manage_apps(self, args):
        action = (args.get("action") or "list").strip().lower()
        if action in ("list", "frontmost"):
            data, err = self._run_mac_jxa("System Events", _JXA_MANAGE_APPS, {"action": action})
            return {"error": err} if err else data

        if action in ("activate", "focus", "switch", "hide", "show"):
            norm_action = "activate" if action in ("activate", "focus", "switch") else action
            raw_name = (args.get("name") or "").strip()
            if not raw_name:
                return {"error": "应用名 name 不能为空"}
            name = self._resolve_app_alias(raw_name)
            if has_ascii_control_chars(name):
                return {"error": "应用名包含非法控制字符，已拒绝执行"}
            check = name[:-4].lower() if name.lower().endswith(".app") else name.lower()
            if norm_action == "hide" and check in (BLOCKED_APPS - {"finder"}):
                return {"error": f"出于安全考虑，不隐藏系统关键进程：{name}"}

            data, err = self._run_mac_jxa("System Events", _JXA_MANAGE_APPS, {"action": norm_action, "name": name})
            if err:
                return {"error": err}
            verb = {"activate": "已切换到前台", "hide": "已隐藏", "show": "已显示"}[norm_action]
            data["action"] = f"{verb}：{data.get('name') or name}"
            self._audit("manage_apps", args, data, True)
            return data

        return {"error": f"不支持的应用管理操作：{action}（可选 list / frontmost / activate / hide / show）"}

    # ---- 2) Window Layout Arrangement ----

    def _tool_window_layout(self, args):
        raw_layout = (args.get("layout") or args.get("action") or "").strip()
        layout = _normalize_layout(raw_layout)
        if not layout:
            supported = ", ".join(sorted(_LAYOUT_FRACTIONS))
            return {"error": f"不支持的窗口排布：{raw_layout or '(空)'}（可选：{supported} / info）"}

        raw_app = (args.get("app") or args.get("name") or "").strip()
        app_name = self._resolve_app_alias(raw_app) if raw_app else ""
        if app_name and has_ascii_control_chars(app_name):
            return {"error": "应用名包含非法控制字符，已拒绝执行"}

        payload = {"layout": layout, "app": app_name}
        if layout != "info":
            payload["fractions"] = list(_LAYOUT_FRACTIONS[layout])

        data, err = self._run_mac_jxa("System Events", _JXA_WINDOW_LAYOUT, payload)
        if err:
            return {"error": err}
        if layout != "info":
            data["action"] = f"已将 {data.get('app') or app_name or '当前窗口'} 排布为 {layout}"
            self._audit("window_layout", args, data, True)
        return data

    # ---- 3) macOS System Control ----

    def _read_caffeinate_state(self):
        path = self._caffeinate_state_path()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("pid"), int):
                return None
            pid = data["pid"]
            os.kill(pid, 0)
            return data
        except Exception:
            return None

    def _stop_managed_caffeinate(self):
        path = self._caffeinate_state_path()
        state = self._read_caffeinate_state()
        stopped = False
        if state:
            pid = state["pid"]
            try:
                proc = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], timeout=3, capture_output=True, text=True)
                comm = (proc.stdout or "").strip().lower()
                if not comm or "caffeinate" in comm:
                    os.kill(pid, signal.SIGTERM)
                    stopped = True
            except OSError:
                pass
        if os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass
        return stopped, state

    def _tool_mac_system_control(self, args):
        action = (args.get("action") or "").strip().lower()
        if action in ("get_volume", "volume_status"):
            data, err = self._run_mac_jxa("System", _JXA_SYSTEM_CONTROL, {"action": "get_volume"})
            return {"error": err} if err else data

        if action == "set_volume":
            raw_v = args.get("volume")
            if raw_v is None:
                return {"error": "请提供 volume 音量数值（0-100）"}
            try:
                lvl = int(round(float(raw_v)))
            except (TypeError, ValueError):
                return {"error": f"无效音量值：{raw_v}（应为 0-100）"}
            lvl = max(0, min(100, lvl))
            data, err = self._run_mac_jxa("System", _JXA_SYSTEM_CONTROL, {"action": "set_volume", "volume": lvl})
            if err:
                return {"error": err}
            data["action"] = f"已将系统音量调至 {lvl}%"
            self._audit("mac_system_control", args, data, True)
            return data

        if action in ("mute", "unmute", "toggle_mute"):
            data, err = self._run_mac_jxa("System", _JXA_SYSTEM_CONTROL, {"action": action})
            if err:
                return {"error": err}
            data["action"] = "系统已静音" if data.get("muted") else "系统已取消静音"
            self._audit("mac_system_control", args, data, True)
            return data

        if action == "dark_mode":
            mode = (args.get("mode") or "toggle").strip().lower()
            if mode in ("on", "true", "深色", "暗黑", "ダーク", "ダークモード"):
                mode = "dark"
            elif mode in ("off", "false", "浅色", "亮色", "ライト", "ライトモード"):
                mode = "light"
            elif mode in ("切り替え", "切替"):
                mode = "toggle"
            elif mode in ("状態", "状态"):
                mode = "status"
            elif mode not in ("dark", "light", "toggle", "status"):
                return {"error": f"不支持的外观模式：{mode}（可选 dark / light / toggle / status）"}
            data, err = self._run_mac_jxa("System Events", _JXA_SYSTEM_CONTROL, {"action": "dark_mode", "mode": mode})
            if err:
                return {"error": err}
            if mode != "status":
                data["action"] = "已切换为深色模式" if data.get("dark_mode") else "已切换为浅色模式"
                self._audit("mac_system_control", args, data, True)
            return data

        if action == "notify":
            message = (args.get("message") or "").strip()
            title = (args.get("title") or "Mac Agent").strip()
            subtitle = (args.get("subtitle") or "").strip()
            sound = (args.get("sound") or "").strip()
            if not message:
                return {"error": "通知内容 message 不能为空"}
            data, err = self._run_mac_jxa(
                "System", _JXA_SYSTEM_CONTROL,
                {"action": "notify", "title": title, "subtitle": subtitle, "message": message, "sound": sound},
            )
            if err:
                return {"error": err}
            data["action"] = f"已发送系统通知：{title}"
            self._audit("mac_system_control", args, data, True)
            return data

        if action == "sleep":
            lang = getattr(self, "active_lang", "en")
            if not self._ask([t("ask_sleep", lang)]):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("mac_system_control", args, res, False)
                return res
            exe = shutil.which("pmset") or "/usr/bin/pmset"
            try:
                proc = subprocess.run([exe, "sleepnow"], timeout=10, capture_output=True, text=True)
            except Exception as exc:
                return {"error": f"触发休眠失败：{exc}"}
            if proc.returncode != 0:
                return {"error": f"触发休眠失败：{(proc.stderr or proc.stdout or '').strip()[:200]}"}
            res = {"ok": True, "action": "已发送系统休眠指令"}
            self._audit("mac_system_control", args, res, True)
            return res

        if action == "caffeinate_status":
            state = self._read_caffeinate_state()
            if not state:
                return {"ok": True, "active": False, "message": "当前未开启防休眠"}
            return {"ok": True, "active": True, **state}

        if action == "caffeinate_stop":
            stopped, prev = self._stop_managed_caffeinate()
            res = {
                "ok": True,
                "stopped": stopped,
                "action": "已停止防休眠" if stopped else "当前没有由 Mac Agent 启动的防休眠任务",
            }
            if prev:
                res["previous_pid"] = prev.get("pid")
            self._audit("mac_system_control", args, res, True)
            return res

        if action == "caffeinate":
            minutes = args.get("minutes")
            if minutes is None:
                minutes = 30
            try:
                mins = max(1, min(24 * 60, int(round(float(minutes)))))
            except (TypeError, ValueError):
                return {"error": f"无效防休眠时长：{minutes}（单位：分钟，1-1440）"}
            lang = getattr(self, "active_lang", "en")
            if not self._ask([t("ask_caffeinate", lang, mins=mins, secs=mins * 60)]):
                res = {"error": "用户取消", "cancelled": True}
                self._audit("mac_system_control", args, res, False)
                return res
            self._stop_managed_caffeinate()
            exe = shutil.which("caffeinate") or "/usr/bin/caffeinate"
            try:
                proc = subprocess.Popen(
                    [exe, "-di", "-t", str(mins * 60)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:
                return {"error": f"启动防休眠失败：{exc}"}
            now = _dt.datetime.now()
            until = (now + _dt.timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M")
            state = {"pid": proc.pid, "minutes": mins, "started_at": now.strftime("%Y-%m-%d %H:%M"), "until": until}
            st_path = self._caffeinate_state_path()
            try:
                os.makedirs(os.path.dirname(st_path), exist_ok=True)
                with open(st_path, "w", encoding="utf-8") as fh:
                    json.dump(state, fh, ensure_ascii=False)
            except OSError:
                pass
            res = {"ok": True, **state, "action": f"已开启防休眠 {mins} 分钟（至 {until}）"}
            self._audit("mac_system_control", args, res, True)
            return res

        return {
            "error": (
                f"不支持的系统控制操作：{action}（可选 get_volume / set_volume / mute / unmute / "
                "toggle_mute / dark_mode / notify / sleep / caffeinate / caffeinate_status / caffeinate_stop）"
            )
        }

    # ---- 4) Machine Hardware & Network Status ----

    @staticmethod
    def _run_status_cmd(cmd, timeout=5):
        try:
            proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
            if proc.returncode == 0:
                return proc.stdout or ""
        except Exception:
            pass
        return ""

    def _tool_system_status(self, args):
        section = (args.get("section") or "all").strip().lower()
        valid = {"all", "battery", "disk", "memory", "cpu", "wifi"}
        if section not in valid:
            return {"error": f"不支持的状态分类：{section}（可选 all / battery / disk / memory / cpu / wifi）"}

        out = {"ok": True}
        if section in ("all", "battery"):
            out["battery"] = _parse_pmset_battery(self._run_status_cmd(["pmset", "-g", "batt"]))

        if section in ("all", "disk"):
            du = shutil.disk_usage("/")
            total_gb = round(du.total / (1024 ** 3), 2)
            used_gb = round(du.used / (1024 ** 3), 2)
            free_gb = round(du.free / (1024 ** 3), 2)
            out["disk"] = {
                "mount": "/",
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "used_percent": round((du.used / du.total) * 100, 1) if du.total else 0.0,
            }

        if section in ("all", "memory"):
            mem_raw = self._run_status_cmd(["sysctl", "-n", "hw.memsize"]).strip()
            total_bytes = int(mem_raw) if mem_raw.isdigit() else 0
            vm_raw = self._run_status_cmd(["vm_stat"])
            out["memory"] = _parse_vm_stat_memory(vm_raw, total_bytes)

        if section in ("all", "cpu"):
            brand = self._run_status_cmd(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
            top_raw = self._run_status_cmd(["top", "-l", "1", "-n", "0"], timeout=6)
            ps_raw = "" if top_raw else self._run_status_cmd(["ps", "-A", "-o", "%cpu"])
            try:
                load_avg = os.getloadavg()
            except OSError:
                load_avg = None
            out["cpu"] = _parse_cpu_usage(
                top_raw=top_raw, ps_raw=ps_raw, cores=os.cpu_count(), load_avg=load_avg, brand=brand
            )

        if section in ("all", "wifi"):
            ports_raw = self._run_status_cmd(["networksetup", "-listallhardwareports"])
            dev = "en0"
            m = re.search(r"Hardware Port:\s*(?:Wi-Fi|AirPort)\s*\nDevice:\s*(\S+)", ports_raw, re.I)
            if m:
                dev = m.group(1).strip()
            airport_raw = self._run_status_cmd(["networksetup", "-getairportnetwork", dev])
            ip_raw = self._run_status_cmd(["ipconfig", "getifaddr", dev])
            ifcfg_raw = self._run_status_cmd(["ifconfig", dev])
            out["wifi"] = _parse_wifi_info(ports_raw, airport_raw, ip_raw, ifcfg_raw)

        return out

    # ---- 5) Native Screenshot + Direct Apple Vision OCR ----

    def _tool_capture_screen(self, args):
        mode = (args.get("mode") or "fullscreen").strip().lower()
        mode_map = {
            "fullscreen": "fullscreen", "full": "fullscreen", "screen": "fullscreen", "全屏": "fullscreen", "全画面": "fullscreen",
            "selection": "selection", "area": "selection", "region": "selection", "选区": "selection", "区域": "selection", "選択": "selection", "範囲": "selection",
            "window": "window", "窗口": "window", "ウィンドウ": "window",
        }
        norm_mode = mode_map.get(mode)
        if not norm_mode:
            return {"error": f"不支持的截图模式：{mode}（可选 fullscreen / selection / window）"}

        run_ocr = bool(args.get("ocr"))
        raw_dst = (args.get("dst") or "").strip()
        keep_file = bool(args.get("save")) if args.get("save") is not None else (bool(raw_dst) or not run_ocr)
        sound = bool(args.get("sound"))
        delay = 0
        if args.get("delay") is not None:
            try:
                delay = max(0, min(30, int(args.get("delay"))))
            except (TypeError, ValueError):
                return {"error": f"无效延时秒数：{args.get('delay')}"}

        exe = shutil.which("screencapture") or "/usr/sbin/screencapture"
        if not os.path.exists(exe) and not shutil.which("screencapture"):
            return {"error": "未找到 macOS 原生截图命令 /usr/sbin/screencapture"}

        tmp_file = None
        if keep_file:
            if raw_dst:
                target = self._resolve(raw_dst, write=True)
                if os.path.isdir(target):
                    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                    target = os.path.join(target, f"screenshot-{stamp}.png")
            else:
                stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                target = self._resolve(os.path.join("~/Desktop", f"screenshot-{stamp}.png"), write=True)
            os.makedirs(os.path.dirname(target) or self.root, exist_ok=True)
        else:
            fd, tmp_file = tempfile.mkstemp(prefix="mac-agent-cap-", suffix=".png")
            os.close(fd)
            os.unlink(tmp_file)
            target = tmp_file

        cmd = [exe]
        if not sound:
            cmd.append("-x")
        if norm_mode == "selection":
            cmd.append("-i")
        elif norm_mode == "window":
            cmd.extend(["-i", "-w"])
        if delay > 0:
            cmd.extend(["-T", str(delay)])
        cmd.append(target)

        timeout = 90 if norm_mode in ("selection", "window") else (20 + delay)
        try:
            proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                if "permission" in err.lower() or "could not create image" in err.lower():
                    return {"error": t("err_tcc_screen", getattr(self, "active_lang", "en"))}
                return {"error": f"截图失败：{err[:220] or f'exit {proc.returncode}'}"}
            if not os.path.isfile(target) or os.path.getsize(target) == 0:
                return {"error": "用户取消了截图或未生成图像文件", "cancelled": True}

            res = {
                "ok": True,
                "mode": norm_mode,
                "saved": keep_file,
            }
            if keep_file:
                disp = self._display(target)
                res["path"] = target
                res["display_path"] = disp
                res["size"] = os.path.getsize(target)
                res["action"] = f"已截图保存至 {disp}"
            else:
                res["action"] = "已完成临时截屏"

            if run_ocr:
                try:
                    ocr_res = native_vision_ocr(target)
                    text = (ocr_res.get("text") or "").strip()
                    res["engine"] = "apple_vision"
                    res["ocr_text"] = text[:MAX_READ_CHARS]
                    res["ocr_truncated"] = len(text) > MAX_READ_CHARS
                    if not text:
                        res["ocr_warning"] = "截图成功，但未在画面中识别到文字（若截出纯桌面背景，请检查终端的「录屏与系统录音」权限）"
                except Exception as exc:
                    res["ocr_error"] = f"离线 Vision OCR 失败：{exc}"

            self._audit("capture_screen", args, {k: v for k, v in res.items() if k != "ocr_text"}, True)
            return res
        except subprocess.TimeoutExpired:
            return {"error": "截图等待超时"}
        finally:
            if tmp_file and os.path.exists(tmp_file):
                try:
                    os.unlink(tmp_file)
                except OSError:
                    pass
