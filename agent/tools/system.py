"""macOS clipboard, persistent memory, application control, and local bookmarks."""

import datetime as _dt
import json
import os
import subprocess

from ..config import APP_ALIASES, BLOCKED_APPS, BOOKMARKS_FILE, MAX_READ_CHARS, MEMORY_FILE
from .browser import _escape_applescript_string, has_ascii_control_chars, is_current_page_ref


class SystemToolsMixin:
    @staticmethod
    def _load_memory():
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as fh:
                content = fh.read().strip()
            return content if len(content) <= 3000 else content[:3000] + "\n（记忆过长，已截断）"
        except FileNotFoundError:
            return ""
        except Exception:
            return ""

    def _tool_read_clipboard(self, args):
        try:
            proc = subprocess.run(["pbpaste"], timeout=10, capture_output=True, text=True)
            content = proc.stdout or ""
        except Exception as exc:
            return {"error": f"读取剪贴板失败：{exc}"}
        return {
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
        }

    def _tool_write_clipboard(self, args):
        text = args.get("text", "")
        if not isinstance(text, str):
            return {"error": "text 必须是文本"}
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=10, check=True)
        except Exception as exc:
            return {"error": f"写入剪贴板失败：{exc}"}
        result = {"ok": True, "action": "已写入剪贴板"}
        self._audit("write_clipboard", args, result, True)
        return result

    def _tool_remember(self, args):
        text = (args.get("content") or "").strip()
        if not text:
            return {"error": "内容不能为空"}
        if len(text) > 2000:
            return {"error": "记忆内容过长（最多 2000 字符）"}
        try:
            os.makedirs(os.path.dirname(MEMORY_FILE), exist_ok=True)
            with open(MEMORY_FILE, "a", encoding="utf-8") as fh:
                fh.write(f"- {_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}: {text}\n")
        except Exception as exc:
            return {"error": f"写入记忆失败：{exc}"}
        self.memory = self._load_memory()
        result = {"ok": True, "action": "已记入长期记忆"}
        self._audit("remember", args, result, True)
        return result

    @staticmethod
    def _resolve_app_alias(name):
        cleaned = (name or "").strip()
        alias_key = cleaned.lower().replace(" ", "")
        return APP_ALIASES.get(alias_key) or APP_ALIASES.get(cleaned.lower()) or cleaned

    @staticmethod
    def _find_app(name):
        """在 /Applications、~/Applications、/System/Applications 里找 .app。"""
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

    def _tool_open_app(self, args):
        name = self._resolve_app_alias(args.get("name") or "")
        if not name:
            return {"error": "应用名不能为空"}
        if has_ascii_control_chars(name):
            return {"error": "应用名包含非法控制字符，已拒绝执行"}

        raw_paths = []
        if args.get("path"):
            raw_paths.append(args.get("path"))
        extra_paths = args.get("paths") or []
        if isinstance(extra_paths, str):
            raw_paths.append(extra_paths)
        elif isinstance(extra_paths, list):
            raw_paths.extend(extra_paths)
        resolved_files = [self._resolve(p, must_exist=True) for p in raw_paths if isinstance(p, str) and p.strip()]
        disp_files = [self._display(p) for p in resolved_files]

        target = None
        if name.lower().endswith(".app") or "/" in name:
            target = self._resolve(name, must_exist=True) if "/" in name else None
            if target is None:
                target = name
            if not os.path.isdir(target):
                return {"error": f"应用不存在：{name}"}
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
                            "action": f"已用 {name} 打开 {', '.join(disp_files[:3])}",
                        }
                    else:
                        result = {"ok": True, "action": f"已打开 {name}"}
                    self._audit("open_app", args, result, True)
                    return result
            candidates = [target] if target else self._find_app(name)
            if not candidates:
                return {"error": f"找不到应用：{name}"}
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
                            "action": f"已用 {app_label} 打开 {', '.join(disp_files[:3])}",
                        }
                    else:
                        result = {"ok": True, "action": f"已打开 {app_label}"}
                    self._audit("open_app", args, result, True)
                    return result
                last_err = (proc.stderr or "").strip()[:200]
            return {"error": f"打开 {os.path.basename(candidates[0])} 失败：{last_err}"}
        except Exception as exc:
            return {"error": f"打开应用失败：{exc}"}

    def _tool_close_app(self, args):
        name = self._resolve_app_alias(args.get("name") or "")
        if not name:
            return {"error": "应用名不能为空"}
        if has_ascii_control_chars(name):
            return {"error": "应用名包含非法控制字符，已拒绝执行"}
        check = name.lower()
        if check.endswith(".app"):
            check = check[:-4]
        if check in BLOCKED_APPS:
            return {"error": f"出于安全考虑，不关闭系统关键应用：{name}"}
        escaped_name = _escape_applescript_string(name)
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
                result = {"ok": True, "action": f"已关闭 {name}"}
                self._audit("close_app", args, result, True)
                return result
        except Exception:
            pass
        try:
            proc = subprocess.run(["killall", name], timeout=10, capture_output=True, text=True)
        except Exception as exc:
            return {"error": f"关闭失败：{exc}"}
        if proc.returncode == 0:
            result = {"ok": True, "action": f"已关闭 {name}"}
            self._audit("close_app", args, result, True)
            return result
        if quit_proc is not None and "app_not_running" in (quit_proc.stderr or ""):
            return {"error": f"{name} 没有在运行"}
        return {"error": f"关闭失败：{name}（应用可能没在运行，或需要先允许终端控制应用）"}

    def _load_bookmarks(self):
        try:
            with open(BOOKMARKS_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError):
            return []
        except Exception:
            return []

    def _save_bookmarks(self, bookmarks):
        os.makedirs(os.path.dirname(BOOKMARKS_FILE), exist_ok=True)
        with open(BOOKMARKS_FILE, "w", encoding="utf-8") as fh:
            json.dump(bookmarks, fh, ensure_ascii=False, indent=2)

    @staticmethod
    def _match_bookmarks(bookmarks, query):
        """先精确匹配书签名，再按名称或 URL 做大小写不敏感模糊匹配。"""
        q = (query or "").strip().casefold()
        if not q:
            return []
        exact = [b for b in bookmarks if (b.get("name") or "").strip().casefold() == q]
        if exact:
            return exact
        return [
            b for b in bookmarks
            if q in (b.get("name") or "").casefold() or q in (b.get("url") or "").casefold()
        ]

    def _tool_add_bookmark(self, args):
        name = (args.get("name") or "").strip()
        url = (args.get("url") or "").strip()
        if (not url and is_current_page_ref(name)) or is_current_page_ref(url):
            info, err = self._get_current_tab(args.get("browser") or "")
            if err:
                return {"error": err}
            url = info["url"]
            if not name or is_current_page_ref(name):
                name = (info.get("title") or url)[:60]
        if not name or not url:
            return {"error": "name 和 url 都不能为空（也可将 url 设为 'current' 直接收藏当前浏览器标签页）"}
        target, _, _ = self._resolve_site_url(url)
        if not target:
            return {"error": f"无法识别或搜到网站：{url}"}
        now = _dt.datetime.now().isoformat(timespec="seconds")
        bookmarks = self._load_bookmarks()
        for b in bookmarks:
            if b.get("name", "").lower() == name.lower():
                b["url"] = target
                b["updated_at"] = now
                self._save_bookmarks(bookmarks)
                result = {"ok": True, "action": f"已更新收藏：{name} → {target}", "name": name, "url": target}
                self._audit("add_bookmark", args, result, True)
                return result
        bookmarks.append({"name": name, "url": target, "added_at": now})
        self._save_bookmarks(bookmarks)
        result = {"ok": True, "action": f"已收藏：{name} → {target}", "name": name, "url": target}
        self._audit("add_bookmark", args, result, True)
        return result

    def _tool_list_bookmarks(self, args):
        bookmarks = self._load_bookmarks()
        query = (args.get("query") or "").strip()
        if query:
            bookmarks = self._match_bookmarks(bookmarks, query)
        return {"bookmarks": bookmarks, "count": len(bookmarks)}

    def _tool_open_bookmark(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "收藏名称不能为空"}
        bookmarks = self._load_bookmarks()
        matched = self._match_bookmarks(bookmarks, name)
        if not matched:
            return {"error": f"收藏里没有匹配「{name}」的书签（可先用 list_bookmarks 查看）"}
        if len(matched) > 1:
            cands = [f"{b['name']}（{b['url']}）" for b in matched[:6]]
            return {
                "error": f"找到 {len(matched)} 个相似书签，请指明名称：" + "；".join(cands),
                "candidates": matched[:6],
            }
        found = matched[0]
        return self._open_and_audit(
            found["url"], "open_bookmark", args,
            f"已打开收藏 {found['name']} → {found['url']}",
        )

    def _tool_delete_bookmark(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "要删除的书签名称不能为空"}
        bookmarks = self._load_bookmarks()
        matched = self._match_bookmarks(bookmarks, name)
        if not matched:
            return {"error": f"收藏里没有匹配「{name}」的书签"}
        if len(matched) > 1:
            cands = [b["name"] for b in matched[:6]]
            return {
                "error": f"找到 {len(matched)} 个相似书签，请提供更精确的名称：{', '.join(cands)}",
                "candidates": matched[:6],
            }
        target = matched[0]
        if not self._ask([f"删除本地书签：{target['name']}（{target['url']}）"]):
            return {"error": "用户取消", "cancelled": True}
        remaining = [b for b in bookmarks if b is not target]
        self._save_bookmarks(remaining)
        result = {"ok": True, "action": f"已删除书签：{target['name']}"}
        self._audit("delete_bookmark", args, result, True)
        return result
