"""Trilingual (EN / ZH / JA) zero-LLM fast-path dispatcher for unambiguous single-step commands."""

import itertools
import os
import re
from typing import Any

from .catalog import APP_ALIASES, COMMON_SITES, USER_FOLDER_NAMES
from .i18n import detect_lang, t

_FIXED_PUNCTUATION = " \t\r\n,，。.!！?？;；:：、)]}）】》」』>'\""
_CJK_SPACE_RE = re.compile(r"(?<=[^\x00-\x7f])\s+|\s+(?=[^\x00-\x7f])")


def _fixed_command_key(text):
    key = re.sub(r"\s+", " ", text.casefold().strip(_FIXED_PUNCTUATION))
    for prefix in ("please ", "请", "帮我"):
        if key.startswith(prefix):
            key = key[len(prefix):].lstrip()
            break
    if key.endswith("ください"):
        key = key[:-4].rstrip()
    key = _CJK_SPACE_RE.sub("", key)
    return key.strip(_FIXED_PUNCTUATION)


def _phrases(joiner, *groups):
    return [_fixed_command_key(joiner.join(p for p in parts if p)) for parts in itertools.product(*groups)]


def _build_fixed_commands():
    ja_show = ("", "教えて", "見せて", "表示", "確認", "表示して", "確認して",
               "を教えて", "を見せて", "を表示", "を確認", "を表示して", "を確認して")
    ja_list = ("一覧", "表示", "見せて", "確認", "を一覧", "を表示", "を見せて", "を確認",
               "を一覧して", "を表示して", "を確認して")
    ja_saf = ("", "safari", "safariの")
    specs = (
        ("bookmarks", {"action": "list"}, [
            _phrases("", ("列出", "查看", "看看"), ("", "我的"), ("", "全部", "所有"), ("书签", "收藏")),
            _phrases(" ", ("list", "show", "view"), ("", "all"), ("", "my"), ("bookmark", "bookmarks")),
            _phrases("", ("", "すべての", "ローカル"), ("ブックマーク",), ja_list),
        ]),
        ("clipboard", {"action": "read"}, [
            _phrases("", ("读取", "查看", "看看"), ("剪贴板",)),
            _phrases(" ", ("read", "show", "get", "view", "check"), ("", "my", "the"), ("clipboard",)),
            _phrases("", ("クリップボード",), (
                "", "読んで", "読み込んで", "見せて", "表示", "確認", "表示して", "確認して",
                "を読んで", "を読み込んで", "を見せて", "を表示", "を確認", "を表示して", "を確認して",
            )),
        ]),
        ("browser_tabs", {"action": "current"}, [
            _phrases("", ("", "查看", "看看"), ("", "safari"),
                     ("当前", "现在", "现在的", "现在正在看", "现在正在看的"), ("网页", "页面", "标签", "标签页")),
            _phrases(" ", ("", "show", "get", "what's", "whats", "what is"),
                     ("", "my", "the"), ("current", "active"), ("", "safari"), ("tab", "page")),
            _phrases("", ja_saf, ("現在の", "今の", "開いている"), ("タブ", "ページ"), ja_show),
        ]),
        ("browser_tabs", {"action": "list"}, [
            _phrases("", ("列出", "查看", "看看"), ("", "safari"), ("", "所有", "全部"), ("标签页",)),
            _phrases(" ", ("list", "show", "view"), ("", "all"), ("", "safari"), ("tabs",)),
            _phrases("", ja_saf, ("", "すべての", "開いている"), ("タブ",),
                     ("一覧", "表示", "見せて", "を一覧", "を表示", "を見せて", "を一覧して", "を表示して")),
        ]),
        ("bookmarks", {"action": "add", "url": "current"}, [
            _phrases("", ("收藏",), ("", "safari"), ("当前", "这个"), ("网页", "页面", "标签", "标签页")),
            _phrases(" ", ("bookmark",), ("", "the"), ("current", "this", "active"), ("tab", "page")),
            _phrases("", ja_saf, ("現在の", "今の", "この"), ("タブ", "ページ"),
                     ("をブックマーク", "をブックマークして", "をブックマークに追加", "をブックマークに追加して")),
        ]),
        ("finder", {"action": "selection"}, [
            _phrases("", ("", "查看", "看看", "列出"), ("访达", "finder"), ("", "当前"),
                     ("选中",), ("", "了什么", "的文件", "的项目")),
            _phrases(" ", ("", "show", "get", "list", "what's", "whats", "what is"),
                     ("", "currently"), ("", "my", "the"),
                     ("finder selection", "selected file in finder", "selected files in finder",
                      "selected item in finder", "selected items in finder")),
            _phrases("", ("finder", "ファインダー"), ("", "で", "の"), ("選択中",),
                     ("", "のファイル", "の項目"), ja_show),
        ]),
        ("apple_shortcuts", {"action": "list"}, [
            _phrases("", ("列出", "查看", "看看"), ("", "我的"), ("", "全部", "所有"),
                     ("", "apple"), ("快捷指令", "快捷指令列表")),
            _phrases(" ", ("list", "show", "view"), ("", "all"), ("", "my"), ("", "apple"), ("shortcut", "shortcuts")),
            _phrases("", ("", "すべての", "マイ"), ("ショートカット",), ja_list),
        ]),
        ("app_control", {"action": "list"}, [
            _phrases("", ("", "查看", "看看", "列出"), ("", "当前", "现在"), ("", "在", "正在"),
                     ("运行",), ("", "哪些", "什么", "中的"), ("软件", "应用", "程序")),
            _phrases(" ", ("list", "show", "what are"), ("", "the"), ("running app", "running apps", "running applications")),
            _phrases("", ("", "現在"), ("起動中", "実行中"), ("のアプリ",),
                     ("", "一覧", "教えて", "表示", "見せて", "を教えて", "を表示", "を見せて", "を表示して")),
        ]),
        ("mac_system_control", {"action": "dark_mode"}, [
            _phrases("", ("", "一键"), ("切换",), ("深色", "浅色", "暗黑", "亮色"), ("", "模式")),
            _phrases(" ", ("toggle",), ("dark", "light"), ("mode",)),
            _phrases("", ("ダークモード", "ライトモード"), ("切替", "切り替え", "切り替えて", "を切り替え", "を切り替えて")),
        ]),
        ("mac_system_control", {"action": "get_volume"}, [
            _phrases("", ("", "查看", "看看", "查一下", "查询"), ("", "当前", "现在"),
                     ("", "系统"), ("音量",), ("", "是多少", "多大")),
            _phrases(" ", ("check", "get", "show", "what's", "whats", "what is"),
                     ("", "my", "the"), ("", "current", "system"), ("volume",)),
            _phrases("", ("", "現在", "現在の", "今", "今の"), ("", "システム"), ("音量",), (
                "", "は", "はいくつ", "はどれくらい", "は何%", "は何％",
                "教えて", "確認", "表示", "を教えて", "を確認", "を表示", "を確認して", "を表示して",
            )),
        ]),
    )
    table = {}
    for tool, args, groups in specs:
        for batch in groups:
            for key in batch:
                if key:
                    table.setdefault(key, (tool, args))
    return table


