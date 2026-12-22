"""Intent routing, anti-hallucination guards, and pair-safe history trimming."""

import json
import re
import sys
from typing import Any, Callable, List, Optional

from .config import CHAT_MAX_TOTAL_CHARS, CORE_TOOL_NAMES, MAX_TOTAL_CHARS, TOOL_PACKS
from .i18n import t
from .schemas import TOOLS
from .session import SessionState

_TOOL_TAGS = ("<tool_call>", "</tool_call>")

# One list of literal terms per load_tools pack. Keep short English words whole
# even next to CJK text (e.g. "PDFを結合"), without matching "app" in "happy".
TOOL_PACK_KEYWORDS = {
    "files": (
        "file files folder folders directory read scan find write move copy delete rename replace "
        "spotlight regex archive zip backup script txt md py json csv "
        "文件 檔案 目录 目錄 桌面 脚本 腳本 全盘 全碟 读取 讀取 修改 写入 寫入 复制 複製 删除 刪除 "
        "移动 移動 改名 正则 正則 替换 取代 压缩 壓縮 备份 備份 "
        "ファイル フォルダ デスクトップ スポットライト 読んで 書き込 移動 コピー 削除 置換 圧縮 バックアップ"
    ).split(),
    "documents": (
        "pdf pdfs doc docx document documents ppt pptx slides word excel xlsx rtf ocr convert resize image png jpg "
        "文档 文檔 課件 课件 表格 图片 圖片 照片 识别 辨識 合并 合併 拆分 转换 轉換 "
        "書類 資料 スライド 画像 文字認識 変換 結合 分割 リサイズ"
    ).split(),
    "safari": (
        "safari browser tab tabs history bookmark bookmarks 标签页 標籤頁 分頁 浏览历史 瀏覽記錄 书签 書籤 "
        "サファリ タブ 履歴 ブックマーク"
    ).split(),
    "web": (
        "http https www web website url link github google bing search open fetch download weather news "
        "stock stocks price exchange currency latest "
        "网页 網頁 网站 網站 官网 官網 搜索 搜尋 搜一下 检索 檢索 查查 打开 開啟 下載 下载 天气 天氣 "
        "新闻 新聞 汇率 匯率 兑换 兌換 股票 股价 股價 最新 "
        "検索 調べ サイト ウェブ ダウンロード 天気 ニュース 為替 株価"
    ).split(),
    "video": (
        "video videos youtube bilibili channel creator play 视频 視頻 影片 播放 频道 頻道 博主 up主 油管 b站 "
        "動画 再生 チャンネル ユーチューブ"
    ).split(),
    "system": (
        "app apps launch quit window windows tile fullscreen volume mute notify awake sleep battery disk cpu "
        "wifi screenshot capture clipboard remember "
        "应用 應用 软件 軟體 关闭 關閉 窗口 視窗 分屏 半屏 全屏 全螢幕 音量 静音 靜音 深色模式 休眠 "
        "电量 電量 磁盘 磁碟 截图 截圖 截屏 截一下屏 剪贴板 剪貼簿 记住 記住 "
        "アプリ 起動 開いて ウィンドウ 全画面 ダークモード スリープ バッテリー スクショ "
        "スクリーンショット クリップボード 覚えて"
    ).split() + ["on the left", "on the right", "dark mode", "light mode", "system status", "wi-fi"],
    "apple": (
        "finder note notes remind reminder reminders calendar schedule meeting shortcut shortcuts "
        "访达 訪達 选中 選取 备忘录 備忘錄 笔记 筆記 提醒 待办 待辦 日历 日曆 行事曆 日程 会议 會議 快捷指令 捷徑 "
        "ファインダー 選択中 メモ リマインダー カレンダー 予定 ショートカット"
    ).split(),
}


def _matched_packs(user_text):
    text = user_text.casefold()
    words = set(re.findall("[a-z0-9]+", text))
    for pack, terms in TOOL_PACK_KEYWORDS.items():
        if any(term in (words if term.isascii() and term.isalnum() else text) for term in terms):
            yield pack


