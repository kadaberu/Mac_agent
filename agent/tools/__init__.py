"""Tool mixins, unified 39-tool dispatcher, legacy alias compatibility, and declarative parallel policy."""

from concurrent.futures import ThreadPoolExecutor

from .apple_apps import AppleProductivityMixin
from .browser import BrowserToolsMixin
from .documents import DocumentToolsMixin
from .files import FileToolsMixin
from .http_client import HttpClientMixin
from .mac_control import MacControlMixin
from .system import SystemToolsMixin
from .video import VideoToolsMixin
from .web_search import WebSearchMixin


class WebToolsMixin(WebSearchMixin, VideoToolsMixin):
    """Backward-compatible combined mixin for web search and video/creator tools."""


# Backward-compatible aliases mapping retired v1.0 fragmented tool names -> (canonical_tool, preset_args)
_LEGACY_TOOL_ALIASES = {
    "read_pdf": ("read_document", {}),
    "read_word": ("read_document", {}),
    "read_rtf": ("read_document", {}),
    "read_slides": ("read_document", {}),
    "read_excel": ("read_document", {}),
    "read_clipboard": ("clipboard", {"action": "read"}),
    "write_clipboard": ("clipboard", {"action": "write"}),
    "open_app": ("app_control", {"action": "open"}),
    "close_app": ("app_control", {"action": "close"}),
    "manage_apps": ("app_control", {}),
    "open_tab": ("open_url", {}),
    "add_bookmark": ("bookmarks", {"action": "add"}),
    "list_bookmarks": ("bookmarks", {"action": "list"}),
    "open_bookmark": ("bookmarks", {"action": "open"}),
    "delete_bookmark": ("bookmarks", {"action": "delete"}),
    "finder_selection": ("finder", {"action": "selection"}),
    "reveal_in_finder": ("finder", {"action": "reveal"}),
    "search_creator": ("lookup_creator", {"open_search_page": True}),
}

_ALWAYS_PARALLEL_TOOLS = frozenset({
    "scan_folder", "read_file", "read_document", "ocr_image",
    "spotlight_search", "fetch_web", "system_status",
})

_CONDITIONAL_PARALLEL_RULES = {
    "search_text": lambda a: not a.get("open_first"),
    "search_web": lambda a: not (a.get("open_browser") or a.get("open_first")),
    "browser_history": lambda a: not a.get("open_first"),
    "lookup_creator": lambda a: not a.get("open_search_page"),
    "clipboard": lambda a: (a.get("action") or "read").strip().lower() == "read",
    "bookmarks": lambda a: (a.get("action") or "list").strip().lower() == "list",
    "finder": lambda a: (a.get("action") or ("reveal" if a.get("path") else "selection")).strip().lower() in ("selection", "selected", "list"),
    "app_control": lambda a: (a.get("action") or "list").strip().lower() in ("list", "frontmost"),
}

PARALLEL_TOOLS = set(_ALWAYS_PARALLEL_TOOLS) | set(_CONDITIONAL_PARALLEL_RULES)