_FIXED_COMMANDS = _build_fixed_commands()

_LOCAL_EXTS = frozenset({
    "txt", "md", "py", "sh", "js", "ts", "pdf", "docx", "doc", "rtf", "ppt", "pptx",
    "xlsx", "html", "zip", "png", "jpg", "jpeg", "heic", "mp4", "csv", "json", "c", "cpp",
})
_JA_LOCAL_SUFFIXES = ("ファイル", "フォルダ", "ディレクトリ", "タブ", "動画", "ブックマーク")
_WEB_SUFFIXES = ("公式サイト", "サイト", "ページ", "官网", "网站", "网页", "网址")


class FastPath:
    """Explicit fast-path coordinator backed by shared runtime services."""

    def __init__(self, session: Any, runtime: Any, http: Any, tools: Any) -> None:
        self.session = session
        self.runtime = runtime
        self.http = http
        self.tools = tools

    # Parameterized single-step patterns across EN / ZH / JA (never hijack compound sentences)
    _FAST_OPEN_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:打开|访问|进入)\s*([^\s，。！？,]+)\s*[。！!]?"
        r"|(?:please\s+)?(?:open|visit|go\s+to|launch)\s+([^\s,.;!?]+(?:\s+[a-zA-Z0-9.\-+]+){0,2})\s*[.!]?"
        r"|([^\s，。！？,、]+?)\s*を?(?:開いて|開く|起動して|起動)(?:ください)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_CLOSE_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:关闭|退出)\s*([^\s，。！？,]+)\s*[。！!]?"
        r"|(?:please\s+)?(?:close|quit)\s+([a-zA-Z0-9\u4e00-\u9fff][a-zA-Z0-9\u4e00-\u9fff .\-+]{0,36}?)\s*[.!]?"
        r"|([^\s，。！？,、]+?)\s*を?(?:閉じて|閉じる|終了して|終了)(?:ください)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_BARE_URL_RE = re.compile(
        r"^(?:https?://\S+"
        r"|www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)+(?:/\S*)?"
        r"|[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.(?:com|cn|org|net|io|edu|gov|dev|ai|co|app|me|tv|jp|uk|de|fr|gg|xyz|cc|info)(?:/\S*)?)$",
        re.I,
    )
    _FAST_EMBEDDED_URL_RE = re.compile(
        r"(https?://[^\s，。、；！？]+|www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)+(?:/[^\s，。、；！？]*)?)",
        re.I,
    )
    _FAST_URL_NO_FAST_RE = re.compile(
        r"看看|介绍|总结|概括|抓取|读取|分析|提取|查|搜|正则|顺便|并|一下里面|内容|什么|"
        r"要約|まとめ|読んで|読み込|取得|抽出|分析|調べ|検索|正規表現|中身|内容|"
        r"\b(?:and|summarize|summary|fetch|read|extract|regex|analyze|check|about|what|scrape)\b",
        re.I,
    )
    _EN_COMPLEX_WORDS = frozenset({
        "and", "then", "to", "for", "with", "from", "in", "on", "of", "the", "my",
        "a", "an", "this", "that", "summarize", "summary", "read", "search", "find",
        "check", "show", "convert", "merge", "split", "ocr", "extract", "file", "folder",
        "document", "pdf", "slide", "slides", "page", "pages", "video", "videos", "channel",
    })

    def _open_url(self, url, lang, candidates=False):
        result = self.tools.execute_tool("open_url", {"url": url})
        if not result.get("ok"):
            return None if candidates else result.get("error")
        target = result.get("url", url) if candidates else url
        reply = t("fast_opened", lang, target=target)
        if candidates:
            others = [item for item in result.get("candidates") or [] if item.get("url") != target][:2]
            if others:
                separator = "：" if lang == "zh" else ": "
                reply += t("fast_other_cands", lang) + "\n".join(
                    f"- {item['title']}{separator}{item['url']}" for item in others
                )
        return reply

    @staticmethod
    def _strip_app_suffix(target):
        if target.endswith("アプリ"):
            return target[:-3].strip()
        return re.sub(r"\s+app$", "", target, flags=re.I).strip()

    def _open_target(self, target, lang):
        words = target.lower().split()
        if len(words) > 1 and any(word in self._EN_COMPLEX_WORDS for word in words):
            return None
        explicit_web = target.endswith(_WEB_SUFFIXES)
        if re.search(r"\s+(?:website|site)$", target, re.I):
            explicit_web = True
            target = re.sub(r"\s+(?:website|site)$", "", target, flags=re.I).strip()
        elif target.endswith(("公式サイト", "サイト", "ページ")):
            for sfx in ("公式サイト", "サイト", "ページ"):
                if target.endswith(sfx):
                    target = target[:-len(sfx)].strip()
                    break
        else:
            target = self._strip_app_suffix(target)

        alias = target.lower().replace(" ", "")
        ext = os.path.splitext(target)[1].lstrip(".").lower()
        if (
            not target or "的" in target or "の" in target or "/" in target or target.startswith("~")
            or target in USER_FOLDER_NAMES or target.lower() in {"desktop", "downloads", "documents", "pictures", "movies"}
            or target.endswith(_JA_LOCAL_SUFFIXES)
            or os.path.exists(os.path.join(self.runtime.root, target))
            or ext in _LOCAL_EXTS
        ):
            return None

        if not target.lower().endswith(".app"):
            clean = self.tools.handlers._strip_site_suffix(target)
            url = self.http._normalize_url(target) or self.http._normalize_url(clean)
            if url and (
                target.lower() in COMMON_SITES or clean.lower() in COMMON_SITES
                or target.startswith(("http://", "https://")) or "." in target
            ):
                return self._open_url(url, lang)
        if not explicit_web and (alias in APP_ALIASES or self.tools.handlers._find_app(target)):
            result = self.tools.execute_tool("app_control", {"action": "open", "name": target})
            if result.get("ok"):
                return t("fast_opened", lang, target=self.tools.handlers._resolve_app_alias(target))
            return result.get("error")
        if not target.lower().endswith(".app") and len(target) >= 2:
            return self._open_url(target, lang, candidates=True)
        return None

    def _close_target(self, target, lang):
        target = self._strip_app_suffix(target)
        alias = target.lower().replace(" ", "")
        if alias not in APP_ALIASES and not self.tools.handlers._find_app(target):
            return None
        result = self.tools.execute_tool("app_control", {"action": "close", "name": target})
        if result.get("ok"):
            return t("fast_closed", lang, target=self.tools.handlers._resolve_app_alias(target))
        return result.get("error")

    def _command_reply(self, tool, args, result, lang):
        error = result.get("error")
        if error and tool != "bookmarks":
            return error
        if tool == "bookmarks":
            if args["action"] == "add":
                return error or t("fast_bookmarked", lang, name=result.get("name", ""), url=result.get("url", ""))
            items = result.get("bookmarks") or []
            if not items:
                return t("fast_no_bookmarks", lang)
            sep = "：" if lang == "zh" else ": "
            return t("fast_bookmarks_hdr", lang, n=len(items)) + "\n".join(
                f"- {item['name']}{sep}{item['url']}" for item in items
            )
        if tool == "clipboard":
            return result["content"] or t("fast_clipboard_empty", lang)
        if tool == "browser_tabs":
            if args["action"] == "current":
                return t("fast_current_tab", lang, title=result.get("title") or t("fast_untitled", lang), url=result["url"])
            tabs = result.get("tabs") or []
            if not tabs:
                return t("fast_no_tabs", lang)
            untitled = t("fast_untitled", lang)
            lines = [f"{'*' if tab['active'] else ' '} #{tab['index']} {tab['title'] or untitled} — {tab['url']}"
                     for tab in tabs[:30]]
            return t("fast_tabs_hdr", lang, n=len(tabs)) + "\n".join(lines)
        if tool == "finder":
            items = result.get("selected") or []
            if not items:
                folder = result.get("current_folder") or ""
                return t("fast_finder_empty_in", lang, folder=folder) if folder else t("fast_finder_empty", lang)
            lines = [f"- {item['display_path']}{'/' if item.get('is_dir') else ''}" for item in items[:30]]
            return t("fast_finder_hdr", lang, n=len(items)) + "\n".join(lines)
        if tool == "apple_shortcuts":
            items = result.get("shortcuts") or []
            return (t("fast_shortcuts_hdr", lang, n=len(items)) + "\n".join(f"- {name}" for name in items[:50])
                    if items else t("fast_shortcuts_empty", lang))
        if args["action"] == "list":
            apps = result.get("apps") or []
            lines = [f"{'*' if app.get('frontmost') else '-'} {app['name']}{' (hidden)' if app.get('hidden') else ''}"
                     for app in apps[:40]]
            return t("fast_running_apps_hdr", lang, n=len(apps), front=result.get("frontmost") or "-") + "\n".join(lines)
        if args["action"] == "dark_mode":
            return t("fast_dark_mode_on" if result.get("dark_mode") else "fast_dark_mode_off", lang)
        key = "fast_volume_muted" if result.get("muted") else "fast_volume"
        return t(key, lang, vol=result.get("volume", 0))

    @staticmethod
    def _dark_mode_args(text):
        low = text.lower()
        light = (
            "浅色" in text or "亮色" in text or ("light" in low and "toggle" not in low)
            or ("ライト" in text and "切替" not in text and "切り替え" not in text)
        )
        return {"action": "dark_mode", "mode": "light" if light else "toggle"}

    def _try_fast_path(self, user_text):
        """Handle clear single-step commands without sending them to the model."""
        text = user_text.strip()
        if not text:
            return None
        lang = detect_lang(text, self.session.lang_pref)
        self.session.active_lang = lang
        suffixes = ")>].,;:'\"!?。！；】》」』"
        stripped = text.rstrip(suffixes)
        if (len(stripped) <= 2048 and " " not in stripped and self._FAST_BARE_URL_RE.match(stripped)
                and not os.path.exists(os.path.join(self.runtime.root, stripped))):
            url = self.http._normalize_url(stripped)
            if url:
                return self._open_url(url, lang)

        if len(text) <= 300 and not self._FAST_URL_NO_FAST_RE.search(text):
            match = self._FAST_EMBEDDED_URL_RE.search(text)
            opener = r"打开|访问|进入|直达|跳转|開いて|開く|\b(?:open|visit|go\s+to|launch)\b"
            if match and re.search(opener, text, re.I):
                url = self.http._normalize_url(match.group(1).rstrip(suffixes))
                if url:
                    return self._open_url(url, lang)

        if len(text) > 80:
            return None
        match = self._FAST_OPEN_RE.match(text)
        if match:
            reply = self._open_target(next(part for part in match.groups() if part).strip(), lang)
            if reply is not None:
                return reply
        match = self._FAST_CLOSE_RE.match(text)
        if match:
            reply = self._close_target(next(part for part in match.groups() if part).strip(), lang)
            if reply is not None:
                return reply
        hit = _FIXED_COMMANDS.get(_fixed_command_key(text))
        if hit:
            tool, args = hit
            command_args = self._dark_mode_args(text) if args["action"] == "dark_mode" else args
            result = self.tools.execute_tool(tool, command_args)
            return self._command_reply(tool, command_args, result, lang)
        return None
