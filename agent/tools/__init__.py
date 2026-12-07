"""Tool mixins and dispatcher."""

from concurrent.futures import ThreadPoolExecutor

from .apple_apps import AppleProductivityMixin
from .browser import BrowserToolsMixin
from .documents import DocumentToolsMixin
from .files import FileToolsMixin
from .mac_control import MacControlMixin
from .system import SystemToolsMixin
from .video import VideoToolsMixin
from .web_search import WebSearchMixin


class WebToolsMixin(WebSearchMixin, VideoToolsMixin):
    """Backward-compatible combined mixin for web search and video/creator tools."""


PARALLEL_TOOLS = {
    "scan_folder", "read_file", "read_pdf", "read_word", "read_rtf",
    "read_slides", "read_excel", "ocr_image", "spotlight_search",
    "search_text", "read_clipboard", "list_bookmarks",
    "lookup_creator", "fetch_web", "search_web", "browser_history",
    "finder_selection", "system_status",
}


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

    def execute_tool(self, name, args):
        handlers = {
            "scan_folder": self._tool_scan,
            "read_file": self._tool_read,
            "read_pdf": self._tool_read_pdf,
            "read_word": self._tool_read_word,
            "read_rtf": self._tool_read_rtf,
            "read_slides": self._tool_read_slides,
            "read_excel": self._tool_read_excel,
            "ocr_image": self._tool_ocr_image,
            "pdf_tools": self._tool_pdf_tools,
            "convert_file": self._tool_convert,
            "search_text": self._tool_search,
            "spotlight_search": self._tool_spotlight_search,
            "regex_replace": self._tool_regex_replace,
            "create_archive": self._tool_create_archive,
            "extract_archive": self._tool_extract_archive,
            "read_clipboard": self._tool_read_clipboard,
            "write_clipboard": self._tool_write_clipboard,
            "process_image": self._tool_process_image,
            "backup_folder": self._tool_backup,
            "remember": self._tool_remember,
            "open_url": self._tool_open_url,
            "open_app": self._tool_open_app,
            "open_tab": self._tool_open_tab,
            "browser_tabs": self._tool_browser_tabs,
            "browser_history": self._tool_browser_history,
            "add_bookmark": self._tool_add_bookmark,
            "list_bookmarks": self._tool_list_bookmarks,
            "open_bookmark": self._tool_open_bookmark,
            "delete_bookmark": self._tool_delete_bookmark,
            "close_app": self._tool_close_app,
            "search_web": self._tool_search_web,
            "search_video": self._tool_search_video,
            "search_creator": self._tool_search_creator,
            "lookup_creator": self._tool_lookup_creator,
            "fetch_web": self._tool_fetch_web,
            "download_file": self._tool_download_file,
            "write_file": self._tool_write,
            "move_file": self._tool_move,
            "copy_file": self._tool_copy,
            "delete_file": self._tool_delete,
            "finder_selection": self._tool_finder_selection,
            "reveal_in_finder": self._tool_reveal_in_finder,
            "apple_notes": self._tool_apple_notes,
            "apple_reminders": self._tool_apple_reminders,
            "apple_calendar": self._tool_apple_calendar,
            "apple_shortcuts": self._tool_apple_shortcuts,
            "manage_apps": self._tool_manage_apps,
            "window_layout": self._tool_window_layout,
            "mac_system_control": self._tool_mac_system_control,
            "system_status": self._tool_system_status,
            "capture_screen": self._tool_capture_screen,
            "load_tools": self._tool_load_tools,
        }
        fn = handlers.get(name)
        if fn is None:
            return {"error": f"未知工具：{name}"}
        try:
            return fn(args)
        except (ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"工具执行异常：{exc}"}

    def _execute_tools(self, parsed):
        """执行工具：只读/无副作用检索类并发，写/确认/打开浏览器类串行。结果按传入顺序返回。"""
        results = [None] * len(parsed)
        pending = []
        for i, (name, args) in enumerate(parsed):
            has_browser_side_effect = (
                (name == "search_web" and (args.get("open_browser") or args.get("open_first")))
                or (name == "search_text" and args.get("open_first"))
                or (name == "browser_history" and args.get("open_first"))
            )
            if name in self.PARALLEL_TOOLS and not has_browser_side_effect:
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
    "ToolDispatcherMixin",
    "FileToolsMixin",
    "DocumentToolsMixin",
    "SystemToolsMixin",
    "BrowserToolsMixin",
    "WebSearchMixin",
    "VideoToolsMixin",
    "WebToolsMixin",
    "AppleProductivityMixin",
    "MacControlMixin",
]
