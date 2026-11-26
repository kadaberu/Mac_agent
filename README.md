# Mac Agent

[English](README.md) | [简体中文](README_zh.md)

A privacy-first, modular local AI assistant for macOS, controlled from the terminal in natural language.

Mac Agent connects to a local Qwen model through [Ollama](https://ollama.com) using zero external pip dependencies (Python 3 standard library + vendored `pypdf`). It can organize files, read PDF/Word/RTF documents, convert formats, search local scripts with automatic web fallback, fuzzy-resolve and open any website, control macOS apps, fetch clean web content, and look up YouTube/Bilibili creators — **all with local model inference so your private files never leave your machine.**

## Highlights

- **Local-first & zero pip dependencies** — runs entirely on Python stdlib + bundled `vendor/pypdf`; local file contents go only to your on-device Ollama instance.
- **Modular architecture** — cleanly split into `qwen_agent/` (`config`, `schemas`, `ollama_client`, `paths`, `guards`, `core`, and `tools/{files,documents,system,web}`) with a thin CLI entrypoint (`agent.py`) and an offline `unittest` suite (`tests/`).
- **Fuzzy official-site resolution** — open or fetch *any* website by name even if it is not hardcoded (e.g., `open Douban`, `open Luogu`, `open HuggingFace`, `open arXiv`). Uses relevance-checked web lookup + anti-clone/anti-encyclopedia scoring to find the real official homepage (~250 ms) and caches hits for 10 minutes.
- **Real web search & local-to-web fallback** — `search_web` returns structured `{title, url, snippet}` results with unwrapped destination URLs (Bing + DuckDuckGo fallback), and `search_text` / `read_file` automatically fall back to web search (and optionally open the top result) when a requested script/file is not found locally.
- **Low-latency optimizations** — zero-LLM fast-path (~20 ms for simple `open`/`close`/bookmarks/clipboard), 13 surgical intent-based tool groups (~60–70% fewer prompt tokens), streaming chat output, `keep_alive` model residency, parallel `os.scandir` + `rg`, parallel proxy probing, and a 120 s TTL cache.
- **Anti-hallucination guardrails** — detects and corrects fabricated JSON, fake image links, unverified completion claims, system-directory read refusals, and half-finished multi-step plans.
- **Safe by default** — every write/modify action shows a plan and waits for `y`, deletions move to Trash (`~/.Trash`), every mutation is recorded in `~/.local-file-agent/audit.log`, and arbitrary shell execution is never exposed.

## Project Structure

```text
Mac_agent/
├── agent.py                 # Lightweight CLI entry point & backward-compatible exports
├── qwen_agent/              # Core modular package
│   ├── __init__.py          # Public exports (Agent, main, constants)
│   ├── config.py            # Environment variables, limits, aliases, surgical intent regexes
│   ├── schemas.py           # 30 function-calling tool schemas
│   ├── ollama_client.py     # Streaming Ollama HTTP client, keep_alive, auto-launcher
│   ├── paths.py             # Path sandbox resolver, loose filename matching, confirmation, audit log
│   ├── guards.py            # Chat/tool routing, anti-hallucination guards, pair-safe trimming
│   ├── core.py              # Agent state machine, fast-path dispatch, run_turn loop, REPL
│   └── tools/
│       ├── __init__.py      # Tool handler registry & concurrent executor (PARALLEL_TOOLS)
│       ├── files.py         # os.scandir scan, filename+content search w/ web fallback, zip, backup
│       ├── documents.py     # PDF (pypdf), Word (native .docx + LibreOffice .doc), RTF, sips images
│       ├── system.py        # Clipboard, persistent memory, macOS apps (with aliases), bookmarks
│       └── web.py           # Fuzzy official-site resolver, real search_web, fetch_web, video/creator lookup
├── tests/
│   └── test_agent.py        # 19 stdlib unittest regression tests
├── verify_network.py        # End-to-end live network verification script
├── install.sh               # Installs package to ~/.local/share/qwen-agent & links ~/.local/bin/*
├── run-agent                # `run` command wrapper
├── vendor/                  # Vendored pypdf + typing_extensions
├── README.md                # English documentation
├── README_zh.md             # Chinese documentation
└── LICENSE                  # MIT License
```

## Requirements

- macOS (tested on Apple Silicon) with Python 3.9+
- [Ollama](https://ollama.com) with a local Qwen model:

  ```zsh
  ollama pull qwen2.5:7b-instruct-q4_K_M
  ```

- Optional (for extra capabilities):
  - `yt-dlp` for YouTube/Bilibili video search & channel inspection (`brew install yt-dlp` or `pip3 install --user yt-dlp`)
  - [LibreOffice](https://www.libreoffice.org) for `.doc` reading and PDF/Word/RTF/TXT conversion
  - `ripgrep` (`rg`) for faster local full-text search (falls back to `grep` automatically)

## Installation

```zsh
git clone https://github.com/kadaberu/Mac_agent.git
cd Mac_agent
./install.sh
```

`install.sh` installs the package cleanly into `~/.local/share/qwen-agent` and symlinks three commands into `~/.local/bin` (or `~/bin`): `agent`, `qwen-agent`, and `run`. If Ollama is not running when you start `agent`, it is launched automatically.

## Quick Start

Start an interactive REPL session:

```zsh
agent
```

Run a one-shot command:

```zsh
agent --root ~/Projects "move all .md files in docs to archive/"
```

The CLI prompts are in English; replies automatically match the language of your input (Chinese in → Chinese out, English in → English out).

### Common Examples

```zsh
# Instant fast-path (no LLM wait, ~20 ms for known sites/apps; ~250 ms for fuzzy unlisted sites)
agent "open YouTube"
agent "open Safari"
agent "close WeChat"
agent "打开 洛谷"
agent "打开 豆瓣"
agent "打开 HuggingFace"

# Local script/file search with automatic web fallback
agent "find local clean_cache.py script; if not found, search online and open it"

# Live web search & clean page summarization
agent "search Python official docs and summarize the main sections"
agent "fetch python.org and summarize"

# Documents, files, archives, images, and memory
agent "read report.pdf and summarize key points"
agent "convert contract.docx to PDF and save to Desktop/contract.pdf"
agent "zip Desktop/Photos into Downloads/photos.zip"
agent "resize image.png to 50% and convert to jpg"
agent "remember: I prefer concise bullet summaries"

# Video & creator lookup
agent "play the most-viewed piano videos on Bilibili"
agent "go to MrBeast's homepage and show his recent videos"
```

Common macOS folder names (`Desktop` / `桌面`, `Downloads` / `下载`, `Documents` / `文档`, `Pictures` / `图片`, `Movies` / `影片`) are mapped automatically to your home directory, and filenames without extensions are loosely matched against files in the target folder.

## Configuration

Configure via environment variables:

| Variable | Default | Description |
| --- | --- | --- |
| `QWEN_AGENT_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Ollama model name (e.g., `qwen2.5:14b-instruct-q4_K_M`) |
| `QWEN_AGENT_OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama server address |
| `QWEN_AGENT_KEEP_ALIVE` | `15m` | How long Ollama keeps the model warm in memory |
| `QWEN_AGENT_PROXY` | auto-detected | Optional HTTP proxy (auto-probes local ports `7890/7897/7891/1080/8888/10809` in parallel) |
| `QWEN_AGENT_AUDIT` | `~/.local-file-agent/audit.log` | JSONL audit log path |
| `QWEN_AGENT_MEMORY` | `~/.local-file-agent/memory.md` | Persistent long-term memory file |
| `QWEN_AGENT_BOOKMARKS` | `~/.local-file-agent/bookmarks.json` | Local bookmark store |

Domestic Chinese sites (such as `bilibili.com` and `cn.bing.com`) automatically prefer direct connections to avoid proxy IP blocks, falling back to your proxy only if direct access fails.

## Tools (30 Built-in)

| Category | Tools | Capabilities |
| --- | --- | --- |
| **Files & Backup** | `scan_folder`, `read_file`, `write_file`, `move_file`, `copy_file`, `delete_file`, `backup_folder` | Fast `os.scandir` listing, text read/write, safe move/copy (blocks self-nesting), Trash-only delete, timestamped backup |
| **Search & Archive** | `search_text`, `create_archive`, `extract_archive` | Parallel filename + `rg`/`grep` full-text search with automatic web fallback (`fallback_web`, `open_first`); safe zip/unzip (blocks path traversal & self-archiving) |
| **Documents & Images** | `read_pdf`, `read_word`, `read_rtf`, `convert_file`, `process_image` | Bundled `pypdf` extraction, native `.docx` XML parsing, `textutil` RTF, LibreOffice format conversion, macOS `sips` resize/convert |
| **System & Memory** | `read_clipboard`, `write_clipboard`, `remember`, `open_app`, `close_app` | macOS clipboard, persistent memory, app launch & graceful AppleScript quit with alias support (blocks critical OS apps) |
| **Bookmarks & Browser** | `open_url`, `open_tab`, `add_bookmark`, `list_bookmarks`, `open_bookmark` | Direct + fuzzy official-site resolution for any website name, local bookmark storage |
| **Web & Video** | `search_web`, `fetch_web`, `search_video`, `search_creator`, `lookup_creator` | Real structured web search (`title`, `url`, `snippet`) with Bing/DDG URL unwrapping & `open_first`; charset-aware clean HTML extraction; Bilibili real BV/title resolution; YouTube/Bilibili creator lookup |

## Security Model

- **Reads**: Allowed anywhere on disk (including `/etc` or system paths); file contents are only sent to your local Ollama model.
- **Writes** (`write_file`, `move_file`, `copy_file` destination, `delete_file`, `convert_file`, `process_image`, archive/backup outputs): Strictly confined to `--root` and your home directory (`~/`).
- **Interactive Confirmation**: Every file/directory mutation prints a plan and requires explicit `y` confirmation.
- **Trash-only Deletion**: `delete_file` moves targets into `~/.Trash` (with timestamp disambiguation on collision) and never permanently removes files.
- **Full Audit Trail**: All mutations and browser/app actions are appended to `~/.local-file-agent/audit.log`.
- **No Arbitrary Shell**: The model cannot run arbitrary bash/zsh commands.

## Development & Testing

Run the offline unit test suite (zero external dependencies):

```zsh
python3 -m unittest discover -s tests -v
```

Run live network checks (proxy detection, `search_web`, `fetch_web`, Bilibili BV & UP space titles, YouTube creator lookup):

```zsh
python3 verify_network.py
```

After making changes locally, redeploy to `~/.local/bin`:

```zsh
./install.sh
```

## Troubleshooting

- **Slow first response**: First call loads the 7B model into memory; subsequent turns stay fast thanks to `QWEN_AGENT_KEEP_ALIVE=15m`, surgical tool routing, streaming chat, and the zero-LLM fast-path.
- **YouTube or international searches fail**: Ensure your local proxy is running before launching `agent`, or set `export QWEN_AGENT_PROXY=http://127.0.0.1:<port>`.
- **Scanned PDFs return empty text**: Image-only PDFs have no text layer; OCR is not yet bundled.

## License

MIT — see [LICENSE](LICENSE).
