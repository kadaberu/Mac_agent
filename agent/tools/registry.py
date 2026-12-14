"""Explicit tool context, handler ownership, registry, and safe scheduling."""

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from ..config import (
    CORE_TOOL_NAMES,
    EVIDENCE_TOOLS,
    TOOL_GROUPS,
    TOOL_PACKS,
)
from ..schemas import TOOLS
from .apple_apps import AppleProductivityMixin
from .browser import BrowserToolsMixin
from .context import ToolContext
from .documents import DocumentToolsMixin
from .files import FileToolsMixin, _is_sensitive_path
from .mac_control import MacControlMixin
from .system import SystemToolsMixin
from .video import VideoToolsMixin
from .web_search import WebSearchMixin

_TOOL_BY_NAME = {tool["function"]["name"]: tool for tool in TOOLS}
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



_ALWAYS_PARALLEL_TOOLS = frozenset({
    "scan_folder", "read_document", "ocr_image",
    "spotlight_search", "system_status",
})

_CONDITIONAL_PARALLEL_RULES = {
    "read_file": lambda args: True,
    "fetch_web": lambda args: True,
    "search_text": lambda args: not args.get("open_first"),
    "search_web": lambda args: not (args.get("open_browser") or args.get("open_first")),
    "browser_history": lambda args: not args.get("open_first"),
    "lookup_creator": lambda args: not args.get("open_search_page"),
    "clipboard": lambda args: (args.get("action") or "read").strip().lower() == "read",
    "bookmarks": lambda args: (args.get("action") or "list").strip().lower() == "list",
    "finder": lambda args: (args.get("action") or ("reveal" if args.get("path") else "selection"))
    .strip().lower() in ("selection", "selected", "list"),
    "app_control": lambda args: (args.get("action") or "list").strip().lower() in ("list", "frontmost"),
}

PARALLEL_TOOLS = set(_ALWAYS_PARALLEL_TOOLS) | set(_CONDITIONAL_PARALLEL_RULES)

TOOL_HANDLER_METHODS = {
    "scan_folder": "_tool_scan",
    "read_file": "_tool_read",
    "write_file": "_tool_write",
    "move_file": "_tool_move",
    "copy_file": "_tool_copy",
    "delete_file": "_tool_delete",
    "search_text": "_tool_search",
    "spotlight_search": "_tool_spotlight_search",
    "regex_replace": "_tool_regex_replace",
    "create_archive": "_tool_create_archive",
    "extract_archive": "_tool_extract_archive",
    "backup_folder": "_tool_backup",
    "read_document": "_tool_read_document",
    "ocr_image": "_tool_ocr_image",
    "pdf_tools": "_tool_pdf_tools",
    "convert_file": "_tool_convert",
    "process_image": "_tool_process_image",
    "app_control": "_tool_app_control",
    "window_layout": "_tool_window_layout",
    "clipboard": "_tool_clipboard",
    "remember": "_tool_remember",
    "mac_system_control": "_tool_mac_system_control",
    "system_status": "_tool_system_status",
    "capture_screen": "_tool_capture_screen",
    "open_url": "_tool_open_url",
    "browser_tabs": "_tool_browser_tabs",
    "browser_history": "_tool_browser_history",
    "bookmarks": "_tool_bookmarks",
    "search_web": "_tool_search_web",
    "fetch_web": "_tool_fetch_web",
    "download_file": "_tool_download_file",
    "search_video": "_tool_search_video",
    "lookup_creator": "_tool_lookup_creator",
    "finder": "_tool_finder",
    "apple_notes": "_tool_apple_notes",
    "apple_reminders": "_tool_apple_reminders",
    "apple_calendar": "_tool_apple_calendar",
    "apple_shortcuts": "_tool_apple_shortcuts",
    "load_tools": "_tool_load_tools",
}


class ToolHandlers(
    FileToolsMixin,
    DocumentToolsMixin,
    SystemToolsMixin,
    BrowserToolsMixin,
    WebSearchMixin,
    VideoToolsMixin,
    AppleProductivityMixin,
    MacControlMixin,
):
    """Own existing domain handlers while resolving shared services from ToolContext."""

    def __init__(self, context: ToolContext) -> None:
        self.context = context

    @staticmethod
    def _normalize_pack_name(raw: str) -> str:
        key = re.sub(r"[^a-z]", "", (raw or "").strip().lower())
        if key in TOOL_PACKS:
            return key
        return _PACK_ALIASES.get(key, "")

    def _tool_load_tools(self, args: Dict[str, Any]) -> Dict[str, Any]:
        raw = (args.get("pack") or "").strip()
        if not raw:
            return {"error": f"Tool pack name is required. Available: {', '.join(TOOL_PACKS)}"}
        parts = [part.strip() for part in re.split(r"[,，\s/|]+", raw) if part.strip()]
        packs = []
        loaded = []
        unknown = []
        for part in parts:
            pack = self._normalize_pack_name(part)
            if pack:
                if pack not in packs:
                    packs.append(pack)
                    for name in TOOL_PACKS[pack]:
                        if name not in loaded:
                            loaded.append(name)
            else:
                unknown.append(part)
        if not packs:
            return {"error": f"Unknown tool pack: {raw}. Available: {', '.join(TOOL_PACKS)}"}
        result = {
            "ok": True,
            "pack": packs[0] if len(packs) == 1 else packs,
            "loaded_tools": loaded,
            "action": f"Loaded tool pack(s) {', '.join(packs)} ({', '.join(loaded)}). You can call them now.",
        }
        if unknown:
            result["ignored"] = unknown
        return result


