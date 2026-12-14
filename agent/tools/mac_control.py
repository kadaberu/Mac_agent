"""macOS system toggles (volume, dark mode, notify, sleep, caffeinate), hardware status, and screenshot + OCR."""

import datetime as _dt
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile

from ..config import MAX_READ_CHARS
from ..i18n import t
from .macos_native import native_vision_ocr
from .osascript_util import classify_tcc_error, register_jxa_script
from .system import _compute_window_rect  # noqa: F401 (backward-compatible re-export)

_CAFFEINATE_STATE_DEFAULT = os.path.expanduser("~/.local-file-agent/caffeinate.json")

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

  return JSON.stringify({ error: "Unsupported system control action: " + action });
}
"""

register_jxa_script("system_control", _JXA_SYSTEM_CONTROL)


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
    # Convert pmset HH:MM (e.g. '8:11 remaining') into explicit hours/minutes so small models don't misread it as 8m11s.
    rem = re.sub(
        r"\b(\d+):(\d{2})\s+remaining\b",
        lambda m: f"{int(m.group(1))}h {int(m.group(2)):02d}m remaining",
        rem,
        flags=re.I,
    )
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
        """Run a static JXA script and map Automation/Accessibility TCC errors cleanly."""
        lang = self.context.session.active_lang
        data, err = self._run_jxa(label, script, payload=payload, timeout=timeout)
        if err:
            tcc = classify_tcc_error(err, app_name=label, lang=lang)
            return None, (tcc or err)
        if isinstance(data, dict) and data.get("error"):
            tcc = classify_tcc_error(str(data["error"]), app_name=label, lang=lang)
            return None, (tcc or data["error"])
        return data, ""

    # ---- System Control (Volume, Dark Mode, Notify, Sleep, Caffeinate) ----

    def _read_caffeinate_state(self):
        path = self._caffeinate_state_path()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("pid"), int):
                return None
            os.kill(data["pid"], 0)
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
                return {"error": "Please provide a volume level (0-100)"}
            try:
                lvl = max(0, min(100, int(round(float(raw_v)))))
            except (TypeError, ValueError):
                return {"error": f"Invalid volume value: {raw_v} (must be 0-100)"}
            data, err = self._run_mac_jxa("System", _JXA_SYSTEM_CONTROL, {"action": "set_volume", "volume": lvl})
            if err:
                return {"error": err}
            data["action"] = f"Set system volume to {lvl}%"
            self.context.workspace._audit("mac_system_control", args, data, True)
            return data

        if action in ("mute", "unmute", "toggle_mute"):
            data, err = self._run_mac_jxa("System", _JXA_SYSTEM_CONTROL, {"action": action})
            if err:
                return {"error": err}
            data["action"] = "Muted system audio" if data.get("muted") else "Unmuted system audio"
            self.context.workspace._audit("mac_system_control", args, data, True)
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
                return {"error": f"Unsupported appearance mode: {mode} (valid: dark / light / toggle / status)"}
            data, err = self._run_mac_jxa("System Events", _JXA_SYSTEM_CONTROL, {"action": "dark_mode", "mode": mode})
            if err:
                return {"error": err}
            if mode != "status":
                data["action"] = "Switched to Dark Mode" if data.get("dark_mode") else "Switched to Light Mode"
                self.context.workspace._audit("mac_system_control", args, data, True)
            return data

        if action == "notify":
            message = (args.get("message") or "").strip()
            title = (args.get("title") or "Mac Agent").strip()
            subtitle = (args.get("subtitle") or "").strip()
            sound = (args.get("sound") or "").strip()
            if not message:
                return {"error": "Notification message cannot be empty"}
            data, err = self._run_mac_jxa(
                "System", _JXA_SYSTEM_CONTROL,
                {"action": "notify", "title": title, "subtitle": subtitle, "message": message, "sound": sound},
            )
            if err:
                return {"error": err}
            data["action"] = f"Sent notification: {title}"
            self.context.workspace._audit("mac_system_control", args, data, True)
            return data

        if action == "sleep":
            lang = self.context.session.active_lang
            if not self.context.workspace._ask([t("ask_sleep", lang)]):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("mac_system_control", args, res, False)
                return res
            exe = shutil.which("pmset") or "/usr/bin/pmset"
            try:
                proc = subprocess.run([exe, "sleepnow"], timeout=10, capture_output=True, text=True)
            except Exception as exc:
                return {"error": f"Failed to trigger sleep: {exc}"}
            if proc.returncode != 0:
                return {"error": f"Failed to trigger sleep: {(proc.stderr or proc.stdout or '').strip()[:200]}"}
            res = {"ok": True, "action": "Sent system sleep command"}
            self.context.workspace._audit("mac_system_control", args, res, True)
            return res

        if action == "caffeinate_status":
            state = self._read_caffeinate_state()
            if not state:
                return {"ok": True, "active": False, "message": "Prevent-sleep (caffeinate) is not currently active"}
            return {"ok": True, "active": True, **state}

        if action == "caffeinate_stop":
            stopped, prev = self._stop_managed_caffeinate()
            res = {
                "ok": True,
                "stopped": stopped,
                "action": "Stopped caffeinate" if stopped else "No active caffeinate task started by Mac Agent",
            }
            if prev:
                res["previous_pid"] = prev.get("pid")
            self.context.workspace._audit("mac_system_control", args, res, True)
            return res

        if action == "caffeinate":
            minutes = 30 if args.get("minutes") is None else args.get("minutes")
            try:
                mins = max(1, min(24 * 60, int(round(float(minutes)))))
            except (TypeError, ValueError):
                return {"error": f"Invalid caffeinate duration: {minutes} (minutes, 1-1440)"}
            lang = self.context.session.active_lang
            if not self.context.workspace._ask([t("ask_caffeinate", lang, mins=mins, secs=mins * 60)]):
                res = {"error": "Cancelled by user", "cancelled": True}
                self.context.workspace._audit("mac_system_control", args, res, False)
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
                return {"error": f"Failed to start caffeinate: {exc}"}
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
            res = {"ok": True, **state, "action": f"Started caffeinate for {mins} minutes (until {until})"}
            self.context.workspace._audit("mac_system_control", args, res, True)
            return res

        return {
            "error": (
                f"Unsupported system control action: {action} (valid: get_volume / set_volume / mute / unmute / "
                "toggle_mute / dark_mode / notify / sleep / caffeinate / caffeinate_status / caffeinate_stop)"
            )
        }

    # ---- Hardware & Network Status ----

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
        raw_section = (args.get("section") or "all").strip().lower()
        sec_aliases = {
            "all": "all", "全部": "all",
            "battery": "battery", "batt": "battery", "power": "battery", "电量": "battery", "电池": "battery", "バッテリー": "battery",
            "disk": "disk", "storage": "disk", "磁盘": "disk", "硬盘": "disk", "ディスク": "disk",
            "memory": "memory", "mem": "memory", "ram": "memory", "内存": "memory", "メモリ": "memory",
            "cpu": "cpu", "load": "cpu",
            "wifi": "wifi", "wi-fi": "wifi", "network": "wifi", "net": "wifi",
        }
        tokens = [tok for tok in re.split(r"[,，、\s/|]+", raw_section) if tok]
        sections = set()
        unknown = []
        for tok in tokens:
            mapped = sec_aliases.get(tok)
            if mapped:
                sections.add(mapped)
            else:
                unknown.append(tok)
        if not sections or unknown:
            return {"error": f"Unsupported status section(s): {', '.join(unknown) or raw_section} (valid: all / battery / disk / memory / cpu / wifi; comma-separated supported)"}
        if "all" in sections:
            sections = {"battery", "disk", "memory", "cpu", "wifi"}

        out = {"ok": True}
        if "battery" in sections:
            out["battery"] = _parse_pmset_battery(self._run_status_cmd(["pmset", "-g", "batt"]))

        if "disk" in sections:
            du = shutil.disk_usage("/")
            out["disk"] = {
                "mount": "/",
                "total_gb": round(du.total / (1024 ** 3), 2),
                "used_gb": round(du.used / (1024 ** 3), 2),
                "free_gb": round(du.free / (1024 ** 3), 2),
                "used_percent": round((du.used / du.total) * 100, 1) if du.total else 0.0,
            }

        if "memory" in sections:
            mem_raw = self._run_status_cmd(["sysctl", "-n", "hw.memsize"]).strip()
            total_bytes = int(mem_raw) if mem_raw.isdigit() else 0
            out["memory"] = _parse_vm_stat_memory(self._run_status_cmd(["vm_stat"]), total_bytes)

        if "cpu" in sections:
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

        if "wifi" in sections:
            ports_raw = self._run_status_cmd(["networksetup", "-listallhardwareports"])
            dev = "en0"
            m = re.search(r"Hardware Port:\s*(?:Wi-Fi|AirPort)\s*\nDevice:\s*(\S+)", ports_raw, re.I)
            if m:
                dev = m.group(1).strip()
            out["wifi"] = _parse_wifi_info(
                ports_raw,
                self._run_status_cmd(["networksetup", "-getairportnetwork", dev]),
                self._run_status_cmd(["ipconfig", "getifaddr", dev]),
                self._run_status_cmd(["ifconfig", dev]),
            )

        return out

    # ---- Native Screenshot + Direct Apple Vision OCR ----

    def _tool_capture_screen(self, args):
        mode = (args.get("mode") or "fullscreen").strip().lower()
        mode_map = {
            "fullscreen": "fullscreen", "full": "fullscreen", "screen": "fullscreen", "全屏": "fullscreen", "全画面": "fullscreen",
            "selection": "selection", "area": "selection", "region": "selection", "选区": "selection", "区域": "selection", "選択": "selection", "範囲": "selection",
            "window": "window", "窗口": "window", "ウィンドウ": "window",
        }
        norm_mode = mode_map.get(mode)
        if not norm_mode:
            return {"error": f"Unsupported screenshot mode: {mode} (valid: fullscreen / selection / window)"}

        run_ocr = bool(args.get("ocr"))
        raw_dst = (args.get("dst") or "").strip()
        keep_file = bool(args.get("save")) if args.get("save") is not None else (bool(raw_dst) or not run_ocr)
        sound = bool(args.get("sound"))
        delay = 0
        if args.get("delay") is not None:
            try:
                delay = max(0, min(30, int(args.get("delay"))))
            except (TypeError, ValueError):
                return {"error": f"Invalid delay seconds: {args.get('delay')}"}

        exe = shutil.which("screencapture") or "/usr/sbin/screencapture"
        if not os.path.exists(exe) and not shutil.which("screencapture"):
            return {"error": "macOS native screenshot utility /usr/sbin/screencapture not found"}

        tmp_file = None
        if keep_file:
            if raw_dst:
                target = self.context.workspace._resolve(raw_dst, write=True)
                if os.path.isdir(target):
                    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                    target = os.path.join(target, f"screenshot-{stamp}.png")
            else:
                stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                target = self.context.workspace._resolve(os.path.join("~/Desktop", f"screenshot-{stamp}.png"), write=True)
            if norm_mode == "fullscreen":
                lang = self.context.session.active_lang
                if not self.context.workspace._ask([t("ask_capture_fullscreen", lang, dst=self.context.workspace._display(target))]):
                    cancel_res = {
                        "error": "Cancelled by user",
                        "cancelled": True,
                        "mode": norm_mode,
                        "capture_type": norm_mode,
                    }
                    self.context.workspace._audit("capture_screen", args, cancel_res, False)
                    return cancel_res
            os.makedirs(os.path.dirname(target) or self.context.runtime.root, exist_ok=True)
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
                    return {"error": t("err_tcc_screen", self.context.session.active_lang)}
                return {"error": f"Screenshot failed: {err[:220] or f'exit {proc.returncode}'}"}
            if not os.path.isfile(target) or os.path.getsize(target) == 0:
                return {"error": "Screenshot cancelled by user or no image produced", "cancelled": True}

            res = {"ok": True, "mode": norm_mode, "capture_type": norm_mode, "saved": keep_file}
            if keep_file:
                disp = self.context.workspace._display(target)
                res["path"] = target
                res["display_path"] = disp
                res["size"] = os.path.getsize(target)
                res["action"] = (
                    f"Captured fullscreen screenshot to {disp}" if norm_mode == "fullscreen" else f"Saved screenshot to {disp}"
                )
            else:
                res["action"] = "Captured temporary fullscreen screenshot" if norm_mode == "fullscreen" else "Captured temporary screenshot"

            if run_ocr:
                try:
                    ocr_res = native_vision_ocr(target)
                    text = (ocr_res.get("text") or "").strip()
                    res["engine"] = "apple_vision"
                    res["ocr_text"] = text[:MAX_READ_CHARS]
                    res["ocr_truncated"] = len(text) > MAX_READ_CHARS
                    if not text:
                        res["ocr_warning"] = (
                            "Screenshot succeeded, but no text was recognized (if only the desktop wallpaper was "
                            "captured, check Screen & System Audio Recording permission for your terminal)"
                        )
                except Exception as exc:
                    res["ocr_error"] = f"Offline Vision OCR failed: {exc}"

            self.context.workspace._audit("capture_screen", args, {k: v for k, v in res.items() if k != "ocr_text"}, True)
            return res
        except subprocess.TimeoutExpired:
            return {"error": "Screenshot timed out"}
        finally:
            if tmp_file and os.path.exists(tmp_file):
                try:
                    os.unlink(tmp_file)
                except OSError:
                    pass
