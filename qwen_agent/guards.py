"""Intent routing, anti-hallucination guards, and pair-safe history trimming."""

import json
import re

from .config import (
    CHAT_MAX_TOTAL_CHARS,
    MAX_TOTAL_CHARS,
    TOOL_GROUP_RE,
    TOOL_GROUPS,
    TOOL_INTENT_RE,
)
from .schemas import TOOLS


class GuardMixin:
    _INCOMPLETE_RE = re.compile(
        r"(接下来|下一步|稍后|即将|待会).{0,30}(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成)"
        r"|(我们|我)(将|会)继续(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成)"
    )
    _REFUSAL_RE = re.compile(
        r"(无法(直接)?访问|没有权限|权限不足|不能(访问|读取)|无法读取该(文件|路径)|系统目录(中)?，我)"
    )
    _MEDIA_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|imgur\.com|i\.imgur\.com")
    _OPEN_CLAIM_RE = re.compile(
        r"(打开了|已打开|已经打开|已在浏览器(中|里)?打开|已成功打开|成功打开|"
        r"跳转至|跳转到|打开该链接|为您打开|已.{0,10}打开)"
    )
    _FIND_CLAIM_RE = re.compile(
        r"(最高播放量|播放量最高|搜索完成|这个视频(就是|是)|最新视频|找到了.*(视频|频道|博主|UP主|结果页|网站|网页))"
    )
    _PLAY_CLAIM_RE = re.compile(
        r"(已播放|正在播放|播放了|已开始播放|开始播放|为你播放|已在播放|已放)"
    )
    _GENERAL_CLAIM_RE = re.compile(r"(已经为你|已为你)")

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
            names.update(TOOL_GROUPS["file_read"])
            names.update(TOOL_GROUPS["web_search"])
        return [t for t in TOOLS if t["function"]["name"] in names]

    @staticmethod
    def _looks_fabricated(content):
        """检测模型是否在正文里伪造了工具结果 JSON。"""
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
        return bool(cls._INCOMPLETE_RE.search(content))

    @classmethod
    def _looks_refusal(cls, content):
        return bool(cls._REFUSAL_RE.search(content))

    @classmethod
    def _looks_fabricated_media(cls, content):
        return bool(cls._MEDIA_RE.search(content))

    @classmethod
    def _looks_claim_without_evidence(cls, content, evidence_tools):
        if cls._OPEN_CLAIM_RE.search(content):
            open_tools = {"open_url", "open_tab", "open_bookmark"}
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
            over_count = len(self.messages) > 8 and not has_tools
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
