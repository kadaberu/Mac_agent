"""Trilingual (EN / ZH / JA) zero-LLM fast-path dispatcher for unambiguous single-step commands."""

import os
import re
from typing import Any, Optional

from .config import APP_ALIASES, COMMON_SITES, USER_FOLDER_NAMES
from .i18n import detect_lang, t


class FastPathMixin:
    # 单步确定性指令快车道正则（中/英/日三语均不走大模型，~20ms 直达，绝不误拦截复合句）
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
    _FAST_BOOKMARKS_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:列出|查看|看看)(?:我的)?(?:全部|所有)?(?:书签|收藏)\s*[。！!]?"
        r"|(?:please\s+)?(?:list|show|view)\s+(?:all\s+)?(?:my\s+)?bookmarks?\s*[.!]?"
        r"|(?:すべての|ローカル)?ブックマーク(?:一覧|を?(?:表示|見せて|確認|一覧)(?:して)?(?:ください)?)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_CLIPBOARD_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:读取|查看|看看)剪贴板\s*[。！!]?"
        r"|(?:please\s+)?(?:read|show|get|view|check)\s+(?:my\s+|the\s+)?clipboard\s*[.!]?"
        r"|クリップボード(?:を?(?:読んで|読み込(?:んで)?|見せて|表示(?:して)?|確認(?:して)?)(?:ください)?)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_CURRENT_TAB_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:查看|看看)?(?:Safari)?(?:当前|现在(?:正在看)?的?)(?:网页|页面|标签页?)\s*[。！!？?]?"
        r"|(?:please\s+)?(?:show|get|what'?s?)?\s*(?:my\s+|the\s+)?(?:current|active)\s+(?:safari\s+)?(?:tab|page)\s*[.!?]?"
        r"|(?:Safariの?)?(?:現在の|今の|開いている)(?:タブ|ページ)(?:を?(?:教えて|見せて|表示(?:して)?|確認(?:して)?)(?:ください)?)?\s*[。！!？?]?)$",
        re.I,
    )
    _FAST_LIST_TABS_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:列出|查看|看看)(?:Safari)?(?:所有|全部)?标签页\s*[。！!]?"
        r"|(?:please\s+)?(?:list|show|view)\s+(?:all\s+)?(?:safari\s+)?tabs\s*[.!]?"
        r"|(?:Safariの?)?(?:すべての|開いている)?タブ(?:一覧|を?(?:一覧|表示|見せて)(?:して)?(?:ください)?)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_BOOKMARK_CUR_RE = re.compile(
        r"^(?:(?:请|帮我)?收藏(?:Safari)?(?:当前|这个)(?:网页|页面|标签页?)\s*[。！!]?"
        r"|(?:please\s+)?bookmark\s+(?:the\s+)?(?:current|this|active)\s+(?:tab|page)\s*[.!]?"
        r"|(?:Safariの?)?(?:現在の|今の|この)(?:タブ|ページ)をブックマーク(?:して|に追加(?:して)?)?(?:ください)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_FINDER_SEL_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:查看|看看|列出)?(?:访达|Finder)(?:当前)?选中(?:了什么|的文件|的项目)?\s*[。！!？?]?"
        r"|(?:please\s+)?(?:show|get|list|what'?s?|what\s+is)?\s*(?:currently\s+)?(?:my\s+|the\s+)?(?:finder\s+selection|selected\s+(?:files?|items?)\s+in\s+finder)\s*[.!?]?"
        r"|(?:Finder|ファインダー)(?:で|の)?選択中(?:のファイル|の項目)?(?:を?(?:教えて|見せて|表示|確認)(?:して)?(?:ください)?)?\s*[。！!？?]?)$",
        re.I,
    )
    _FAST_SHORTCUTS_LIST_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:列出|查看|看看)(?:我的)?(?:全部|所有)?(?:Apple)?快捷指令(?:列表)?\s*[。！!]?"
        r"|(?:please\s+)?(?:list|show|view)\s+(?:all\s+)?(?:my\s+)?(?:apple\s+)?shortcuts?\s*[.!]?"
        r"|(?:すべての|マイ)?ショートカット(?:一覧|を?(?:一覧|表示|見せて|確認)(?:して)?(?:ください)?)?\s*[。！!]?)$",
        re.I,
    )
    _FAST_RUNNING_APPS_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:查看|看看|列出)?(?:当前|现在)?(?:在|正在)?运行(?:哪些|什么|中的)?(?:软件|应用|程序)\s*[。！!？?]?"
        r"|(?:please\s+)?(?:list|show|what\s+are)\s+(?:the\s+)?running\s+apps?\s*[.!?]?"
        r"|(?:現在)?(?:起動中|実行中)のアプリ(?:一覧|を?(?:教えて|表示|見せて)(?:して)?(?:ください)?)?\s*[。！!？?]?)$",
        re.I,
    )
    _FAST_DARK_MODE_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:一键)?切换(?:深色|浅色|暗黑|亮色)(?:模式)?\s*[。！!]?"
        r"|(?:please\s+)?toggle\s+(?:dark|light)\s+mode\s*[.!]?"
        r"|(?:ダークモード|ライトモード)(?:を?切り替え(?:て)?(?:ください)?|切替)\s*[。！!]?)$",
        re.I,
    )
    _FAST_VOLUME_GET_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:查看|看看|查一下|查询)?(?:当前|现在)?(?:系统)?音量(?:是多少|多大)?\s*[。！!？?]?"
        r"|(?:please\s+)?(?:check|get|show|what(?:'s|\s+is))\s+(?:my\s+|the\s+)?(?:current\s+|system\s+)?volume\s*[.!?]?"
        r"|(?:現在の?|今の?)?(?:システム)?音量(?:は(?:いくつ|どれくらい|何％|何%)?|を?(?:教えて|確認|表示)(?:して)?(?:ください)?)?\s*[。！!？?]?)$",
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

    def _try_fast_path(self, user_text):
        """对极简、零歧义的中/英/日三语只读/开关命令与完整网址走零模型直连快车道（~15~20ms 响应）。"""
        text = user_text.strip()
        if not text:
            return None
        lang = detect_lang(text, self.lang_pref)
        self.active_lang = lang

        # 0) 纯完整网址 / 域名直达
        stripped_url = text.rstrip(")>].,;:'\"!?。！；】》」』")
        if (
            len(stripped_url) <= 2048
            and " " not in stripped_url
            and self._FAST_BARE_URL_RE.match(stripped_url)
            and not os.path.exists(os.path.join(self.root, stripped_url))
        ):
            norm_url = self._normalize_url(stripped_url)
            if norm_url:
                res = self.execute_tool("open_url", {"url": norm_url})
                if res.get("ok"):
                    return t("fast_opened", lang, target=norm_url)
                return res.get("error")

        # 0.5) Short pure-open sentence containing a full http(s):// or www. URL
        if len(text) <= 300 and not self._FAST_URL_NO_FAST_RE.search(text):
            emb = self._FAST_EMBEDDED_URL_RE.search(text)
            if emb and re.search(r"打开|访问|进入|直达|跳转|開いて|開く|\b(?:open|visit|go\s+to|launch)\b", text, re.I):
                raw_u = emb.group(1).rstrip(")>].,;:'\"!?。！；】》」』")
                norm_url = self._normalize_url(raw_u)
                if norm_url:
                    res = self.execute_tool("open_url", {"url": norm_url})
                    if res.get("ok"):
                        return t("fast_opened", lang, target=norm_url)
                    return res.get("error")

        if len(text) > 80:
            return None

        m = self._FAST_OPEN_RE.match(text)
        if m:
            target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            words_low = target.lower().split()
            if len(words_low) > 1 and any(w in self._EN_COMPLEX_WORDS for w in words_low):
                return None
            explicit_web = bool(re.search(r"(?:官网|网站|网页|网址|公式サイト|サイト|ページ)$", target))
            if re.search(r"\s+(?:website|site)$", target, re.I):
                explicit_web = True
                target = re.sub(r"\s+(?:website|site)$", "", target, flags=re.I).strip()
            elif re.search(r"(?:公式サイト|サイト|ページ)$", target):
                target = re.sub(r"(?:公式サイト|サイト|ページ)$", "", target).strip()
            elif re.search(r"\s+app$", target, re.I):
                target = re.sub(r"\s+app$", "", target, flags=re.I).strip()
            elif target.endswith("アプリ"):
                target = target[:-3].strip()

            alias_key = target.lower().replace(" ", "")
            looks_local_or_complex = (
                not target
                or "的" in target
                or "の" in target
                or "/" in target
                or target.startswith("~")
                or target in USER_FOLDER_NAMES
                or target.lower() in {"desktop", "downloads", "documents", "pictures", "movies"}
                or bool(re.search(r"(?:ファイル|フォルダ|ディレクトリ|タブ|動画|ブックマーク)$", target))
                or os.path.exists(os.path.join(self.root, target))
                or bool(re.search(
                    r"\.(?:txt|md|py|sh|js|ts|pdf|docx|doc|rtf|ppt|pptx|xlsx|html|zip|png|jpg|jpeg|heic|mp4|csv|json|c|cpp)$",
                    target,
                    re.I,
                ))
            )
            if not looks_local_or_complex:
                if not target.lower().endswith(".app"):
                    clean_target = self._strip_site_suffix(target)
                    norm_url = self._normalize_url(target) or self._normalize_url(clean_target)
                    if norm_url and (
                        target.lower() in COMMON_SITES
                        or clean_target.lower() in COMMON_SITES
                        or target.startswith(("http://", "https://"))
                        or "." in target
                    ):
                        res = self.execute_tool("open_url", {"url": norm_url})
                        if res.get("ok"):
                            return t("fast_opened", lang, target=norm_url)
                        return res.get("error")
                if not explicit_web and (alias_key in APP_ALIASES or self._find_app(target)):
                    res = self.execute_tool("app_control", {"action": "open", "name": target})
                    if res.get("ok"):
                        app_label = self._resolve_app_alias(target)
                        return t("fast_opened", lang, target=app_label)
                    return res.get("error")
                if not target.lower().endswith(".app") and len(target) >= 2:
                    res = self.execute_tool("open_url", {"url": target})
                    if res.get("ok"):
                        url = res.get("url", target)
                        msg = t("fast_opened", lang, target=url)
                        cands = res.get("candidates") or []
                        others = [c for c in cands if c.get("url") != url][:2]
                        if others:
                            hdr = t("fast_other_cands", lang)
                            sep = "：" if lang == "zh" else ": "
                            msg += hdr + "\n".join(f"- {c['title']}{sep}{c['url']}" for c in others)
                        return msg

        m = self._FAST_CLOSE_RE.match(text)
        if m:
            target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            target = re.sub(r"\s+app$", "", target, flags=re.I).strip()
            if target.endswith("アプリ"):
                target = target[:-3].strip()
            alias_key = target.lower().replace(" ", "")
            if alias_key in APP_ALIASES or self._find_app(target):
                res = self.execute_tool("app_control", {"action": "close", "name": target})
                if res.get("ok"):
                    app_label = self._resolve_app_alias(target)
                    return t("fast_closed", lang, target=app_label)
                return res.get("error")

        if self._FAST_BOOKMARKS_RE.match(text):
            res = self.execute_tool("bookmarks", {"action": "list"})
            bms = res.get("bookmarks") or []
            if not bms:
                return t("fast_no_bookmarks", lang)
            sep = "：" if lang == "zh" else ": "
            lines = [f"- {b['name']}{sep}{b['url']}" for b in bms]
            return t("fast_bookmarks_hdr", lang, n=len(bms)) + "\n".join(lines)

        if self._FAST_CLIPBOARD_RE.match(text):
            res = self.execute_tool("clipboard", {"action": "read"})
            if "error" in res:
                return res["error"]
            if res["content"]:
                return res["content"]
            return t("fast_clipboard_empty", lang)

        if self._FAST_CURRENT_TAB_RE.match(text):
            res = self.execute_tool("browser_tabs", {"action": "current"})
            if "error" in res:
                return res["error"]
            title = res.get("title") or t("fast_untitled", lang)
            return t("fast_current_tab", lang, title=title, url=res["url"])

        if self._FAST_LIST_TABS_RE.match(text):
            res = self.execute_tool("browser_tabs", {"action": "list"})
            if "error" in res:
                return res["error"]
            tabs = res.get("tabs") or []
            if not tabs:
                return t("fast_no_tabs", lang)
            untitled = t("fast_untitled", lang)
            lines = [
                f"{'*' if tb['active'] else ' '} #{tb['index']} {tb['title'] or untitled} — {tb['url']}"
                for tb in tabs[:30]
            ]
            return t("fast_tabs_hdr", lang, n=len(tabs)) + "\n".join(lines)

        if self._FAST_BOOKMARK_CUR_RE.match(text):
            res = self.execute_tool("bookmarks", {"action": "add", "url": "current"})
            if "error" in res:
                return res["error"]
            return t("fast_bookmarked", lang, name=res.get("name", ""), url=res.get("url", ""))

        if self._FAST_FINDER_SEL_RE.match(text):
            res = self.execute_tool("finder", {"action": "selection"})
            if "error" in res:
                return res["error"]
            items = res.get("selected") or []
            if not items:
                folder = res.get("current_folder") or ""
                if folder:
                    return t("fast_finder_empty_in", lang, folder=folder)
                return t("fast_finder_empty", lang)
            lines = [
                f"- {it['display_path']}{'/' if it.get('is_dir') else ''}"
                for it in items[:30]
            ]
            return t("fast_finder_hdr", lang, n=len(items)) + "\n".join(lines)

        if self._FAST_SHORTCUTS_LIST_RE.match(text):
            res = self.execute_tool("apple_shortcuts", {"action": "list"})
            if "error" in res:
                return res["error"]
            scs = res.get("shortcuts") or []
            if not scs:
                return t("fast_shortcuts_empty", lang)
            lines = [f"- {name}" for name in scs[:50]]
            return t("fast_shortcuts_hdr", lang, n=len(scs)) + "\n".join(lines)

        if self._FAST_RUNNING_APPS_RE.match(text):
            res = self.execute_tool("app_control", {"action": "list"})
            if "error" in res:
                return res["error"]
            apps = res.get("apps") or []
            lines = [
                f"{'*' if a.get('frontmost') else '-'} {a['name']}{' (hidden)' if a.get('hidden') else ''}"
                for a in apps[:40]
            ]
            return t("fast_running_apps_hdr", lang, n=len(apps), front=res.get("frontmost") or "-") + "\n".join(lines)

        if self._FAST_DARK_MODE_RE.match(text):
            low_t = text.lower()
            if "浅色" in text or "亮色" in text or ("light" in low_t and "toggle" not in low_t) or ("ライト" in text and "切替" not in text and "切り替え" not in text):
                dm_mode = "light"
            else:
                dm_mode = "toggle"
            res = self.execute_tool("mac_system_control", {"action": "dark_mode", "mode": dm_mode})
            if "error" in res:
                return res["error"]
            return t("fast_dark_mode_on" if res.get("dark_mode") else "fast_dark_mode_off", lang)

        if self._FAST_VOLUME_GET_RE.match(text):
            res = self.execute_tool("mac_system_control", {"action": "get_volume"})
            if "error" in res:
                return res["error"]
            vol = res.get("volume", 0)
            key = "fast_volume_muted" if res.get("muted") else "fast_volume"
            return t(key, lang, vol=vol)

        return None


