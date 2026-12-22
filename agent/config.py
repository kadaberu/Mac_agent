"""Runtime defaults, resource limits, and tool policies."""

import os


def _env(suffix, default):
    return os.environ.get("MAC_AGENT_" + suffix) or default


DEFAULT_MODEL = _env("MODEL", "qwen2.5:7b-instruct-q4_K_M")
DEFAULT_LANG = _env("LANG", "auto")
DEFAULT_PROFILE = _env("PROFILE", "")
DEFAULT_BACKEND = _env("BACKEND", "")
DEFAULT_BASE_URL = _env("BASE_URL", "")
TOOL_ROUTING = _env("TOOL_ROUTING", "auto").strip().lower()  # auto, full, packs
DEFAULT_API_KEY = _env("API_KEY", "")
OLLAMA_URL = _env("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_KEEP_ALIVE = _env("KEEP_ALIVE", "15m")
MAC_AGENT_PROXY = _env("PROXY", "")
AUDIT_LOG = _env("AUDIT", os.path.expanduser("~/.local-file-agent/audit.log"))
MEMORY_FILE = _env("MEMORY", os.path.expanduser("~/.local-file-agent/memory.md"))
BOOKMARKS_FILE = _env("BOOKMARKS", os.path.expanduser("~/.local-file-agent/bookmarks.json"))
HISTORY_FILE = _env("HISTORY", os.path.expanduser("~/.local-file-agent/history"))
PROFILES_FILE = _env("PROFILES", os.path.expanduser("~/.local-file-agent/profiles.json"))
HELPER_BIN_DIR = os.path.expanduser("~/.local-file-agent/bin")
TRASH_DEFAULT = os.path.expanduser("~/.Trash")

MAX_FILES = 500
MAX_SCAN_CHARS = 20000
MAX_READ_BYTES = 512 * 1024
MAX_READ_CHARS = 30000
MAX_WRITE_CHARS = 100000
MAX_TOTAL_CHARS = 50000
CHAT_MAX_TOTAL_CHARS = 18000
MAX_TOOL_RESULT_CHARS = 20000
MAX_TOOL_ROUNDS = 12
MAX_NO_EXT_BYTES = 64 * 1024
MAX_CONVERT_BYTES = 100 * 1024 * 1024
WEB_CACHE_TTL = 120  # seconds

SKIP_DIRS = {".git", "node_modules", "target", "dist", "build", ".next", "__pycache__"}

TEXT_EXTS = {
    "md", "markdown", "txt", "json", "csv", "ts", "tsx", "js", "jsx", "rs", "py",
    "toml", "yaml", "yml", "html", "css", "xml", "sh",
    "conf", "cfg", "ini", "log", "plist", "env", "properties", "hosts", "config",
}

SEARCH_EXCLUDE_DIRS = [
    ".git", "node_modules", "target", "dist", "build", ".next",
    "Library", ".cache", ".Trash", "__pycache__", ".venv", "venv",
    "Pods", ".tox", ".idea", ".vscode",
]

CONVERT_EXTS = {
    "pdf": "pdf",
    "ppt": "ppt",
    "pptx": "pptx",
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "rtf": "rtf:Rich Text Format",
    "html": "html:HTML",
    "txt": "txt:Text",
    "md": "md:Markdown",
    "markdown": "md:Markdown",
}

IMAGE_EXTS = {"png", "jpg", "jpeg", "heic", "tiff", "tif", "bmp", "webp", "gif"}

DOMESTIC_DOMAINS = (
    "bilibili.com",
    "cn.bing.com",
    "baidu.com",
    "zhihu.com",
    "weibo.com",
    "taobao.com",
    "jd.com",
    "douyin.com",
    "163.com",
    "qq.com",
    "edu.cn",
    "gov.cn",
)

BLOCKED_APPS = {
    "finder", "dock", "systemuiserver", "controlcenter",
    "windowserver", "loginwindow", "coreaudiod",
}

EVIDENCE_TOOLS = {
    "lookup_creator", "fetch_web", "search_video", "search_web",
    "open_url", "bookmarks", "browser_tabs", "browser_history",
    "finder", "apple_notes", "apple_reminders", "apple_calendar", "apple_shortcuts",
    "app_control", "window_layout", "mac_system_control", "system_status", "capture_screen",
}

CORE_TOOL_NAMES = (
    "search_web", "fetch_web", "open_url",
    "read_file", "search_text", "load_tools",
)

TOOL_PACKS = {
    "files": [
        "scan_folder", "read_file", "write_file", "move_file", "copy_file",
        "delete_file", "search_text", "spotlight_search", "regex_replace",
        "create_archive", "extract_archive", "backup_folder",
    ],
    "documents": [
        "read_document", "ocr_image", "pdf_tools", "convert_file", "process_image",
    ],
    "safari": [
        "browser_tabs", "browser_history", "open_url", "bookmarks",
    ],
    "web": ["search_web", "fetch_web", "open_url", "download_file"],
    "video": ["search_video", "lookup_creator", "fetch_web", "open_url"],
    "system": [
        "app_control", "window_layout", "mac_system_control", "system_status",
        "capture_screen", "clipboard", "remember",
    ],
    "apple": [
        "finder", "apple_notes", "apple_reminders", "apple_calendar", "apple_shortcuts",
    ],
}
