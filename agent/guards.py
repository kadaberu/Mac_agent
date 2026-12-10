"""Intent routing, anti-hallucination guards, and pair-safe history trimming."""

import json
import re
import sys
from typing import Any, Callable, List, Optional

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
from .i18n import t

try:
    from .session import SessionState
except ImportError:  # pragma: no cover - keeps isolated static tooling importable
    SessionState = Any

_TOOL_BY_NAME = {t["function"]["name"]: t for t in TOOLS}


class GuardRouter:
    """Intent routing, anti-hallucination guards, and pair-safe history coordinator."""

    def __init__(
        self,
        session: "SessionState",
        registry: Any,
        append_message: Optional[Callable[[dict], None]] = None,
        recover_guard_claim: Optional[Callable[[str, str, str, List[str]], bool]] = None,
    ) -> None:
        self.session = session
        self.registry = registry
        self._append_message_callback = append_message
        self._recover_guard_claim_callback = recover_guard_claim

    @property
    def messages(self) -> List[dict]:
        return self.session.messages

    def _append_message(self, message: dict) -> None:
        if self._append_message_callback is not None:
            self._append_message_callback(message)
            return
        if self.session.current_turn_sensitive and message.get("role") == "assistant":
            message = dict(message)
            message["_sensitive_context"] = True
        self.session.messages.append(message)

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
        """Pure-chat heuristic: no recent tool activity and no tool-intent keyword in the message."""
        recent = self.messages[-6:]
        has_tools = any(
            m.get("tool_calls") or m.get("role") == "tool"
            for m in recent
        )
        return not has_tools and not TOOL_INTENT_RE.search(user_text)

    def _select_tools(self, user_text):
        """Select only the matched domain tool subsets so local 7B models stay lean and focused."""
        if not TOOL_INTENT_RE.search(user_text):
            return None
        names = set()
        for group, rx in TOOL_GROUP_RE.items():
            if rx.search(user_text):
                names.update(TOOL_GROUPS[group])
        if not names:
            names.update(CORE_TOOL_NAMES)
        return [t for t in TOOLS if t["function"]["name"] in names]

    def _merge_tool_names(self, tools, names):
        return self.registry._merge_tool_names(tools, names)

    def _with_load_tools(self, tools):
        return self.registry._with_load_tools(tools)

    def _recover_unloaded_tools(self, tools, requested_names):
        """Load only the matching domain pack(s) when the model invokes an unmounted tool."""
        real_missing = [n for n in requested_names if n in _TOOL_BY_NAME]
        unknown = [n for n in requested_names if n and n not in _TOOL_BY_NAME]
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
    def _looks_fabricated(content):
        """Detect fabricated tool-result JSON blocks or leaked <tool_call> tags in plain assistant text."""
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

    def _build_response_guards(self, user_text, evidence_tools):
        """Return the ordered anti-hallucination guard checks for non-tool assistant replies."""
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
        recent = self.session.messages[-6:]
        has_tools = any(
            message.get("tool_calls") or message.get("role") == "tool"
            for message in recent
        )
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
        if not probe:
            return False
        if probe.startswith(("{", "[", "<tool_call", "```json")):
            return False
        if "<tool_call".startswith(probe) or "```json".startswith(probe):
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
                tools = self._merge_tool_names(tools, CORE_TOOL_NAMES)
            if self._recover_guard_claim(label, user_text, content, evidence_tools):
                return "retry", tools, guard_hits, None
            self._append_message({"role": "assistant", "content": content})
            self._append_message({"role": "system", "content": message})
            return "retry", tools, guard_hits, None
        return "pass", tools, guard_hits, None


Guards = GuardRouter
GuardMixin = GuardRouter
