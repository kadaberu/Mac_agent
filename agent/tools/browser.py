"""Safari bidirectional tab control, local Safari SQLite history search, and local bookmarks."""

import datetime as _dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile

from ..config import BOOKMARKS_FILE
from .osascript_util import (
    escape_applescript_string as _escape_applescript_string,
    has_ascii_control_chars,
    run_applescript,
)

_SAFARI_HISTORY_DB = "~/Library/Safari/History.db"

_CURRENT_PAGE_TOKENS = {
    "current", "active", "active tab", "current tab", "current page", "this page",
    "当前", "当前页", "当前页面", "当前网页", "当前标签", "当前标签页", "正在看的网页", "这个网页",
    "現在", "現在のページ", "現在のタブ", "今のページ", "今のタブ", "開いているページ", "このページ",
}


def is_current_page_ref(raw):
    return (raw or "").strip().casefold() in _CURRENT_PAGE_TOKENS


class BrowserToolsMixin:
    @staticmethod
    def _is_safari_running():
        try:
            proc = subprocess.run(["pgrep", "-x", "Safari"], timeout=3, capture_output=True, text=True)
            return proc.returncode == 0
        except Exception:
            return False

    def _run_safari_applescript(self, script, timeout=10):
        return run_applescript(
            script,
            app_name="Safari",
            lang=getattr(self, "active_lang", "en"),
            timeout=timeout,
        )

    def _get_current_tab(self, browser=""):
        """获取 Safari 当前激活标签页的 {browser, title, url}。"""
        if not self._is_safari_running():
            return None, "Safari 当前未运行"
        script = (
            'tell application "Safari"\n'
            '  if (count of windows) = 0 then return ""\n'
            '  set t to current tab of front window\n'
            '  set u to URL of t\n'
            '  if u is missing value then set u to ""\n'
            '  set n to name of t\n'
            '  if n is missing value then set n to ""\n'
            '  return n & tab & u\n'
            'end tell'
        )
        out, err = self._run_safari_applescript(script)
        if err:
            return None, err
        line = (out or "").strip()
        if not line:
            return None, "Safari 当前没有打开任何标签页"
        parts = line.split("\t", 1)
        title = parts[0].strip()
        url = parts[1].strip() if len(parts) > 1 else ""
        if not url:
            return None, "Safari 当前标签页没有有效网址（可能是起始页或空白页）"
        return {"browser": "Safari", "title": title, "url": url}, ""

    def _list_safari_tabs(self):
        """列出 Safari 所有窗口中的全部标签页。"""
        if not self._is_safari_running():
            return None, "Safari 当前未运行"
        script = (
            'tell application "Safari"\n'
            '  set out to ""\n'
            '  set wIdx to 1\n'
            '  repeat with w in windows\n'
            '    try\n'
            '      set curT to current tab of w\n'
            '      set tIdx to 1\n'
            '      repeat with t in tabs of w\n'
            '        set isAct to "0"\n'
            '        if t is curT then set isAct to "1"\n'
            '        set tName to name of t\n'
            '        if tName is missing value then set tName to ""\n'
            '        set tUrl to URL of t\n'
            '        if tUrl is missing value then set tUrl to ""\n'
            '        set out to out & wIdx & tab & tIdx & tab & isAct & tab & tName & tab & tUrl & linefeed\n'
            '        set tIdx to tIdx + 1\n'
            '      end repeat\n'
            '    end try\n'
            '    set wIdx to wIdx + 1\n'
            '  end repeat\n'
            '  return out\n'
            'end tell'
        )
        out, err = self._run_safari_applescript(script)
        if err:
            return None, err
        tabs = []
        seq = 0
        for line in (out or "").splitlines():
            if not line.strip():
                continue
            parts = line.split("\t", 4)
            if len(parts) < 5:
                continue
            try:
                win_i = int(parts[0])
                tab_i = int(parts[1])
            except ValueError:
                continue
            seq += 1
            tabs.append({
                "index": seq,
                "window": win_i,
                "tab": tab_i,
                "active": parts[2] == "1",
                "title": parts[3].strip(),
                "url": parts[4].strip(),
            })
        return tabs, ""

    @staticmethod
    def _filter_tabs(tabs, query="", regex_str=""):
        compiled = None
        if regex_str:
            try:
                compiled = re.compile(regex_str, re.I)
            except re.error as exc:
                return None, f"正则表达式语法错误：{exc}"
        q_low = (query or "").strip().casefold()
        matched = []
        for t in tabs:
            blob = f"{t.get('title', '')} {t.get('url', '')}"
            if q_low and q_low not in blob.casefold():
                continue
            if compiled is not None and not compiled.search(blob):
                continue
            matched.append(t)
        return matched, ""

    def _tool_browser_tabs(self, args):
        """双向控制 Safari 标签页：current / list / switch / close / close_duplicates。"""
        action = (args.get("action") or "current").strip().lower()
        if action in ("dedup", "dedupe", "duplicates"):
            action = "close_duplicates"
        if action not in ("current", "list", "switch", "close", "close_duplicates"):
            return {"error": "action 仅支持 current / list / switch / close / close_duplicates"}

        if action == "current":
            info, err = self._get_current_tab()
            if err:
                return {"error": err}
            return {"ok": True, **info}

        tabs, err = self._list_safari_tabs()
        if err:
            return {"error": err}

        query = (args.get("query") or "").strip()
        regex_str = (args.get("regex") or "").strip()
        req_index = args.get("index")

        if action == "list":
            filtered, ferr = self._filter_tabs(tabs, query=query, regex_str=regex_str)
            if ferr:
                return {"error": ferr}
            return {
                "ok": True,
                "browser": "Safari",
                "count": len(filtered),
                "total": len(tabs),
                "tabs": filtered[:50],
            }

        if action == "switch":
            target = None
            if req_index is not None:
                try:
                    idx_int = int(req_index)
                    target = next((t for t in tabs if t["index"] == idx_int), None)
                except (TypeError, ValueError):
                    return {"error": "index 必须是正整数"}
            else:
                if not query and not regex_str:
                    return {"error": "switch 需要提供 index、query 或 regex"}
                filtered, ferr = self._filter_tabs(tabs, query=query, regex_str=regex_str)
                if ferr:
                    return {"error": ferr}
                if filtered:
                    target = filtered[0]
            if not target:
                return {"error": "在 Safari 中没有找到匹配的标签页"}

            w_i, t_i = int(target["window"]), int(target["tab"])
            if w_i < 1 or t_i < 1:
                return {"error": "无效的 Safari 窗口或标签索引"}
            script = (
                'tell application "Safari"\n'
                f'  set current tab of window {w_i} to tab {t_i} of window {w_i}\n'
                f'  set index of window {w_i} to 1\n'
                '  activate\n'
                'end tell'
            )
            _, aerr = self._run_safari_applescript(script)
            if aerr:
                return {"error": aerr}
            res = {
                "ok": True,
                "browser": "Safari",
                "tab": target,
                "action": f"已切换到 Safari 标签页：{target['title'] or target['url']}",
            }
            self._audit("browser_tabs", args, res, True)
            return res

        # close / close_duplicates
        if action == "close_duplicates":
            by_url = {}
            for t in tabs:
                u = (t.get("url") or "").rstrip("/")
                if not u:
                    continue
                by_url.setdefault(u, []).append(t)
            to_close = []
            for group in by_url.values():
                if len(group) <= 1:
                    continue
                keep = next((t for t in group if t["active"]), group[0])
                for t in group:
                    if t is not keep:
                        to_close.append(t)
            if not to_close:
                return {"ok": True, "browser": "Safari", "closed": 0, "action": "Safari 没有重复的标签页"}
        else:
            if req_index is not None:
                try:
                    idx_int = int(req_index)
                except (TypeError, ValueError):
                    return {"error": "index 必须是正整数"}
                to_close = [t for t in tabs if t["index"] == idx_int]
            else:
                if not query and not regex_str:
                    return {"error": "close 需要提供 index、query 或 regex（避免误关全部标签页）"}
                to_close, ferr = self._filter_tabs(tabs, query=query, regex_str=regex_str)
                if ferr:
                    return {"error": ferr}
            if not to_close:
                return {"error": "在 Safari 中没有找到要关闭的匹配标签页"}

        steps = [f"关闭 Safari 中的 {len(to_close)} 个标签页："] + [
            f"  #{t['index']} {t['title'][:50] or '(无标题)'} — {t['url'][:80]}"
            for t in to_close[:15]
        ]
        if len(to_close) > 15:
            steps.append(f"  ...（另 {len(to_close) - 15} 个标签页）")
        if not self._ask(steps):
            return {"error": "用户取消", "cancelled": True}

        ordered = sorted(to_close, key=lambda t: (int(t["window"]), int(t["tab"])), reverse=True)
        close_lines = [f'  close tab {int(t["tab"])} of window {int(t["window"])}' for t in ordered]
        script = 'tell application "Safari"\n' + "\n".join(close_lines) + "\nend tell"
        _, aerr = self._run_safari_applescript(script)
        if aerr:
            return {"error": aerr}
        res = {
            "ok": True,
            "browser": "Safari",
            "closed": len(ordered),
            "action": f"已关闭 Safari 中的 {len(ordered)} 个标签页",
        }
        self._audit("browser_tabs", args, res, True)
        return res

    # ---------- Safari 本地历史记录只读查询 ----------

    @staticmethod
    def _query_safari_history(db_path=_SAFARI_HISTORY_DB, since_ts=None):
        """安全复制 Safari History.db 到临时目录只读查询，绝不锁表或修改原数据库。"""
        expanded = os.path.expanduser(db_path)
        if not os.path.isfile(expanded):
            return [], "未找到 Safari 历史数据库"
        workdir = tempfile.mkdtemp(prefix="mac-agent-hist-")
        try:
            tmp_db = os.path.join(workdir, "History.db")
            try:
                shutil.copy2(expanded, tmp_db)
                for suffix in ("-wal", "-shm"):
                    if os.path.isfile(expanded + suffix):
                        shutil.copy2(expanded + suffix, tmp_db + suffix)
            except PermissionError:
                return [], "无权读取 Safari 历史记录（需在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」授权终端）"
            except OSError as exc:
                return [], f"读取 Safari 历史失败：{exc}"

            conn = sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)
            try:
                cur = conn.cursor()
                # Safari visit_time = seconds since 2001-01-01 UTC
                sql = (
                    "SELECT i.url, COALESCE(v.title, ''), i.visit_count, MAX(v.visit_time) AS ts "
                    "FROM history_items i JOIN history_visits v ON i.id = v.history_item "
                )
                params = []
                if since_ts is not None:
                    sql += "WHERE v.visit_time >= ? "
                    params.append(since_ts - 978307200.0)
                sql += "GROUP BY i.id ORDER BY ts DESC LIMIT 2000"
                rows = []
                for url, title, count, ts in cur.execute(sql, params):
                    unix_ts = float(ts) + 978307200.0 if ts is not None else 0.0
                    rows.append({
                        "url": url or "",
                        "title": (title or "").strip(),
                        "visit_count": count or 1,
                        "ts": unix_ts,
                    })
                return rows, None
            finally:
                conn.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _tool_browser_history(self, args):
        """只读检索 Safari 本地历史记录（支持关键词、正则、最近 N 天与自动打开首条）。"""
        query = (args.get("query") or "").strip()
        regex_str = (args.get("regex") or "").strip()
        open_first = bool(args.get("open_first", False))
        days = args.get("days")

        compiled = None
        if regex_str:
            try:
                compiled = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"正则表达式语法错误：{exc}"}

        try:
            limit = max(1, min(100, int(args.get("limit") or 20)))
        except (TypeError, ValueError):
            limit = 20

        since_ts = None
        if days is not None:
            try:
                d = max(0, int(days))
                since_ts = _dt.datetime.now().timestamp() - d * 86400
            except (TypeError, ValueError):
                return {"error": "days 必须是非负整数"}

        db_path = getattr(self, "safari_history_db", _SAFARI_HISTORY_DB)
        rows, err = self._query_safari_history(db_path=db_path, since_ts=since_ts)
        if err:
            return {"error": err}

        q_low = query.casefold()
        deduped = []
        seen_urls = set()
        for r in rows:
            if not r["url"].startswith(("http://", "https://")):
                continue
            if r["url"] in seen_urls:
                continue
            blob = f"{r['title']} {r['url']}"
            if q_low and q_low not in blob.casefold():
                continue
            if compiled is not None and not compiled.search(blob):
                continue
            seen_urls.add(r["url"])
            visited = (
                _dt.datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M")
                if r["ts"] > 0 else ""
            )
            deduped.append({
                "browser": "Safari",
                "title": r["title"] or r["url"],
                "url": r["url"],
                "visited": visited,
                "visit_count": r["visit_count"],
            })
            if len(deduped) >= limit:
                break

        opened_url = ""
        if open_first and deduped:
            ok, _ = self._open_url_in_browser(deduped[0]["url"])
            if ok:
                opened_url = deduped[0]["url"]

        res = {
            "ok": True,
            "browser": "Safari",
            "query": query,
            "count": len(deduped),
            "results": deduped,
            "opened_url": opened_url,
        }
        if opened_url:
            res["action"] = f"已从 Safari 历史打开：{deduped[0]['title']}（{opened_url}）"
            self._audit("browser_history", args, {"ok": True, "opened_url": opened_url}, True)
        return res

    # ---- Local Bookmarks (unified bookmarks tool) ----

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

    def _tool_bookmarks(self, args):
        action = (args.get("action") or "list").strip().lower()
        if action == "list":
            bookmarks = self._load_bookmarks()
            query = (args.get("query") or args.get("name") or "").strip()
            if query:
                bookmarks = self._match_bookmarks(bookmarks, query)
            return {"bookmarks": bookmarks, "count": len(bookmarks)}

        if action == "add":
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
                    self._audit("bookmarks", args, result, True)
                    return result
            bookmarks.append({"name": name, "url": target, "added_at": now})
            self._save_bookmarks(bookmarks)
            result = {"ok": True, "action": f"已收藏：{name} → {target}", "name": name, "url": target}
            self._audit("bookmarks", args, result, True)
            return result

        if action == "open":
            name = (args.get("name") or args.get("query") or "").strip()
            if not name:
                return {"error": "收藏名称不能为空"}
            bookmarks = self._load_bookmarks()
            matched = self._match_bookmarks(bookmarks, name)
            if not matched:
                return {"error": f"收藏里没有匹配「{name}」的书签（可先用 bookmarks(action='list') 查看）"}
            if len(matched) > 1:
                cands = [f"{b['name']}（{b['url']}）" for b in matched[:6]]
                return {
                    "error": f"找到 {len(matched)} 个相似书签，请指明名称：" + "；".join(cands),
                    "candidates": matched[:6],
                }
            found = matched[0]
            return self._open_and_audit(
                found["url"], "bookmarks", args,
                f"已打开收藏 {found['name']} → {found['url']}",
            )

        if action == "delete":
            name = (args.get("name") or args.get("query") or "").strip()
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
            self._audit("bookmarks", args, result, True)
            return result

        return {"error": f"不支持的书签操作：{action}（可选 list / add / open / delete）"}
