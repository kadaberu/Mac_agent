"""Ollama / OpenAI / Anthropic function-calling tool schemas (39 unified tools)."""

TOOLS = [
    # ---- Files, Search & Archives ----
    {
        "type": "function",
        "function": {
            "name": "scan_folder",
            "description": "Scan any local directory and return its files and subdirectories (relative paths, sizes, text readability).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Local directory path (relative to working dir or absolute); defaults to '.'"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a plain text or source code file (up to 512 KB, returns up to 30,000 chars). Sensitive credential/key files require confirmation. Use read_document for PDF/Word/PPT/Excel/RTF.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Local file path (relative to working dir or absolute)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a text file inside the working dir or home directory (~). Requires confirmation; overwritten files are backed up for /undo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path (confined to working dir or ~)"},
                    "content": {"type": "string", "description": "Full text content to write"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "move_file",
            "description": "Move or rename a file or directory within the working dir or home directory (~). Requires confirmation and supports /undo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source path"},
                    "dst": {"type": "string", "description": "Destination path or directory"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "copy_file",
            "description": "Copy a file or directory to a new destination inside the working dir or home directory (~) without overwriting existing targets. Requires confirmation and supports /undo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source path (readable anywhere on disk)"},
                    "dst": {"type": "string", "description": "Destination path or parent directory (confined to working dir or ~)"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "Move a file or directory to macOS Trash (~/.Trash, reversible via /undo; never permanently deleted). Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to move to Trash (confined to working dir or ~)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "Search filenames and file contents in a directory or single file; supports Python regex (regex=true), line numbers (show_lines=true), and optional web fallback when not found locally.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keyword or regular expression"},
                    "path": {"type": "string", "description": "Directory or single file path (defaults to '.')"},
                    "regex": {"type": "boolean", "description": "Treat query as a regex (default false)"},
                    "case_sensitive": {"type": "boolean", "description": "Case-sensitive matching (default false)"},
                    "show_lines": {"type": "boolean", "description": "Return matching line numbers and snippets (default false)"},
                    "web_fallback": {"type": "boolean", "description": "Fall back to web search if nothing matches locally in non-regex mode (default true)"},
                    "open_first": {"type": "boolean", "description": "Open the top web fallback result in browser (default false)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spotlight_search",
            "description": "Fast macOS Spotlight (mdfind) file search by keyword, extension, folder scope, modified days, and optional Python regex post-filter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Filename or text content keyword (optional when ext/days/regex is given)"},
                    "scope": {"type": "string", "description": "Optional directory scope (e.g. Desktop, Downloads, Documents; defaults to ~)"},
                    "ext": {"type": "string", "description": "Optional file extension filter (e.g. pdf, pptx, docx)"},
                    "days": {"type": "integer", "description": "Optional: files modified within the last N days"},
                    "name_only": {"type": "boolean", "description": "Match filenames only (default false)"},
                    "regex": {"type": "string", "description": "Optional Python regex filter on matched filenames"},
                    "limit": {"type": "integer", "description": "Max results to return (default 30)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "regex_replace",
            "description": "Safe batch regex replace: mode='content' replaces matching text while preserving file encoding (UTF-8/GBK/Shift-JIS) with /undo backups; mode='rename' batch-renames files in a directory with collision checks and /undo. Supports dry_run preview and requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file or directory (confined to working dir or ~)"},
                    "pattern": {"type": "string", "description": "Regular expression pattern"},
                    "replacement": {"type": "string", "description": "Replacement text (supports backreferences like \\1)"},
                    "mode": {"type": "string", "description": "'content' (default) or 'rename'"},
                    "case_sensitive": {"type": "boolean", "description": "Case-sensitive matching (default true)"},
                    "dry_run": {"type": "boolean", "description": "Preview changes without modifying disk (default false)"},
                    "file_glob": {"type": "string", "description": "Optional filename glob filter (e.g. '*.py')"},
                },
                "required": ["path", "pattern", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_archive",
            "description": "Compress one or more files/directories into a .zip archive. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "files": {"type": "array", "items": {"type": "string"}, "description": "List of file or folder paths to archive"},
                    "output": {"type": "string", "description": "Output .zip path (confined to working dir or ~)"},
                },
                "required": ["files", "output"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_archive",
            "description": "Extract a .zip archive into a target directory with zip-slip protection. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source .zip path"},
                    "dst": {"type": "string", "description": "Destination directory (confined to working dir or ~)"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "backup_folder",
            "description": "Create a timestamped backup copy of a folder (skipping hidden files and symlinks). Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source directory to back up"},
                    "dst": {"type": "string", "description": "Destination backup directory (confined to working dir or ~)"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    # ---- Documents, OCR, PDF & Images ----
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "Unified document reader: automatically dispatches PDF (with automatic offline Apple Vision OCR for scanned PDFs), Word (.docx/.doc), RTF, PowerPoint (.pptx/.ppt with legacy math glyph repair), and Excel (.xlsx).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Local document path (.pdf / .docx / .doc / .rtf / .pptx / .ppt / .xlsx)"},
                    "pages": {"type": "string", "description": "Optional PDF page or PPT slide range, e.g. '1-5' or '1,3,5-8'"},
                    "slides": {"type": "string", "description": "Optional .pptx slide range (alias for pages)"},
                    "sheet": {"type": "string", "description": "Optional Excel sheet name"},
                    "max_rows": {"type": "integer", "description": "Optional max rows per Excel sheet (default 200)"},
                    "ocr": {"type": "boolean", "description": "Optional (PDF only): true to force offline OCR, false to disable automatic OCR fallback"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_image",
            "description": "Run offline macOS Apple Vision OCR (EN/ZH/JA) on an image (png/jpg/heic/tiff/bmp/webp) or scanned PDF.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Local image or PDF path"},
                    "pages": {"type": "string", "description": "Optional page range when input is a PDF, e.g. '1-3'"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_tools",
            "description": "Zero-dependency PDF toolkit: inspect page info (info), merge PDFs (merge), extract page ranges (split), or combine images into a PDF (images_to_pdf). Write actions require confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "info / merge / split / images_to_pdf"},
                    "path": {"type": "string", "description": "Source PDF path for info or split"},
                    "files": {"type": "array", "items": {"type": "string"}, "description": "Input PDF paths for merge, or image paths for images_to_pdf"},
                    "pages": {"type": "string", "description": "Page range for split, e.g. '1-5,8'"},
                    "dst": {"type": "string", "description": "Output .pdf path (confined to working dir or ~)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_file",
            "description": "Native document conversion without LibreOffice: convert PPT/PPTX/Word(docx/doc)/Markdown(md)/RTF/HTML/TXT to vector PDF, or between md/doc/docx/rtf/html/txt. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source file path"},
                    "dst": {"type": "string", "description": "Destination file path with target extension (confined to working dir or ~)"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_image",
            "description": "Resize or convert an image using macOS sips (jpg/png/webp/tiff/bmp/gif). Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "Source image path"},
                    "dst": {"type": "string", "description": "Output image path (confined to working dir or ~)"},
                    "resize": {"type": "string", "description": "Optional scale percentage (e.g. '50%') or max pixel dimension (e.g. '1024')"},
                    "format": {"type": "string", "description": "Optional output format (jpg/png/bmp/tiff/gif)"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    # ---- Apps, Windows, System Control, Status, Screenshot, Clipboard & Memory ----
    {
        "type": "function",
        "function": {
            "name": "app_control",
            "description": "Control macOS applications: open (optionally opening local files/folders with that app), close (graceful quit), list (running GUI apps), frontmost, activate (bring to front), hide, or show.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "open / close / list / frontmost / activate / hide / show"},
                    "name": {"type": "string", "description": "Application name, alias (e.g. VSCode, Photoshop, Safari, WeChat, Preview), or .app path"},
                    "path": {"type": "string", "description": "Optional single file/folder path to open with the app (action='open')"},
                    "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional list of file paths to open with the app (action='open')"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_layout",
            "description": "Arrange macOS app windows within the visible screen frame (avoiding menu bar and Dock): left, right, top, bottom, maximize, center, quarters, thirds, or info (read window & screen bounds).",
            "parameters": {
                "type": "object",
                "properties": {
                    "layout": {"type": "string", "description": "left / right / top / bottom / maximize / center / top_left / top_right / bottom_left / bottom_right / left_third / right_third / left_two_thirds / right_two_thirds / info"},
                    "app": {"type": "string", "description": "Optional target app name or alias (omit for frontmost app)"},
                },
                "required": ["layout"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "Read or write the macOS system clipboard.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "read / write"},
                    "text": {"type": "string", "description": "Text to copy to clipboard (action='write')"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Save an important user preference or fact into persistent long-term memory across sessions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "Short note to remember"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mac_system_control",
            "description": "Control macOS system settings: volume/mute (get_volume/set_volume/mute/unmute/toggle_mute), appearance (dark_mode), notifications (notify), sleep (requires confirmation), and sleep prevention (caffeinate/caffeinate_status/caffeinate_stop; starting requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "get_volume / set_volume / mute / unmute / toggle_mute / dark_mode / notify / sleep / caffeinate / caffeinate_status / caffeinate_stop"},
                    "volume": {"type": "integer", "description": "Target volume percentage (0-100) for set_volume"},
                    "mode": {"type": "string", "description": "dark_mode option: dark / light / toggle / status"},
                    "title": {"type": "string", "description": "Notification title for notify"},
                    "subtitle": {"type": "string", "description": "Optional notification subtitle"},
                    "message": {"type": "string", "description": "Notification body text for notify"},
                    "sound": {"type": "string", "description": "Optional macOS alert sound name"},
                    "minutes": {"type": "integer", "description": "Duration in minutes for caffeinate (default 30, max 1440)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "Read-only macOS hardware & network status: battery, disk, memory, cpu, wifi, or all (supports comma-separated combinations like 'battery,disk,memory').",
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {"type": "string", "description": "all (default) / battery / disk / memory / cpu / wifi (comma-separated allowed)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_screen",
            "description": "Capture screen using macOS screencapture (fullscreen, interactive selection, or window) with optional direct offline Apple Vision OCR (ocr=true). Saving a fullscreen capture requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "description": "fullscreen (default) / selection (interactive drag) / window (interactive click)"},
                    "ocr": {"type": "boolean", "description": "Run offline Apple Vision OCR on the captured image (default false)"},
                    "dst": {"type": "string", "description": "Optional save path (omit for temporary OCR-only capture)"},
                    "save": {"type": "boolean", "description": "Keep the captured PNG file on disk"},
                    "delay": {"type": "integer", "description": "Optional delay in seconds (0-30)"},
                    "sound": {"type": "boolean", "description": "Play shutter sound (default false)"},
                },
                "required": [],
            },
        },
    },
    # ---- Safari, Bookmarks, Web & Video ----
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open an http(s) webpage in the default browser. Accepts full URLs, domains, common site names, or arbitrary site names (resolved via web lookup).",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http(s) URL, domain, or website name"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_tabs",
            "description": "Control Safari tabs: get active tab (current), list all tabs (list), switch by index/query/regex (switch), close matching tabs (close, requires confirmation), or close duplicates (close_duplicates, requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "current / list / switch / close / close_duplicates"},
                    "query": {"type": "string", "description": "Optional title or URL substring filter"},
                    "regex": {"type": "string", "description": "Optional regex filter"},
                    "index": {"type": "integer", "description": "Optional 1-based tab index from list"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_history",
            "description": "Read-only search over local Safari history SQLite database by keyword, regex, and recency (days); set open_first=true to reopen the top match.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional title or URL keyword"},
                    "regex": {"type": "string", "description": "Optional regex filter"},
                    "days": {"type": "integer", "description": "Optional: last N days"},
                    "limit": {"type": "integer", "description": "Max items to return (default 20)"},
                    "open_first": {"type": "boolean", "description": "Open the top matched URL in browser (default false)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bookmarks",
            "description": "Manage local bookmarks: list, add (url='current' bookmarks the active Safari tab), open, or delete (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / add / open / delete"},
                    "name": {"type": "string", "description": "Bookmark name (optional when bookmarking active tab)"},
                    "url": {"type": "string", "description": "URL, site name, or 'current' for action='add'"},
                    "query": {"type": "string", "description": "Optional filter keyword for action='list'"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web and fetch live structured instant_answer data (weather, FX, stocks/indices, gold/silver, crypto, world time). Supports site_filter, freshness, regex filtering, and concurrent fetch_top excerpts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query or URL"},
                    "site": {"type": "string", "description": "Optional search engine: google / bing / brave / duckduckgo / baidu / bilibili / youtube"},
                    "site_filter": {"type": "string", "description": "Only set when user explicitly restricts to a domain, e.g. 'github.com'"},
                    "freshness": {"type": "string", "description": "Only set when user specifies recency: day / week / month / year"},
                    "regex": {"type": "string", "description": "Optional regex to filter results"},
                    "fetch_top": {"type": "integer", "description": "Optional: concurrently fetch excerpts from the top 1-3 results"},
                    "open_first": {"type": "boolean", "description": "Open the first result in browser (default false)"},
                    "open_browser": {"type": "boolean", "description": "Open search engine page in browser (default false)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web",
            "description": "Fetch public http(s) webpage text (fast curl with automatic headless WebKit JS fallback). Supports url='current' for active Safari tab, extract_links, and regex extraction.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http(s) URL, domain, or 'current' for active Safari tab"},
                    "regex": {"type": "string", "description": "Optional regex to extract matching lines/snippets"},
                    "extract_links": {"type": "boolean", "description": "Extract page links (default false)"},
                    "render_js": {"type": "boolean", "description": "Optional: true forces WebKit JS rendering, false disables JS fallback"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_file",
            "description": "Safely download a public http(s) file into the working dir or home directory (default ~/Downloads, 200 MB max). Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http(s) download URL (or 'current' for active Safari tab)"},
                    "dst": {"type": "string", "description": "Optional destination path or directory (defaults to ~/Downloads/<filename>)"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_video",
            "description": "Search videos on YouTube or Bilibili and optionally open the chosen result in browser (supports index and sorting by views or newest).",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube or bilibili"},
                    "query": {"type": "string", "description": "Video search query"},
                    "index": {"type": "integer", "description": "1-based result index to open (default 1)"},
                    "sort": {"type": "string", "description": "Optional sort order: 'newest' or 'views'"},
                    "open_browser": {"type": "boolean", "description": "Open the selected video page in browser (default true)"},
                },
                "required": ["site", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_creator",
            "description": "Resolve a creator's real YouTube channel handle or Bilibili UID and homepage URL; set open_search_page=true to open the creator search page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube or bilibili"},
                    "name": {"type": "string", "description": "Creator name"},
                    "open_search_page": {"type": "boolean", "description": "Open the site's creator search page directly (default false)"},
                },
                "required": ["site", "name"],
            },
        },
    },
    # ---- Apple Native Productivity ----
    {
        "type": "function",
        "function": {
            "name": "finder",
            "description": "macOS Finder integration: action='selection' reads currently selected paths and active folder; action='reveal' highlights a local file or folder in Finder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "selection / reveal"},
                    "path": {"type": "string", "description": "Local file or folder path for action='reveal'"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_notes",
            "description": "Apple Notes integration: list recent notes, search by keyword/regex, read full text, or create a note (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / search / read / create"},
                    "query": {"type": "string", "description": "Keyword or regex for search (or title lookup for read)"},
                    "title": {"type": "string", "description": "Note title for read or create"},
                    "body": {"type": "string", "description": "Note body text for create"},
                    "folder": {"type": "string", "description": "Optional folder name"},
                    "note_id": {"type": "string", "description": "Optional exact note_id for read"},
                    "regex": {"type": "boolean", "description": "Treat query as regex during search (default false)"},
                    "limit": {"type": "integer", "description": "Max notes to return (default 20, max 50)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_reminders",
            "description": "Apple Reminders integration: lists (show lists), list (query tasks), create (supports EN/ZH/JA relative due dates & priority, requires confirmation), complete (mark done, requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "lists / list / create / complete"},
                    "title": {"type": "string", "description": "Reminder title for create or complete"},
                    "due": {"type": "string", "description": "Optional due date/time, e.g. '2026-12-08 09:00', 'tomorrow at 3pm', 'Friday 5pm'"},
                    "list_name": {"type": "string", "description": "Optional list name"},
                    "notes": {"type": "string", "description": "Optional notes for create"},
                    "priority": {"type": "string", "description": "Optional priority: high / medium / low / none"},
                    "flagged": {"type": "boolean", "description": "Flag the reminder on create"},
                    "query": {"type": "string", "description": "Title/notes keyword filter only (leave empty for date queries like 'today')"},
                    "due_before": {"type": "string", "description": "Filter reminders due on or before this date/time"},
                    "include_completed": {"type": "boolean", "description": "Include completed reminders in list (default false)"},
                    "reminder_id": {"type": "string", "description": "Optional exact reminder_id for complete"},
                    "limit": {"type": "integer", "description": "Max reminders to return (default 30)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_calendar",
            "description": "Apple Calendar integration: calendars (list calendars), events (query date range with RRULE recurrence expansion, defaults to 2 days), create (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "calendars / events / create"},
                    "start": {"type": "string", "description": "Start date/time"},
                    "end": {"type": "string", "description": "End date/time (defaults to +1h or all-day on create)"},
                    "days": {"type": "integer", "description": "Number of days to query for events (default 2, max 90)"},
                    "title": {"type": "string", "description": "Event title for create"},
                    "calendar": {"type": "string", "description": "Optional calendar name"},
                    "location": {"type": "string", "description": "Optional location for create"},
                    "notes": {"type": "string", "description": "Optional notes for create"},
                    "all_day": {"type": "boolean", "description": "Create an all-day event"},
                    "query": {"type": "string", "description": "Title/location keyword filter only (leave empty for date queries; use start/days)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_shortcuts",
            "description": "macOS Shortcuts integration: list shortcuts, list folders, or run a named shortcut with optional text or local file inputs (running requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / folders / run"},
                    "name": {"type": "string", "description": "Shortcut name for action='run'"},
                    "query": {"type": "string", "description": "Optional keyword filter for action='list'"},
                    "folder": {"type": "string", "description": "Optional folder filter for action='list'"},
                    "input_text": {"type": "string", "description": "Optional text input for action='run'"},
                    "input_files": {"type": "array", "items": {"type": "string"}, "description": "Optional local file paths for action='run'"},
                },
                "required": ["action"],
            },
        },
    },
    # ---- Dynamic Lazy Loader ----
    {
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": "Dynamically load a domain tool pack on demand: files, documents, safari, web, video, system, or apple.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pack": {"type": "string", "description": "files / documents / safari / web / video / system / apple"},
                },
                "required": ["pack"],
            },
        },
    },
]