class FastPath(FastPathMixin):
    """Explicit fast-path coordinator backed by shared runtime services."""

    def __init__(
        self,
        session: Any,
        runtime: Any,
        http: Any,
        tools: Any,
        compatibility_owner: Optional[Any] = None,
    ) -> None:
        self.session = session
        self.runtime = runtime
        self.http = http
        self.tools = tools
        self.compatibility_owner = compatibility_owner

    def __getattr__(self, name: str) -> Any:
        owner = self.__dict__.get("compatibility_owner")
        if owner is not None:
            override = getattr(owner, "__dict__", {}).get(name)
            if override is not None:
                return override
        if name == "lang_pref":
            return self.session.lang_pref
        if name == "active_lang":
            return self.session.active_lang
        if name == "root":
            return self.runtime.root
        if name == "execute_tool":
            return self.tools.execute_tool
        if name == "_normalize_url":
            return self.http._normalize_url
        handlers = getattr(self.tools, "handlers", None)
        if handlers is not None and name in {
            "_strip_site_suffix", "_find_app", "_resolve_app_alias",
        }:
            return getattr(handlers, name)
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "active_lang" and "session" in self.__dict__:
            self.session.active_lang = value
            return
        object.__setattr__(self, name, value)


__all__ = ["FastPath", "FastPathMixin"]
