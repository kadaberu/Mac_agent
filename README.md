# Mac Agent

[![CI](https://github.com/kadaberu/Mac_agent/actions/workflows/ci.yml/badge.svg)](https://github.com/kadaberu/Mac_agent/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/kadaberu/Mac_agent?sort=semver)](https://github.com/kadaberu/Mac_agent/releases/latest)
[![Platform](https://img.shields.io/badge/platform-macOS-black?logo=apple)](https://github.com/kadaberu/Mac_agent)

**A zero-dependency, macOS-native AI agent built for local 7B Ollama models and cloud APIs.**

No LangChain, no Playwright, no LibreOffice, no required cloud API keys — just Python stdlib and native macOS frameworks running on top of local [Ollama](https://ollama.com) by default (with optional multi-provider API switching). Sandboxed with confirmation prompts, `/undo`, and trilingual guardrails.

## Highlights

- **Local-first & zero pip dependencies** — runs entirely on Python stdlib + bundled `vendor/pypdf` + native macOS frameworks (`QuickLook`, `WebKit`, `PDFKit`, `Vision`, `textutil`, `mdfind`, `sips`). When using the default local Ollama profile, file contents stay on-device; when switched to a cloud profile, prompts and read files are sent to that configured provider.
- **Native document conversion, OCR & PDF toolkit** — convert `.ppt`/`.pptx`/`.docx`/`.doc`/`.md`/`.rtf`/`.html`/`.txt` to vector PDF without LibreOffice (with automatic Symbol/Wingdings math glyph repair), extract `.pptx`/`.ppt`/`.xlsx` natively, run offline Apple Vision OCR on images & scanned PDFs, and merge/split/images-to-PDF.
- **Spotlight instant search, full regex & local-to-web fallback** — search across your Mac in milliseconds with `spotlight_search` (`mdfind` + optional Python regex), run regex searches/line snippets (`search_text`), encoding-preserving batch regex text replace or file rename (`regex_replace`), filter/extract web results by regex (`search_web`/`fetch_web`), and fall back to web search when a local script is missing.
- **Native Apple productivity & deep macOS control** — unified **Finder** (`finder`: selection & reveal), **Apple Notes** (`apple_notes`), **Reminders** (`apple_reminders`), **Calendar** (`apple_calendar` with RRULE expansion), **Shortcuts** (`apple_shortcuts`), unified **App & Window control** (`app_control` + `window_layout`), system toggles (`mac_system_control`: volume, dark mode, notifications, sleep, `caffeinate`), live hardware/network status (`system_status`), and native `screencapture` chained directly into offline **Apple Vision OCR** (`capture_screen`).
- **Clean modular v1.1 architecture** — 39 consolidated, non-overlapping tools (with backward-compatible alias routing) organized across focused single-responsibility modules (`core`, `fast_path`, `cli`, `guards`, `paths`, `i18n`, `profiles`, `ollama_client`, and `tools/{osascript_util,apple_parsing,apple_apps,system,mac_control,browser,http_client,web_search,instant_data,video,files,documents,macos_native}`).
- **Fuzzy official-site resolution & instant URL direct-open** — paste a bare URL or domain (`https://github.com/kadaberu/Mac_agent`, `arxiv.org/abs/2303.08774`) for instant ~15 ms direct opening, or open/fetch *any* unlisted website by name (`open HuggingFace`, `open arXiv`, `open StackOverflow`, `open MDN`) via relevance-checked web lookup (~250 ms, 10-minute cache).
- **Low-latency optimizations** — trilingual (English / Chinese / Japanese) zero-LLM fast-path (~15–140 ms for simple `open`/`close`/bookmarks/clipboard/volume/Finder selection/Shortcuts/running apps/dark mode toggle), word-bounded intent routing + dynamic lazy tool loading (`load_tools` across 7 domain packs), streaming chat output, `keep_alive` model residency, parallel `os.scandir` + `rg`, causal-order parallel reads, parallel proxy probing, and a 120 s TTL cache.
- **Trilingual anti-hallucination guardrails** — detects and corrects fabricated JSON, malformed `</tool_call>` leaks, fake image links, unverified completion claims, system-directory read refusals, and half-finished plans across English, Chinese, and Japanese.
- **Defense-in-depth safety** — sensitive credential reads and post-read external URLs require explicit confirmation, `fetch_web`/`open_url`/`download_file` restrict to `http(s)` with SSRF blocking, all mutations require `y` confirmation and support `/undo`, deletions go to `~/.Trash`, and no arbitrary shell execution tool is exposed.

## How It Works

```mermaid
flowchart LR
    U["User Prompt (EN / ZH / JA)"] --> FP{"Fast-Path Match?"}
    FP -- "Yes (~15–20 ms)" --> EXEC["Direct Execution (URL / App / Bookmarks / Clipboard)"]
    FP -- "No" --> RT{"Intent Router"}
    RT -- "Pure Chat" --> CHAT["Streaming Local Ollama Reply"]
    RT -- "Task / Tool" --> GRP["Lean Core + Dynamic Lazy Tool Loading (load_tools)"]
    GRP --> LLM["Local Ollama Inference + Anti-Hallucination Guards"]
    LLM --> RO["Read-Only Tools (Parallel)"]
    LLM --> WR["Write / Mutate Tools (Plan + y Confirm + Audit Log)"]
```

## Project Structure

```text
Mac_agent/
├── agent.py                 # Lightweight CLI entry point
├── agent/                   # Core modular package
│   ├── __init__.py          # Public exports (Agent, main, constants)
│   ├── __main__.py          # Allows `python3 -m agent`
│   ├── config.py            # Environment variables, limits, aliases, word-bounded intent regexes
│   ├── i18n.py              # Trilingual (EN / ZH / JA) detection & UI message catalog
│   ├── profiles.py          # Multi-provider profile store & macOS Keychain API key vault
│   ├── schemas.py           # 39 unified function-calling tool schemas (incl. dynamic load_tools)
│   ├── ollama_client.py     # Multi-backend client (Ollama, OpenAI-compatible, Anthropic Claude)
│   ├── paths.py             # Path sandbox resolver, loose filename matching, confirmation, audit log
│   ├── guards.py            # Chat/tool routing, anti-hallucination guards, pair-safe trimming
│   ├── fast_path.py         # Trilingual (EN / ZH / JA) zero-LLM fast-path dispatcher
│   ├── cli.py               # Interactive REPL, slash commands (/use, /profile, /undo, ...), CLI entry
│   ├── core.py              # Core Agent state machine, prompt builder, streaming run_turn loop
│   └── tools/
│       ├── __init__.py      # Declarative 39-tool dispatcher, parallel read policy, legacy alias layer
│       ├── osascript_util.py # Shared AppleScript/JXA runner, escaping, trilingual TCC hints, JS helpers
│       ├── apple_parsing.py # Pure-Python EN/ZH/JA datetime parser, RRULE expander, Notes HTML formatter
│       ├── apple_apps.py    # Finder (selection/reveal), Apple Notes, Reminders, Calendar, Shortcuts
│       ├── system.py        # Unified app lifecycle (app_control), window tiling, clipboard, memory
│       ├── mac_control.py   # Volume/dark mode/notify/sleep/caffeinate, hardware status, screenshot+OCR
│       ├── browser.py       # Safari tab control, SQLite history search, and local bookmarks
│       ├── http_client.py   # Curl transport, proxy probing, retry policy, thread-safe TTL caches, HTML text
│       ├── web_search.py    # Brave/Bing/DDG search, anti-poison filter, instant answers, fetch_web, download
│       ├── instant_data.py  # Live instant answers (weather, FX, stocks/indices, gold/silver, crypto, world time)
│       ├── video.py         # YouTube & Bilibili video search, creator lookup, media metadata
│       ├── files.py         # os.scandir scan, Spotlight (mdfind), regex search/replace/rename, zip, backup
│       ├── documents.py     # Unified read_document (PDF/Word/RTF/PPT/Excel), Vision OCR, conversion, PDF tools
│       └── macos_native.py  # Cached Swift WebKit/PDFKit/Vision helpers (PDF, OCR, JS render) & glyph repair
├── tests/
│   ├── test_agent.py        # Core, routing, tools, Apple & trilingual regression tests
│   └── test_security_and_lint.py # Security hardening tests & zero-dep stdlib AST linter
├── verify_network.py        # End-to-end live network verification script
├── verify_apple.py          # Read-only native macOS & TCC permission self-check script
├── pyproject.toml           # Standard PEP 621 packaging metadata (zero pip deps)
├── install.sh               # Installs package to ~/.local/share/agent & links ~/.local/bin/*
├── run-agent                # `run` command wrapper
├── vendor/                  # Vendored pypdf + typing_extensions (see vendor/README.md)
├── README.md                # Documentation
└── LICENSE                  # MIT License
```

## Requirements

- macOS (tested on Apple Silicon) with Python 3.9+
- [Ollama](https://ollama.com) with a local Qwen model:

  ```zsh
  ollama pull qwen2.5:7b-instruct-q4_K_M
  ```

- Optional (for extra capabilities — not required, everything works without them):
  - `yt-dlp` for richer YouTube channel/video metadata (`brew install yt-dlp`; native YouTube search works out of the box without it)
  - Xcode Command Line Tools (`xcode-select --install`) for cached native Swift PDF/OCR helpers (included on most developer Macs)
  - `ripgrep` (`rg`) for faster local full-text search (falls back to `grep` automatically)
  - [LibreOffice](https://www.libreoffice.org) only needed as optional fallback for rare reverse pairs like `pdf → docx`

## Installation

Clone the repository (or download an archive from [Releases](https://github.com/kadaberu/Mac_agent/releases/latest)) and run `install.sh`:

```zsh
git clone https://github.com/kadaberu/Mac_agent.git
cd Mac_agent
./install.sh
```

`install.sh` installs the package cleanly into `~/.local/share/agent` and installs two commands into `~/.local/bin` (or `~/bin`): `agent` and `run`. Make sure [Ollama](https://ollama.com) is installed and the model is pulled (`ollama pull qwen2.5:7b-instruct-q4_K_M`); if Ollama is not running when you start `agent`, it is launched automatically.

## Quick Start

Start an interactive REPL session (with persistent command history and built-in slash commands `/use`, `/profile`, `/model`, `/root`, `/lang`, `/clear`, `/memory`, `/undo`, `/help`):

```zsh
agent
```

Switch seamlessly between local Ollama and any mainstream API (Claude, DeepSeek, OpenAI, Gemini, OpenRouter, Qwen, Groq, LM Studio, llama.cpp) — API keys are stored securely in **macOS Keychain**:

```zsh
# Inside the REPL
/profile add deepseek    # prompts once, saves key to macOS Keychain
/profile add claude      # native Anthropic Messages API
/use ollama              # instant switch back to offline local model
/use claude              # instant switch to Claude
```

Run a one-shot command:

```zsh
agent --root ~/Projects "move all .md files in docs to archive/"
agent --profile deepseek "summarize README.md"
```

Replies, fast-path commands, folder aliases, Apple Vision OCR, and interactive prompts automatically adapt to **English, Chinese, and Japanese** (`auto` by default, or switch manually via `/lang en|zh|ja` or `--lang`).

### Common Examples

```zsh
# Instant fast-path (~15-20 ms for bare URLs, known sites/apps; ~250 ms for fuzzy unlisted sites)
agent "https://github.com/kadaberu/Mac_agent"
agent "arxiv.org/abs/2303.08774"
agent "open YouTube"
agent "open Safari"
agent "close Safari"
agent "open HuggingFace"
agent "open StackOverflow"

# Regex search, batch replace/rename, and web regex extraction
agent "regex search '^def\s+test_\d+' in tests/ and show matching lines"
agent "batch rename IMG_(\d+).jpg to photo_\1.jpg in Desktop/Photos"
agent "fetch https://www.python.org and extract versions matching 'Python 3\.\d+\.\d+'"

# Local script/file search with automatic web fallback
agent "find local clean_cache.py script; if not found, search online and open it"

# Live web search & clean page summarization
agent "search Python official docs and summarize the main sections"
agent "fetch python.org and summarize"

# Documents, slides, spreadsheets, OCR, PDF toolkit, archives, and memory
agent "convert Desktop/lecture.ppt to PDF and save to Desktop/lecture.pdf"
agent "read slides.pptx and summarize the main topics"
agent "read grades.xlsx and calculate the average score"
agent "OCR Desktop/screenshot.png and extract all text"
agent "merge Desktop/part1.pdf and Desktop/part2.pdf into Desktop/full.pdf"
agent "find all PDFs modified in the last 7 days containing 'circuit' using Spotlight"
agent "zip Desktop/Photos into Downloads/photos.zip"
agent "resize image.png to 50% and convert to jpg"
agent "remember: I prefer concise bullet summaries"

# Apple native productivity (Finder, Notes, Reminders, Calendar, Shortcuts)
agent "merge the PDFs currently selected in Finder into Desktop/combined.pdf"
agent "reveal Desktop/report.pdf in Finder"
agent "search my Apple Notes for passport renewal"
agent "add a reminder for tomorrow at 9:00 AM to submit expense report"
agent "what is on my calendar today and tomorrow?"
agent "list my Apple Shortcuts"

# App & window tiling, system controls, hardware status, and screenshot OCR
agent "open current folder in VSCode"
agent "tile Safari to the left half and Terminal to the right half"
agent "set volume to 40 and toggle dark mode"
agent "check my Mac battery, disk space, memory, and Wi-Fi status"
agent "capture a selection of the screen, run OCR, and translate the text to English"

# Video & creator lookup
agent "play the most-viewed piano tutorials on YouTube"
agent "go to MrBeast's homepage and show his recent videos"
```

Common macOS folder names (`Desktop`, `Downloads`, `Documents`, `Pictures`, `Movies`) are mapped automatically to your home directory, and filenames without extensions are loosely matched against files in the target folder.

## Configuration

Configure via `MAC_AGENT_*` environment variables (legacy `QWEN_AGENT_*` names remain supported as fallback):

| Variable | Default | Description |
| --- | --- | --- |
| `MAC_AGENT_PROFILE` | `ollama` | Active saved profile or preset (`ollama`, `claude`, `deepseek`, `openai`, `gemini`, `openrouter`, `lmstudio`, ...) |
| `MAC_AGENT_BACKEND` | auto | Backend protocol override (`ollama`, `openai`, `anthropic`) |
| `MAC_AGENT_BASE_URL` | auto | API base URL override |
| `MAC_AGENT_API_KEY` | macOS Keychain | Optional API key override (otherwise read from macOS Keychain or provider env var) |
| `MAC_AGENT_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Model name override |
| `MAC_AGENT_LANG` | `auto` | Interface & reply language (`auto`, `en`, `zh`, `ja`) |
| `MAC_AGENT_PROFILES` | `~/.local-file-agent/profiles.json` | Saved provider profiles (metadata only; keys live in Keychain) |
| `MAC_AGENT_OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama server address |
| `MAC_AGENT_KEEP_ALIVE` | `15m` | How long Ollama keeps the model warm in memory |
| `MAC_AGENT_PROXY` | auto-detected | Optional HTTP proxy (auto-probes local ports `7890/7897/7891/1080/8888/10809` in parallel) |
| `MAC_AGENT_AUDIT` | `~/.local-file-agent/audit.log` | JSONL audit log path (also powers `/undo`) |
| `MAC_AGENT_MEMORY` | `~/.local-file-agent/memory.md` | Persistent long-term memory file |
| `MAC_AGENT_BOOKMARKS` | `~/.local-file-agent/bookmarks.json` | Local bookmark store |
| `MAC_AGENT_HISTORY` | `~/.local-file-agent/history` | Persistent REPL command history |

## Tools (39 Unified Built-in)

| Category | Tools | Capabilities |
| --- | --- | --- |
| **Dynamic Loading** | `load_tools` | Dynamically mounts domain tool packs (`files`, `documents`, `safari`, `web`, `video`, `system`, `apple`) on demand so 7B local models stay fast and focused |
| **Apple Productivity** | `finder`, `apple_notes`, `apple_reminders`, `apple_calendar`, `apple_shortcuts` | Finder selection & file reveal (`open -R`), Apple Notes search/read/create, Reminders list/create/complete, Calendar queries (with RRULE recurrence expansion) & creation, and macOS Shortcuts list/run with text or file inputs (writes & runs require `y` confirmation and are audited) |
| **Apps, Windows & System** | `app_control`, `window_layout`, `mac_system_control`, `system_status`, `capture_screen`, `clipboard`, `remember` | Unified app open (with optional file/folder paths), quit, running list/focus/hide; `NSScreen`-aware window tiling (`left`/`right`/`maximize`/`center`/thirds/quarters); volume/mute, dark mode, notifications, confirmed sleep & `caffeinate`; live battery/disk/RAM/CPU/Wi-Fi status; native `screencapture` chained directly into offline Apple Vision OCR; clipboard & long-term memory |
| **Files & Backup** | `scan_folder`, `read_file`, `write_file`, `move_file`, `copy_file`, `delete_file`, `regex_replace`, `backup_folder` | Fast `os.scandir` listing, text read/write, safe move/copy, Trash-only delete, batch regex text replace & collision-safe batch file rename (`dry_run` preview + single confirmation), timestamped backup |
| **Search & Archive** | `search_text`, `spotlight_search`, `create_archive`, `extract_archive` | Parallel filename + content search with full Python regex & line numbers (`show_lines`) and web fallback; macOS Spotlight (`mdfind`) millisecond search + regex filtering; safe zip/unzip |
| **Documents, OCR & PDF** | `read_document`, `ocr_image`, `pdf_tools`, `convert_file`, `process_image` | Unified extension-aware reader for PDF (bundled `pypdf` + automatic offline Apple Vision OCR), Word (`.docx`/`.doc`), RTF, PowerPoint (`.pptx`/`.ppt` with math glyph repair), and Excel (`.xlsx`); standalone Vision OCR; native PDF conversion (no LibreOffice); PDF `info`/`merge`/`split`/`images_to_pdf`; macOS `sips` image processing |
| **Safari & Bookmarks** | `browser_tabs`, `browser_history`, `open_url`, `bookmarks` | Safari active tab reading, tab listing/switching/closing/deduping, local Safari history search (with regex & date filter), fuzzy site opening, and unified bookmark management (`list`/`add`/`open`/`delete`, including bookmarking the active Safari tab) |
| **Web & Video** | `search_web`, `fetch_web`, `download_file`, `search_video`, `lookup_creator` | Real structured web search (`site_filter`, `freshness`, progressive auto-relaxation retry, `regex`, concurrent `fetch_top`, live instant answers); HTML + automatic headless WebKit JS rendering; confirmed file downloads; video & creator lookup |

## Security Model

- **Reads & Sensitive Files**: Normal text files anywhere on disk can be read; sensitive credential/key files (`.env`, `~/.ssh/*`, `~/.aws/*`, `~/.gnupg/*`, `~/.netrc`, `*.pem`/`*.key`, Keychain files) require explicit `y` confirmation and are audited without logging contents. **Data privacy note**: read contents are sent to your currently active model backend (on-device only when using local Ollama / LM Studio; transmitted to the provider API when using a cloud profile).
- **URL Allowlist, SSRF & Exfiltration Gate**: `fetch_web`, `open_url`, and `download_file` strictly allow `http://` and `https://` (`file://` and custom URL schemes are rejected, and `curl` enforces `--proto =http,https`). `fetch_web` and `download_file` block loopback, private, link-local, `.local`, and cloud-metadata IPs (SSRF protection). After local files are read in a turn, unexpected external URL requests require explicit `y` confirmation showing the full target URL.
- **Writes & Reversible `/undo`**: All write/modify tools (`write_file`, `move_file`, `copy_file`, `delete_file`, `regex_replace`, `convert_file`, `pdf_tools`, `process_image`, archive/backup) are confined to `--root` and `~/`, require explicit `y` confirmation, avoid silent directory overwrites, preserve original UTF-8/GBK/Shift-JIS encodings, and automatically back up overwritten files so `/undo` can restore writes, content replacements, copies, moves, deletions, and batch renames (with transactional rollback).
- **Trash-only Deletion**: `delete_file` moves targets into `~/.Trash` (with timestamp disambiguation on collision) and never permanently removes files.
- **Keychain & Audit Trail**: Cloud API keys are saved to macOS Keychain via `security -i` stdin (never passed in command-line arguments), and all mutations and confirmed sensitive actions are appended to `~/.local-file-agent/audit.log`.
- **No Arbitrary Shell**: The model cannot run arbitrary bash/zsh commands.

## Development & Testing

Run the offline unit test suite (zero external dependencies):

```zsh
python3 -m unittest discover -s tests -v
```

Run live manual verification scripts (read-only, non-destructive):

```zsh
# Live network checks (proxy detection, search_web, fetch_web, video & creator lookup)
python3 verify_network.py

# Native macOS & TCC permission self-check (Finder, Notes, Reminders, Calendar, Shortcuts, Windows, Volume, Screenshot)
python3 verify_apple.py --lang en   # supports en / zh / ja; add --skip-screenshot for non-interactive runs
```

After making changes locally, redeploy to `~/.local/bin`:

```zsh
./install.sh
```

## Troubleshooting

- **Slow first response**: First call loads the 7B model into memory; subsequent turns stay fast thanks to `MAC_AGENT_KEEP_ALIVE=15m`, lean tool routing, streaming chat, and the zero-LLM fast-path.
- **macOS Automation / Accessibility / Screen Recording permission errors**: Run `python3 verify_apple.py` to self-check all native integrations read-only and print exact System Settings guidance in English, Chinese, or Japanese (`--lang en|zh|ja`).
- **Network searches fail behind a firewall**: Ensure your local proxy is running before launching `agent`, or set `export MAC_AGENT_PROXY=http://127.0.0.1:<port>`.
- **First native PDF/OCR call takes a few seconds**: The tiny Swift helpers (`WebKit`/`PDFKit` and `Vision`) compile once and cache into `~/.local-file-agent/bin/`, after which OCR and PDF conversions run in sub-second to a few seconds.

## License

MIT — see [LICENSE](LICENSE).
