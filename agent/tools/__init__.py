"""Tool mixins, unified 39-tool dispatcher, legacy alias compatibility, and declarative parallel policy."""

from concurrent.futures import ThreadPoolExecutor

from .apple_apps import AppleProductivityMixin
from .browser import BrowserToolsMixin
from .documents import DocumentToolsMixin
from .files import FileToolsMixin, _is_sensitive_path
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
    "scan_folder", "read_document", "ocr_image",
    "spotlight_search", "system_status",
})

_CONDITIONAL_PARALLEL_RULES = {
    "read_file": lambda a: True,
    "fetch_web": lambda a: True,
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

    def _is_parallel_safe(self, name, args):
        """Declarative read-only concurrency check (sensitive reads, post-read fetch_web, and mutating/UI actions stay serial)."""
        canon, merged = self._resolve_tool_call(name, args)
        if canon in _ALWAYS_PARALLEL_TOOLS:
            return True
        if canon == "read_file":
            raw_p = (merged.get("path") or "").strip()
            if not raw_p:
                return False
            try:
                real = self._resolve(raw_p, must_exist=False)
                if _is_sensitive_path(real):
                    return False
            except Exception:
                return False
            return True
        if canon == "fetch_web":
            return not (getattr(self, "_turn_read_local", False) or getattr(self, "_turn_read_sensitive", False))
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
            return {"error": f"Unknown tool: {name}"}
        try:
            return fn(merged)
        except (ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"Tool execution error: {exc}"}

    def _execute_tools(self, parsed):
        """Execute contiguous parallel-safe read batches concurrently while serializing writes and UI actions in causal order."""
        results = [None] * len(parsed)

        def _flush_batch(batch):
            if not batch:
                return
            if len(batch) == 1:
                idx0, n0, a0 = batch[0]
                results[idx0] = self.execute_tool(n0, a0)
            else:
                with ThreadPoolExecutor(max_workers=min(4, len(batch))) as ex:
                    futures = [
                        (idx, ex.submit(self.execute_tool, name, args))
                        for idx, name, args in batch
                    ]
                    for idx, fut in futures:
                        results[idx] = fut.result()
            batch.clear()

        batch = []
        for i, (name, args) in enumerate(parsed):
            # If this batch already read local files, force subsequent fetch_web calls into a serial barrier for exfiltration checks.
            has_local_read_in_batch = any(
                self._canonical_tool_name(bn) == "read_file" for _, bn, _ in batch
            )
            canon = self._canonical_tool_name(name)
            can_par = self._is_parallel_safe(name, args) and not (canon == "fetch_web" and has_local_read_in_batch)
            if can_par:
                batch.append((i, name, args))
            else:
                _flush_batch(batch)
                results[i] = self.execute_tool(name, args)
        _flush_batch(batch)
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
