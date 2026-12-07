"""Intent routing, anti-hallucination guards, and pair-safe history trimming."""

import json
import re

from .config import (
    CHAT_MAX_TOTAL_CHARS,
    CORE_TOOL_NAMES,
    MAX_TOTAL_CHARS,
    TOOL_GROUP_RE,
    TOOL_GROUPS,
    TOOL_INTENT_RE,
    TOOL_PACKS,
)
from .schemas import TOOLS

_TOOL_BY_NAME = {t["function"]["name"]: t for t in TOOLS}
_PACK_ALIASES = {
    "file": "files", "fs": "files", "folder": "files", "dir": "files",
    "archive": "files", "backup": "files", "spotlight": "files", "regex": "files",
    "doc": "documents", "docs": "documents", "document": "documents",
    "pdf": "documents", "office": "documents", "ocr": "documents",
    "image": "documents", "convert": "documents", "slides": "documents", "excel": "documents",
    "browser": "safari", "tab": "safari", "tabs": "safari",
    "history": "safari", "bookmark": "safari", "bookmarks": "safari",
    "search": "web", "internet": "web", "network": "web", "download": "web",
    "media": "video", "bilibili": "video", "youtube": "video", "creator": "video",
    "app": "system", "apps": "system", "clipboard": "system",
    "memory": "system", "remember": "system", "mac": "system",
    "window": "system", "windows": "system", "layout": "system",
    "volume": "system", "audio": "system", "sound": "system", "darkmode": "system",
    "battery": "system", "status": "system", "cpu": "system", "disk": "system", "wifi": "system",
    "screen": "system", "screenshot": "system", "capture": "system", "sleep": "system", "notify": "system",
    "finder": "apple", "notes": "apple", "note": "apple",
    "reminders": "apple", "reminder": "apple", "todo": "apple", "todos": "apple",
    "calendar": "apple", "schedule": "apple", "events": "apple", "event": "apple",
    "shortcuts": "apple", "shortcut": "apple", "productivity": "apple", "macos": "apple",
}


class GuardMixin:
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

    def _is_chat_turn(self, user_text):
        """纯聊天判定：最近没有工具活动，且本条消息没有工具意图关键词。"""
        recent = self.messages[-6:]
        has_tools = any(
            m.get("tool_calls") or m.get("role") == "tool"
            for m in recent
        )
        return not has_tools and not TOOL_INTENT_RE.search(user_text)

    def _select_tools(self, user_text):
        """精细化按需加载工具子集：只挂载命中的能力组，避免 7B 模型每次背负 20+ 无关工具定义。"""
        if not TOOL_INTENT_RE.search(user_text):
            return None
        names = set()
        for group, rx in TOOL_GROUP_RE.items():
            if rx.search(user_text):
                names.update(TOOL_GROUPS[group])
        if not names:
            names.update(CORE_TOOL_NAMES)
        return [t for t in TOOLS if t["function"]["name"] in names]

    @staticmethod
    def _normalize_pack_name(raw):
        key = re.sub(r"[^a-z]", "", (raw or "").strip().lower())
        if key in TOOL_PACKS:
            return key
        return _PACK_ALIASES.get(key, "")

    @staticmethod
    def _merge_tool_names(tools, names):
        """将指定工具名按 schema 顺序合并进当前工具列表，去重且绝不整包倾倒 40+ 工具。"""
        existing = [t["function"]["name"] for t in (tools or [])]
        merged = list(existing)
        seen = set(existing)
        for n in names:
            if n in _TOOL_BY_NAME and n not in seen:
                merged.append(n)
                seen.add(n)
        return [_TOOL_BY_NAME[n] for n in merged]

    @classmethod
    def _with_load_tools(cls, tools):
        if tools is None:
            return None
        return cls._merge_tool_names(tools, ("load_tools",))

    @classmethod
    def _tool_load_tools(cls, args):
        raw = (args.get("pack") or "").strip()
        if not raw:
            return {"error": f"Tool pack name is required. Available: {', '.join(TOOL_PACKS)}"}
        parts = [p.strip() for p in re.split(r"[,，\s/|]+", raw) if p.strip()]
        packs = []
        loaded = []
        unknown = []
        for part in parts:
            pk = cls._normalize_pack_name(part)
            if pk:
                if pk not in packs:
                    packs.append(pk)
                    for name in TOOL_PACKS[pk]:
                        if name not in loaded:
                            loaded.append(name)
            else:
                unknown.append(part)
        if not packs:
            return {"error": f"Unknown tool pack: {raw}. Available: {', '.join(TOOL_PACKS)}"}
        res = {
            "ok": True,
            "pack": packs[0] if len(packs) == 1 else packs,
            "loaded_tools": loaded,
            "action": f"Loaded tool pack(s) {', '.join(packs)} ({', '.join(loaded)}). You can call them now.",
        }
        if unknown:
            res["ignored"] = unknown
        return res

    @classmethod
    def _recover_unloaded_tools(cls, tools, requested_names):
        """Load only the matching domain pack(s) when the model invokes an unmounted tool."""
        real_missing = [n for n in requested_names if n in _TOOL_BY_NAME]
        unknown = [n for n in requested_names if n and n not in _TOOL_BY_NAME]
        if not real_missing:
            base = cls._merge_tool_names(tools, CORE_TOOL_NAMES)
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
        updated = cls._merge_tool_names(tools, to_add)
        pack_label = f" (pack: {', '.join(matched_packs)})" if matched_packs else ""
        hint = f"Loaded requested tool(s): {', '.join(real_missing)}{pack_label}. Please call the tool again to continue."
        return updated, hint

    @staticmethod
    def _extract_raw_tool_calls(content, known_names):
        """容错恢复 Ollama/Qwen 等小模型吐出的残缺文本工具调用（如 `ronics\\n{"name":...}\\n</tool_call>`）。"""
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
            # 没有 <tool_call> 标签时，仅当文本主体几乎就是裸 JSON（无长段解释正文）才当作工具调用恢复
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
    def _looks_fabricated(content):
        """检测模型是否在正文里伪造了工具结果 JSON，或泄露了未解析的 <tool_call> 标签。"""
        if "</tool_call>" in content or "<tool_call>" in content:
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
        """检测模型在联网搜索后只丢给用户一堆“查看详情”链接、却不提炼具体答案的敷衍回复。"""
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
        # 去掉链接、序号和站点标题后，检查是否几乎没有实质数据/结论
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

    def _trim(self):
        """按字符上限裁剪历史，同时保证 assistant(tool_calls) 与其 tool 响应成对删除。"""
        recent = self.messages[-6:]
        has_tools = any(
            m.get("tool_calls") or m.get("role") == "tool"
            for m in recent
        )
        cap = MAX_TOTAL_CHARS if has_tools else CHAT_MAX_TOTAL_CHARS
        while len(self.messages) > 3:
            total = sum(len(json.dumps(m, ensure_ascii=False)) for m in self.messages)
            over_count = len(self.messages) > 24 and not has_tools
            if total <= cap and not over_count:
                break
            last_user = max(
                (i for i, m in enumerate(self.messages) if m.get("role") == "user"),
                default=1,
            )
            target = next(
                (i for i in range(1, len(self.messages)) if i != last_user),
                None,
            )
            if target is None:
                break
            popped = self.messages.pop(target)
            if popped.get("tool_calls"):
                while target < len(self.messages) and self.messages[target].get("role") == "tool":
                    self.messages.pop(target)