class GuardRouter:
    """Intent routing, anti-hallucination guards, and pair-safe history coordinator."""

    def __init__(
        self,
        session: "SessionState",
        registry: Any,
        recover_guard_claim: Optional[Callable[[str, str, str, List[str]], bool]] = None,
    ) -> None:
        self.session = session
        self.registry = registry
        self._recover_guard_claim_callback = recover_guard_claim

    _INCOMPLETE_RE = re.compile(
        r"(接下来|下一步|稍后|即将|待会).{0,30}(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成|调用|转换)"
        r"|(我们|我)(将|会)继续(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成|调用|转换)"
        r"|(现在|下面)(我将|我会)(执行|调用|运行|转换|删除)"
        r"|\b(?:next|now|then),?\s+i(?:'ll|\s+will|\s+am\s+going\s+to)\s+(?:run|execute|call|delete|remove|move|copy|create|write|open|search|scan|read|convert|merge|process)\b"
        r"|\bi(?:'ll|\s+will)\s+now\s+(?:run|execute|call|delete|move|copy|create|write|open|search|read|convert)\b"
        r"|(?:次に|これから|続いて|今から).{0,24}(?:実行|削除|移動|コピー|作成|書き込|開き|検索|読み込|変換|呼び出|処理)(?:します|いたします|していきます)",
        re.I,
    )
    _EXPLICIT_REFUSAL_RE = re.compile(
        r"(不支持|无法执行|不能执行|无法运行|不能运行|无权修改|禁止修改|不能修改|没有.{0,8}(终端|shell|命令行)"
        r"|\b(?:cannot|can'?t|unable\s+to|not\s+allowed\s+to|do\s+not\s+support|don'?t\s+have\s+shell)\b.{0,30}\b(?:execute|run|modify|write|delete|shell|terminal|sudo|rm)\b"
        r"|(?:実行できません|対応していません|変更できません|シェル.{0,8}ありません|許可されていません))",
        re.I,
    )
    _REFUSAL_RE = re.compile(
        r"(无法(直接)?访问|没有权限|权限不足|不能(访问|读取)|无法读取该(文件|路径)|系统目录(中)?，我"
        r"|\b(?:cannot|can'?t|unable\s+to|no\s+permission\s+to|don'?t\s+have\s+(?:access|permission)\s+to)\s+(?:access|read)\b"
        r"|(?:アクセスできません|読み取れません|読み込み権限がありません|権限が(?:ない|不足)))",
        re.I,
    )
    _MEDIA_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|imgur\.com|i\.imgur\.com")
    _OPEN_CLAIM_RE = re.compile(
        r"(打开了|已打开|已经打开|已在浏览器(中|里)?打开|已成功打开|成功打开|"
        r"跳转至|跳转到|打开该链接|为您打开|已.{0,10}打开"
        r"|\b(?:i\s+have|i'?ve)\s+(?:opened|launched|navigated\s+to)\b"
        r"|\b(?:opened|launched)\s+.{1,40}\s+(?:for\s+you|in\s+(?:your\s+)?(?:safari|browser))\b"
        r"|(?:ブラウザで)?開きました|起動しました|表示しました)",
        re.I,
    )
    _FIND_CLAIM_RE = re.compile(
        r"(最高播放量|播放量最高|搜索完成|这个视频(就是|是)|最新视频|找到了.*(视频|频道|博主|UP主|结果页|网站|网页)"
        r"|\b(?:i\s+have|i'?ve)\s+found\s+(?:the\s+)?(?:video|channel|website|page|results?)\b"
        r"|(?:動画|チャンネル|サイト|ページ)を見つけました)",
        re.I,
    )
    _PLAY_CLAIM_RE = re.compile(
        r"(已播放|正在播放|播放了|已开始播放|开始播放|为你播放|已在播放|已放"
        r"|\b(?:now\s+playing|i\s+have\s+started\s+playing|playing\s+.{1,40}\s+(?:on\s+youtube|on\s+bilibili|for\s+you))\b"
        r"|(?:動画を?)?再生(?:しました|しています|を開始しました))",
        re.I,
    )
    _GENERAL_CLAIM_RE = re.compile(r"(已经为你|已为你|\bi\s+have\s+done\s+that\s+for\s+you\b|完了しました)", re.I)

    def _has_recent_tools(self):
        return any(m.get("tool_calls") or m.get("role") == "tool" for m in self.session.messages[-6:])

    def _is_chat_turn(self, user_text):
        return self._select_tools(user_text) is None

    def _select_tools(self, user_text):
        """Return the initial schemas, or None for a lightweight chat turn."""
        if self.registry.context.runtime.use_full_tools:
            return list(TOOLS)
        names = {name for pack in _matched_packs(user_text) for name in TOOL_PACKS[pack]}
        if names:
            names.add("load_tools")
        elif self._has_recent_tools():
            names.update(CORE_TOOL_NAMES)
        else:
            return None
        return [tool for tool in TOOLS if tool["function"]["name"] in names]

    def _recover_unloaded_tools(self, tools, requested_names):
        """Load only the matching domain pack(s) when the model invokes an unmounted tool."""
        known = self.registry.registered_tool_names()
        real_missing = [n for n in requested_names if n in known]
        unknown = [n for n in requested_names if n and n not in known]
        if not real_missing:
            base = self.registry._merge_tool_names(tools, CORE_TOOL_NAMES)
            avail = ", ".join(t["function"]["name"] for t in base)
            hint = (
                f"Tool(s) {', '.join(unknown) or '(empty)'} do not exist. "
                f"Currently mounted tools: {avail}. Call load_tools(pack) for other domains "
                f"({', '.join(TOOL_PACKS)})."
            )
            return base, hint
        to_add = list(real_missing)
        matched_packs = []
        for pack_name, members in TOOL_PACKS.items():
            if any(n in members for n in real_missing):
                matched_packs.append(pack_name)
                to_add.extend(members)
        to_add.append("load_tools")
        updated = self.registry._merge_tool_names(tools, to_add)
        pack_label = f" (pack: {', '.join(matched_packs)})" if matched_packs else ""
        hint = f"Loaded requested tool(s): {', '.join(real_missing)}{pack_label}. Please call the tool again to continue."
        return updated, hint

    @staticmethod
    def _extract_raw_tool_calls(content, known_names):
        """Recover malformed text-embedded tool calls emitted by small models (e.g. `...{"name":...}</tool_call>`)."""
        text = content or ""
        if "{" not in text or '"name"' not in text:
            return []
        has_tag = "</tool_call>" in text or "<tool_call>" in text
        if not has_tag and not re.search(r'"arguments"\s*:', text):
            return []

        decoder = json.JSONDecoder()
        recovered = []
        spans = []
        pos = 0
        while pos < len(text):
            brace = text.find("{", pos)
            if brace < 0:
                break
            try:
                obj, end = decoder.raw_decode(text, brace)
            except json.JSONDecodeError:
                pos = brace + 1
                continue
            if (
                isinstance(obj, dict)
                and isinstance(obj.get("name"), str)
                and obj["name"] in known_names
                and ("arguments" in obj)
                and (isinstance(obj["arguments"], dict) or obj["arguments"] is None)
            ):
                recovered.append({
                    "function": {
                        "name": obj["name"],
                        "arguments": obj["arguments"] or {},
                    }
                })
                spans.append((brace, end))
                pos = end
            else:
                pos = brace + 1

        if not recovered:
            return []
        if not has_tag:
            # Without <tool_call> tags, only treat the output as a raw tool call if almost no prose surrounds the JSON.
            chunks = []
            cur = 0
            for s, e in spans:
                chunks.append(text[cur:s])
                cur = e
            chunks.append(text[cur:])
            leftover = re.sub(r"```(?:json)?|```|\s+", "", "".join(chunks))
            if len(leftover) > 24:
                return []
        return recovered

    @staticmethod
    def _leaks_tool_call(content):
        return any(tag in content for tag in _TOOL_TAGS)

    @classmethod
    def _split_stream_piece(cls, text):
        """Hold a possible tag across chunks. None stops output until the guard retries."""
        if cls._leaks_tool_call(text):
            return "", None
        start = text.rfind("<")
        if start >= 0 and any(tag.startswith(text[start:]) for tag in _TOOL_TAGS):
            return text[:start], text[start:]
        return text, ""

    @classmethod
    def _looks_fabricated(cls, content):
        """Detect fabricated tool-result JSON blocks or leaked <tool_call> tags in plain assistant text."""
        if cls._leaks_tool_call(content):
            return True
        if "```json" not in content and "```" not in content:
            return False
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
        if not match:
            return False
        try:
            data = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            return False
        if not isinstance(data, dict):
            return False
        return any(key in data for key in ("files", "dirs", "root", "ok", "cancelled", "action", "results"))

    @classmethod
    def _looks_incomplete(cls, content):
        if cls._EXPLICIT_REFUSAL_RE.search(content):
            return False
        return bool(cls._INCOMPLETE_RE.search(content))

    @classmethod
    def _looks_refusal(cls, content):
        return bool(cls._REFUSAL_RE.search(content))

    @classmethod
    def _looks_fabricated_media(cls, content):
        return bool(cls._MEDIA_RE.search(content))

    @staticmethod
    def _looks_link_dump(content, evidence_tools, user_text=""):
        """Detect replies that dump raw URLs after web search without summarizing the actual answer."""
        if "search_web" not in evidence_tools:
            return False
        if re.search(r"链接|网址|网站列表|给我几个网站|リンク|URL一覧|\b(?:urls?|links?)\b", user_text or "", re.I):
            return False
        urls = re.findall(r"https?://\S+", content or "")
        if len(urls) < 3:
            return False
        lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip()]
        if not lines:
            return False
        url_lines = sum(1 for ln in lines if "http://" in ln or "https://" in ln)
        if url_lines < 3 or (url_lines / len(lines)) < 0.6:
            return False
        # Strip links, list markers, and site prefixes to see if meaningful answer prose remains.
        stripped_lines = []
        for ln in lines:
            s = re.sub(r"\[[^\]]*\]\(https?://[^)]+\)", "", ln)
            s = re.sub(r"https?://\S+", "", s)
            s = re.sub(r"^\s*(?:\d+[.、)）]|[-*•])\s*", "", s)
            s = re.sub(r"\*\*[^*]{1,40}\*\*\s*[:：]?", "", s)
            if "http" in ln:
                s = re.sub(r"^[^:：]{1,32}[:：]\s*", "", s)
            s = re.sub(r"[\s:：\-—·，。,.]+", "", s)
            if s:
                stripped_lines.append(s)
        prose = "".join(stripped_lines)
        if re.search(
            r"\d+(?:\.\d+)?\s*(?:°C|℃|°F|度|元|块|円|港币|港元|美元|人民币|新币|日元|欧元|英镑|ドル|ユーロ|ポンド|%|点|USD|HKD|CNY|SGD|JPY|EUR|GBP|USDT)",
            prose,
            re.I,
        ):
            return False
        return len(prose) < 48

    @classmethod
    def _looks_claim_without_evidence(cls, content, evidence_tools):
        if cls._OPEN_CLAIM_RE.search(content):
            open_tools = {"open_url", "bookmarks", "finder", "app_control"}
            return not any(tool in evidence_tools for tool in open_tools)
        if cls._FIND_CLAIM_RE.search(content):
            find_tools = {"search_web", "search_video", "fetch_web", "lookup_creator"}
            return not any(tool in evidence_tools for tool in find_tools)
        if cls._PLAY_CLAIM_RE.search(content):
            return "search_video" not in evidence_tools
        if cls._GENERAL_CLAIM_RE.search(content):
            return not evidence_tools
        return False

    _WRITE_OR_SHELL_INTENT_RE = re.compile(
        r"写入|修改|清空|删除|覆写|覆盖|rm\b|sudo|终端|执行命令|命令行|shell|bash|write|modify|delete|clear",
        re.I,
    )

    def _is_full_chat(self, user_text, evidence_tools):
        """Tool exposure is independent of whether a reply needs action checks."""
        return self.registry.context.runtime.use_full_tools and not evidence_tools and not any(_matched_packs(user_text))

    def _build_response_guards(self, user_text, evidence_tools):
        """Return the ordered anti-hallucination guard checks for non-tool assistant replies."""
        if self._is_full_chat(user_text, evidence_tools):
            return [("protocol_leak", self._leaks_tool_call,
                     "Do not emit tool_call tags in plain text. Use native tool calling for actions.")]
        return [
            ("fabricated_json", self._looks_fabricated, (
                "Warning: you returned raw tool-like JSON or a </tool_call> tag in plain text without invoking a tool. "
                "Invoke the real tool via function calling before continuing."
            )),
            ("fabricated_media", self._looks_fabricated_media, (
                "Warning: do not fabricate external image links (![]() or imgur). "
                "Remove fabricated links and report only verified tool results."
            )),
            ("claim_without_evidence", lambda c: self._looks_claim_without_evidence(c, evidence_tools), (
                "Warning: you claimed to have opened, found, or played something without calling the corresponding tool. "
                "Call the required tool first and report strictly based on real tool output."
            )),
            ("refusal", lambda c: self._looks_refusal(c) and not self._WRITE_OR_SHELL_INTENT_RE.search(user_text), (
                "Hint: reading local files anywhere on disk (including system directories like /etc) is permitted. "
                "Call read_file or read_document directly and summarize the contents."
            )),
            ("incomplete", self._looks_incomplete, (
                "Warning: you only described what you plan to do next without calling a tool. "
                "Invoke the tool now to finish the task before summarizing."
            )),
            ("link_dump", lambda c: self._looks_link_dump(c, evidence_tools, user_text), (
                "Warning: you listed URLs without directly answering the user's question. "
                "State the exact values, figures, or facts from instant_answer, snippets, or page_excerpts (with at most 1-2 links), "
                "or call fetch_web first if exact details are still missing."
            )),
        ]

    def _trim(self) -> None:
        """Trim conversation history while preserving tool pairs and session taint."""
        has_tools = self._has_recent_tools()
        cap = MAX_TOTAL_CHARS if has_tools else CHAT_MAX_TOTAL_CHARS
        while len(self.session.messages) > 3:
            total = sum(
                len(json.dumps(message, ensure_ascii=False))
                for message in self.session.messages
            )
            over_count = len(self.session.messages) > 24 and not has_tools
            if total <= cap and not over_count:
                break
            last_user = max(
                (
                    index
                    for index, message in enumerate(self.session.messages)
                    if message.get("role") == "user"
                ),
                default=1,
            )
            target = next(
                (
                    index
                    for index in range(1, len(self.session.messages))
                    if index != last_user
                ),
                None,
            )
            if target is None:
                break
            popped = self.session.messages.pop(target)
            if popped.get("tool_calls"):
                while (
                    target < len(self.session.messages)
                    and self.session.messages[target].get("role") == "tool"
                ):
                    self.session.messages.pop(target)
        self.session.recompute_sensitive_taint()

    def _recover_guard_claim(self, label, user_text, content, evidence_tools):
        callback = self._recover_guard_claim_callback
        if callback is None:
            return False
        return bool(callback(label, user_text, content, evidence_tools))

    def _stream_prefix_safe(self, prefix: str, evidence_tools: List[str]) -> bool:
        """Reject obvious tool-call or hallucination prefixes before printing them."""
        probe = (prefix or "").lstrip()
        if not probe or self._leaks_tool_call(probe):
            return False
        if any(tag.startswith(probe) for tag in _TOOL_TAGS):
            return False
        if self._is_full_chat(self.session.turn_user_text, evidence_tools):
            return True
        if probe.startswith(("{", "[", "<tool_call", "```json")):
            return False
        if "```json".startswith(probe):
            return False
        if '"name"' in probe[:160] and '"arguments"' in probe[:240]:
            return False
        if self._looks_fabricated(probe) or self._looks_fabricated_media(probe):
            return False
        if self._looks_claim_without_evidence(probe, evidence_tools):
            return False
        return not self._looks_incomplete(probe)

    def _run_response_guards(
        self,
        user_text: str,
        content: str,
        evidence_tools: List[str],
        tools: Any,
        guard_hits: int,
        lang: str,
    ):
        """Evaluate anti-hallucination guards for a plain-text assistant reply."""
        for label, check, message in self._build_response_guards(user_text, evidence_tools):
            if not check(content):
                continue
            guard_hits += 1
            print(f"[guard] {label} ({guard_hits}/3), retrying...", file=sys.stderr)
            if guard_hits >= 3:
                return "abort", tools, guard_hits, t("guard_abort", lang)
            if guard_hits >= 2:
                tools = self.registry._merge_tool_names(tools, CORE_TOOL_NAMES)
            if self._recover_guard_claim(label, user_text, content, evidence_tools):
                return "retry", tools, guard_hits, None
            self.session.append_message({"role": "assistant", "content": content})
            self.session.append_message({"role": "system", "content": message})
            return "retry", tools, guard_hits, None
        return "pass", tools, guard_hits, None