class ToolDispatcherMixin(
    FileToolsMixin,
    DocumentToolsMixin,
    SystemToolsMixin,
    BrowserToolsMixin,
    WebToolsMixin,
    AppleProductivityMixin,
    MacControlMixin,
):
    PARALLEL_TOOLS = PARALLEL_TOOLS

    @staticmethod
    def _canonical_tool_name(name):
        alias = _LEGACY_TOOL_ALIASES.get(name)
        return alias[0] if alias else name

    @staticmethod
    def _resolve_tool_call(name, args):
        """Normalize legacy tool aliases to (canonical_name, merged_args)."""
        clean_args = dict(args) if isinstance(args, dict) else {}
        alias = _LEGACY_TOOL_ALIASES.get(name)
        if alias:
            canon, preset = alias
            merged = dict(preset)
            merged.update(clean_args)
            return canon, merged
        return name, clean_args

    @classmethod
    def _is_parallel_safe(cls, name, args):
        """Declarative read-only concurrency check (mutating / UI-activating actions always stay serial)."""
        canon, merged = cls._resolve_tool_call(name, args)
        if canon in _ALWAYS_PARALLEL_TOOLS:
            return True
        rule = _CONDITIONAL_PARALLEL_RULES.get(canon)
        return bool(rule(merged)) if rule else False

    def execute_tool(self, name, args):
        canon, merged = self._resolve_tool_call(name, args)
        handlers = {
            # Files & search
            "scan_folder": self._tool_scan,
            "read_file": self._tool_read,
            "write_file": self._tool_write,
            "move_file": self._tool_move,
            "copy_file": self._tool_copy,
            "delete_file": self._tool_delete,
            "search_text": self._tool_search,
            "spotlight_search": self._tool_spotlight_search,
            "regex_replace": self._tool_regex_replace,
            "create_archive": self._tool_create_archive,
            "extract_archive": self._tool_extract_archive,
            "backup_folder": self._tool_backup,
            # Documents, OCR, PDF, Images
            "read_document": self._tool_read_document,
            "ocr_image": self._tool_ocr_image,
            "pdf_tools": self._tool_pdf_tools,
            "convert_file": self._tool_convert,
            "process_image": self._tool_process_image,
            # Apps, windows, system, clipboard, memory, screenshot
            "app_control": self._tool_app_control,
            "window_layout": self._tool_window_layout,
            "clipboard": self._tool_clipboard,
            "remember": self._tool_remember,
            "mac_system_control": self._tool_mac_system_control,
            "system_status": self._tool_system_status,
            "capture_screen": self._tool_capture_screen,
            # Safari, bookmarks, web, video
            "open_url": self._tool_open_url,
            "browser_tabs": self._tool_browser_tabs,
            "browser_history": self._tool_browser_history,
            "bookmarks": self._tool_bookmarks,
            "search_web": self._tool_search_web,
            "fetch_web": self._tool_fetch_web,
            "download_file": self._tool_download_file,
            "search_video": self._tool_search_video,
            "lookup_creator": self._tool_lookup_creator,
            # Apple productivity
            "finder": self._tool_finder,
            "apple_notes": self._tool_apple_notes,
            "apple_reminders": self._tool_apple_reminders,
            "apple_calendar": self._tool_apple_calendar,
            "apple_shortcuts": self._tool_apple_shortcuts,
            # Dynamic lazy loader
            "load_tools": self._tool_load_tools,
        }
        fn = handlers.get(canon)
        if fn is None:
            return {"error": f"未知工具：{name}"}
        try:
            return fn(merged)
        except (ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"工具执行异常：{exc}"}

    def _execute_tools(self, parsed):
        """执行工具：只读/无副作用检索类并发，写/确认/打开浏览器或 UI 切换类串行。结果按传入顺序返回。"""
        results = [None] * len(parsed)
        pending = []
        for i, (name, args) in enumerate(parsed):
            if self._is_parallel_safe(name, args):
                pending.append((i, name, args))
            else:
                results[i] = self.execute_tool(name, args)
        if pending:
            with ThreadPoolExecutor(max_workers=4) as ex:
                futures = {
                    ex.submit(self.execute_tool, name, args): i
                    for i, name, args in pending
                }
                for fut, i in futures.items():
                    results[i] = fut.result()
        return results


__all__ = [
    "PARALLEL_TOOLS",
    "_LEGACY_TOOL_ALIASES",
    "ToolDispatcherMixin",
    "FileToolsMixin",
    "DocumentToolsMixin",
    "SystemToolsMixin",
    "BrowserToolsMixin",
    "HttpClientMixin",
    "WebSearchMixin",
    "VideoToolsMixin",
    "WebToolsMixin",
    "AppleProductivityMixin",
    "MacControlMixin",
]