class ToolRegistry:
    """Register and safely schedule tools against an independent shared context."""

    PARALLEL_TOOLS = PARALLEL_TOOLS
    HANDLER_METHODS = TOOL_HANDLER_METHODS

    def __init__(self, context: ToolContext) -> None:
        self.context = context
        self.handlers = ToolHandlers(context)
        context.registry = self

    @classmethod
    def registered_tool_names(cls) -> FrozenSet[str]:
        return frozenset(cls.HANDLER_METHODS)

    @staticmethod
    def _merge_tool_names(tools: Optional[Sequence[Dict[str, Any]]], names: Sequence[str]) -> List[Dict[str, Any]]:
        existing = [tool["function"]["name"] for tool in (tools or [])]
        merged = list(existing)
        seen = set(existing)
        for name in names:
            if name in _TOOL_BY_NAME and name not in seen:
                merged.append(name)
                seen.add(name)
        return [_TOOL_BY_NAME[name] for name in merged]

    def _with_load_tools(self, tools: Optional[Sequence[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        if tools is None:
            return None
        return self._merge_tool_names(tools, ("load_tools",))

    def _is_parallel_safe(self, name: str, args: Dict[str, Any]) -> bool:
        args = args if isinstance(args, dict) else {}
        if name in _ALWAYS_PARALLEL_TOOLS:
            return True
        if name == "search_web" and self.context.session.turn_read_sensitive:
            return False
        if name == "read_file":
            raw_path = (args.get("path") or "").strip()
            if not raw_path:
                return False
            try:
                real_path = self.context.workspace._resolve(raw_path, must_exist=False)
                return not _is_sensitive_path(real_path)
            except Exception:
                return False
        if name == "fetch_web":
            session = self.context.session
            return not (session.turn_read_local or session.turn_read_sensitive)
        rule = _CONDITIONAL_PARALLEL_RULES.get(name)
        return bool(rule(args)) if rule else False

    def execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        method_name = self.HANDLER_METHODS.get(name)
        if method_name is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            handler = getattr(self.handlers, method_name)
            return handler(dict(args) if isinstance(args, dict) else {})
        except (ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"Tool execution error: {exc}"}

    def _execute_tools(self, parsed: Sequence[Tuple[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """Execute contiguous read-only batches concurrently and preserve causal barriers."""
        results = [None] * len(parsed)

        def flush_batch(batch: List[Tuple[int, str, Dict[str, Any]]]) -> None:
            if not batch:
                return
            if len(batch) == 1:
                index, name, args = batch[0]
                results[index] = self.execute_tool(name, args)
            else:
                with ThreadPoolExecutor(max_workers=min(4, len(batch))) as executor:
                    futures = [
                        (index, executor.submit(self.execute_tool, name, args))
                        for index, name, args in batch
                    ]
                    for index, future in futures:
                        results[index] = future.result()
            batch.clear()

        batch = []
        for index, (name, args) in enumerate(parsed):
            has_local_read = any(
                batch_name == "read_file"
                for _, batch_name, _ in batch
            )
            can_run_parallel = self._is_parallel_safe(name, args) and not (
                name == "fetch_web" and has_local_read
            )
            if can_run_parallel:
                batch.append((index, name, args))
            else:
                flush_batch(batch)
                results[index] = self.execute_tool(name, args)
        flush_batch(batch)
        return results

    def _prepare_tool_args(self, name: str, args: Dict[str, Any], user_text: str) -> Dict[str, Any]:
        if name == "search_text" and "open_first" not in args:
            if re.search(r"打开|跳转|访问|開いて|開く|open", user_text or "", re.I):
                args = dict(args)
                args["open_first"] = True
        return args

    @staticmethod
    def _record_tool_evidence(name: str, result: Any, evidence_tools: List[str]) -> None:
        if not isinstance(result, dict):
            return
        web_fallback = result.get("web_fallback") if name == "search_text" else None
        has_evidence = (
            result.get("ok")
            or (name == "fetch_web" and "content" in result)
            or (name == "search_web" and "results" in result)
            or (isinstance(web_fallback, dict) and web_fallback.get("ok"))
        )
        if name in EVIDENCE_TOOLS and has_evidence:
            evidence_tools.append(name)
        if isinstance(web_fallback, dict) and web_fallback.get("ok"):
            evidence_tools.append("search_web")
            if web_fallback.get("opened_in_browser"):
                evidence_tools.append("open_url")

    def _post_tool_hooks(
        self,
        user_text: str,
        executions: Sequence[Tuple[str, Dict[str, Any], Dict[str, Any]]],
        tools: Optional[List[Dict[str, Any]]],
        evidence_tools: List[str],
    ) -> Tuple[Optional[List[Dict[str, Any]]], bool]:
        for name, _args, result in executions:
            if name == "load_tools" and result.get("ok") and result.get("loaded_tools"):
                tools = self._merge_tool_names(tools, result["loaded_tools"])
        return self.handlers._maybe_missing_file_web_fallback(
            user_text, executions, tools, evidence_tools
        )

    def _recover_guard_claim(
        self, label: str, user_text: str, content: str, evidence_tools: List[str]
    ) -> bool:
        if label == "claim_without_evidence":
            return self.handlers._recover_open_url_claim(user_text, content, evidence_tools)
        return False
