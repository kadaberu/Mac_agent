"""Ollama / OpenAI / Anthropic function-calling tool schemas."""


def _field(kind, description, items=None):
    field = {"type": kind, "description": description}
    if items:
        field["items"] = {"type": items}
    return field


def _string(description):
    return _field("string", description)


def _integer(description):
    return _field("integer", description)


def _boolean(description):
    return _field("boolean", description)


def _strings(description):
    return _field("array", description, items="string")


def _tool(tool_name, description, required=(), **properties):
    return {
        "type": "function",
        "function": {
            "name": tool_name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(required),
            },
        },
    }


TOOLS = [
    # Files, search, and archives
    _tool("scan_folder", "List files and subdirectories with paths, sizes, and text-readability status.",
          path=_string("Directory path, relative to the working directory or absolute. Default: .")),
    _tool("read_file", "Read plain text or source files up to 512 KB and 30,000 returned characters. "
          "Sensitive credentials require confirmation. Use read_document for documents.",
          ("path",), path=_string("Local file path.")),
    _tool("write_file", "Create or replace text files within the working directory or home. "
          "Requires confirmation and supports /undo.",
          ("path", "content"), path=_string("Destination within the working directory or home."),
          content=_string("Full text to write.")),
    _tool("move_file", "Move or rename a file or directory within the working directory or home. "
          "Requires confirmation and supports /undo.",
          ("src", "dst"), src=_string("Source path."), dst=_string("Destination path or directory.")),
    _tool("copy_file", "Copy a file or directory to a destination within the working directory or home, "
          "without overwriting existing targets. Requires confirmation and supports /undo.",
          ("src", "dst"), src=_string("Readable source path anywhere on disk."),
          dst=_string("Destination path or parent directory within the working directory or home.")),
    _tool("delete_file", "Move items to ~/.Trash, never permanently delete. Requires confirmation and supports /undo.",
          ("path",), path=_string("File or directory within the working directory or home.")),
    _tool("search_text", "Search names or contents in a file or directory. "
          "Optional web fallback runs only when local search finds no match.",
          ("query",), query=_string("Keyword or Python regex."),
          path=_string("File or directory. Default: ."),
          regex=_boolean("Interpret query as regex. Default: false."),
          case_sensitive=_boolean("Case-sensitive match. Default: false."),
          show_lines=_boolean("Include matching line numbers and snippets. Default: false."),
          web_fallback=_boolean("Allow web fallback when no local match and regex is false. Default: true."),
          open_first=_boolean("Open the first web fallback result. Default: false.")),
    _tool("spotlight_search", "Search local files with macOS Spotlight and optional regex post-filtering. "
          "Query is optional when ext, days, or regex is given.",
          query=_string("Name or content keyword."),
          scope=_string("Directory scope. Default: home."),
          ext=_string("Comma-separated file extensions."),
          days=_integer("Maximum file age in days."),
          name_only=_boolean("Match names only. Default: false."),
          regex=_string("Optional Python regex on matched names."),
          limit=_integer("Maximum results. Default: 30.")),
    _tool("regex_replace", "Preview or apply UTF-8/GBK/Shift-JIS-preserving replacements or batch renames. "
          "Checks collisions, requires confirmation, and supports /undo.",
          ("path", "pattern", "replacement"),
          path=_string("Target file or directory within the working directory or home."),
          pattern=_string("Regular expression."),
          replacement=_string("Replacement text; supports backreferences such as \\1."),
          mode=_string("content (default) or rename."),
          case_sensitive=_boolean("Case-sensitive. Default: true."),
          dry_run=_boolean("Preview without changing files. Default: false."),
          file_glob=_string("Optional filename or relative-path glob, such as *.py.")),
    _tool("create_archive", "Create a .zip archive. Requires confirmation.",
          ("files", "output"), files=_strings("Files or directories to include."),
          output=_string("Output .zip path within the working directory or home.")),
    _tool("extract_archive", "Extract a .zip archive with zip-slip protection. Requires confirmation.",
          ("src", "dst"), src=_string("Source .zip path."),
          dst=_string("Destination within the working directory or home.")),
    _tool("backup_folder", "Copy a folder to a timestamped backup, skipping hidden files and symlinks. "
          "Requires confirmation.",
          ("src", "dst"), src=_string("Source directory."),
          dst=_string("Destination within the working directory or home.")),

    # Documents and media
    _tool("read_document", "Read PDF (with offline Vision OCR for scans), Word, RTF, PowerPoint "
          "(including legacy math glyph repair), or Excel documents.",
          ("path",), path=_string("Path to .pdf, .docx, .doc, .rtf, .pptx, .ppt, or .xlsx."),
          pages=_string("PDF pages or PPT slide range, e.g. 1-5 or 1,3,5-8."),
          slides=_string("PPTX slide range; alias for pages."),
          sheet=_string("Excel sheet name."),
          max_rows=_integer("Maximum rows per Excel sheet. Default: 200."),
          ocr=_boolean("PDF only: force OCR, or false to disable automatic OCR fallback.")),
    _tool("ocr_image", "Run offline macOS Vision OCR on an image or scanned PDF.",
          ("path",), path=_string("Local image or PDF path."),
          pages=_string("Optional PDF page range, e.g. 1-3.")),
    _tool("pdf_tools", "Inspect, merge, or split PDFs, or make a PDF from images. Writes require confirmation.",
          ("action",), action=_string("info, merge, split, or images_to_pdf."),
          path=_string("Source PDF for info or split."),
          files=_strings("Input PDFs or images."),
          pages=_string("Page range for split, e.g. 1-5,8."),
          dst=_string("Output .pdf path within the working directory or home.")),
    _tool("convert_file", "Convert PPT, Word, Markdown, RTF, HTML, or TXT to PDF, or convert supported text "
          "formats among md/doc/docx/rtf/html/txt. Uses macOS tools without LibreOffice; requires confirmation.",
          ("src", "dst"), src=_string("Source path."),
          dst=_string("Destination with target extension, within the working directory or home.")),
    _tool("process_image", "Resize or convert images with macOS sips. Requires confirmation.",
          ("src", "dst"), src=_string("Source image path."),
          dst=_string("Output path within the working directory or home."),
          resize=_string("Percentage, e.g. 50%, or maximum dimension, e.g. 1024."),
          format=_string("Output format: jpg, png, bmp, tiff, or gif.")),

    # Applications and system
    _tool("app_control", "Open, close, list, activate, hide, or show macOS applications; open local files with an app.",
          ("action",), action=_string("open, close, list, frontmost, activate, hide, or show."),
          name=_string("Application name, alias, or .app path."),
          path=_string("Optional file or folder to open."),
          paths=_strings("Optional file paths to open.")),
    _tool("window_layout", "Arrange macOS windows within the visible screen frame, avoiding the menu bar and Dock, "
          "or inspect bounds.",
          ("layout",), layout=_string(
              "left, right, top, bottom, maximize, center, top_left, top_right, bottom_left, bottom_right, "
              "left_third, right_third, left_two_thirds, right_two_thirds, or info."),
          app=_string("Target application. Default: frontmost.")),
    _tool("clipboard", "Read or write the macOS clipboard.",
          ("action",), action=_string("read or write."),
          text=_string("Text to copy when action is write.")),
    _tool("remember", "Save a preference or fact to persistent long-term memory.",
          ("content",), content=_string("Short note to remember.")),
    _tool("mac_system_control", "Control volume, appearance, notifications, sleep, and sleep prevention; "
          "some actions require confirmation.",
          ("action",), action=_string(
              "get_volume, set_volume, mute, unmute, toggle_mute, dark_mode, notify, sleep, caffeinate, "
              "caffeinate_status, or caffeinate_stop."),
          volume=_integer("Volume percentage from 0 to 100."),
          mode=_string("dark_mode: dark, light, toggle, or status."),
          title=_string("Notification title."),
          subtitle=_string("Notification subtitle."),
          message=_string("Notification body."),
          sound=_string("macOS alert sound."),
          minutes=_integer("Caffeinate duration in minutes. Default: 30, maximum: 1440.")),
    _tool("system_status", "Read-only battery, disk, memory, CPU, and Wi-Fi status.",
          section=_string("all, battery, disk, memory, cpu, wifi, or comma-separated sections. Default: all.")),
    _tool("capture_screen", "Capture the screen with optional offline Vision OCR. "
          "Saving a full-screen capture requires confirmation.",
          mode=_string("fullscreen, selection, or window. Default: fullscreen."),
          ocr=_boolean("Run offline OCR. Default: false."),
          dst=_string("Optional save path."),
          save=_boolean("Keep the captured PNG."),
          delay=_integer("Capture delay in seconds, from 0 to 30."),
          sound=_boolean("Play shutter sound. Default: false.")),

    # Safari, web, and video
    _tool("open_url", "Open an http(s) page in the default browser; website names may be resolved via web lookup.",
          ("url",), url=_string("http(s) URL, domain, or site name.")),
    _tool("browser_tabs", "Read, switch, or close Safari tabs. Closing tabs requires confirmation.",
          ("action",), action=_string("current, list, switch, close, or close_duplicates."),
          query=_string("Optional title or URL substring."),
          regex=_string("Optional regex filter."),
          index=_integer("Optional 1-based tab index.")),
    _tool("browser_history", "Search local Safari history; optionally reopen the first match.",
          query=_string("Optional title or URL keyword."),
          regex=_string("Optional regex filter."),
          days=_integer("Optional recency in days."),
          limit=_integer("Maximum results. Default: 20."),
          open_first=_boolean("Reopen the first match. Default: false.")),
    _tool("bookmarks", "List, add, open, or delete local bookmarks. Deletion requires confirmation.",
          ("action",), action=_string("list, add, open, or delete."),
          name=_string("Bookmark name."),
          url=_string("URL, site name, or current for the active Safari tab."),
          query=_string("Optional list filter.")),
    _tool("search_web", "Search the web and retrieve live weather, exchange rates, stocks, indices, metals, crypto, "
          "or world time. Supports concurrent excerpts.",
          ("query",), query=_string("Search query or URL."),
          site=_string("Search engine: google, bing, brave, duckduckgo, baidu, bilibili, or youtube."),
          site_filter=_string("Domain restriction only when requested, e.g. github.com."),
          freshness=_string("Recency filter only when requested: day, week, month, or year."),
          regex=_string("Optional regex for result filtering."),
          fetch_top=_integer("Fetch excerpts from the top 1 to 3 results."),
          open_first=_boolean("Open the first result in browser. Default: false."),
          open_browser=_boolean("Open the search page in browser. Default: false.")),
    _tool("fetch_web", "Fetch public http(s) page text, optionally render JavaScript or extract links.",
          ("url",), url=_string("Public http(s) URL, domain, or current Safari tab."),
          regex=_string("Optional regex for extraction."),
          extract_links=_boolean("Extract page links. Default: false."),
          render_js=_boolean("Force or disable WebKit fallback.")),
    _tool("download_file", "Safely download public http(s) files to the working directory or home "
          "(200 MB maximum). Requires confirmation.",
          ("url",), url=_string("Public http(s) URL or current Safari tab."),
          dst=_string("Destination path or directory. Default: ~/Downloads.")),
    _tool("search_video", "Search YouTube or Bilibili and optionally open a result.",
          ("site", "query"), site=_string("youtube or bilibili."),
          query=_string("Video search query."),
          index=_integer("1-based result to open. Default: 1."),
          sort=_string("Optional: newest or views."),
          open_browser=_boolean("Open the selected video. Default: true.")),
    _tool("lookup_creator", "Resolve a creator's verified YouTube handle or Bilibili UID and homepage.",
          ("site", "name"), site=_string("youtube or bilibili."),
          name=_string("Creator name."),
          open_search_page=_boolean("Open the site's creator search page. Default: false.")),

    # Apple apps
    _tool("finder", "Read selected Finder paths and the active folder, or reveal a local path.",
          ("action",), action=_string("selection or reveal."),
          path=_string("Local path for reveal.")),
    _tool("apple_notes", "List recent notes, search, read, or create Apple Notes. Creating requires confirmation.",
          ("action",), action=_string("list, search, read, or create."),
          query=_string("Search keyword or regex; title for read."),
          title=_string("Note title for read or create."),
          body=_string("Note body for create."),
          folder=_string("Optional folder."),
          note_id=_string("Optional exact note ID for read."),
          regex=_boolean("Treat query as regex during search. Default: false."),
          limit=_integer("Maximum notes. Default: 20, maximum: 50.")),
    _tool("apple_reminders", "List or create reminders and mark them complete. "
          "Supports EN/ZH/JA relative due dates and priority; writes require confirmation.",
          ("action",), action=_string("lists, list, create, or complete."),
          title=_string("Reminder title."),
          due=_string("Optional due date/time."),
          list_name=_string("Optional list name."),
          notes=_string("Optional create notes."),
          priority=_string("Optional: high, medium, low, or none."),
          flagged=_boolean("Flag on create."),
          query=_string("Title/notes filter; leave empty for date queries."),
          due_before=_string("Optional due-date upper bound."),
          include_completed=_boolean("Include completed reminders. Default: false."),
          reminder_id=_string("Optional exact ID for completion."),
          limit=_integer("Maximum reminders. Default: 30.")),
    _tool("apple_calendar", "List calendars, query date ranges with recurring-event expansion "
          "(default: 2 days), or create events. Creating requires confirmation.",
          ("action",), action=_string("calendars, events, or create."),
          start=_string("Event query start or create date/time."),
          end=_string("Event query end; create defaults to one hour or all-day."),
          days=_integer("Event query window in days. Default: 2, maximum: 90."),
          title=_string("Event title for create."),
          calendar=_string("Optional calendar name."),
          location=_string("Optional create location."),
          notes=_string("Optional create notes."),
          all_day=_boolean("Create an all-day event."),
          query=_string("Title/location filter; leave empty for date queries.")),
    _tool("apple_shortcuts", "List shortcuts or folders, or run a shortcut. Running requires confirmation.",
          ("action",), action=_string("list, folders, or run."),
          name=_string("Shortcut name for run."),
          query=_string("Optional list filter."),
          folder=_string("Optional list folder filter."),
          input_text=_string("Optional text input for run."),
          input_files=_strings("Optional local file inputs for run.")),

    # Dynamic tool loader
    _tool("load_tools", "Load a domain tool pack on demand.",
          ("pack",), pack=_string("files, documents, safari, web, video, system, or apple.")),
]
