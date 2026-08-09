# Mac Agent

A privacy-first, local AI assistant for your Mac, controlled from the terminal in plain language.

Mac Agent is a single-file Python program that talks to a local Qwen model through [Ollama](https://ollama.com). It can scan and organize files, read PDF/Word/RTF documents, convert formats, search your disk, work with the clipboard, control apps, open web pages, and resolve video creators/channels — all with natural-language commands. **Everything runs locally; your content is never uploaded to the cloud.**

## Highlights

- **100% local** — model inference, file contents, and search queries stay on your machine.
- **30+ tools** — files, documents, images, clipboard, bookmarks, apps, browser, web search, video/creator lookup.
- **Anti-hallucination guardrails** — the model is watched and corrected when it claims to have done something it hasn't; critical actions (opening pages, playing videos, resolving channels) are backed by real tool executions.
- **Fast chat** — pure chat runs in a lightweight mode without tool definitions, close to raw Ollama speed; tool schemas are loaded by intent, and read-only tools run in parallel.
- **English interface, language-following replies** — the UI is English; answers follow your language (Chinese in → Chinese out, English in → English out).
- **Safe by default** — modifications require confirmation, deletions go to Trash, every change is audited.
- **Proxy support** — optional HTTP proxy for networks that restrict access (e.g., YouTube), with automatic detection of common local proxy ports.

## Requirements

- macOS (tested on Apple Silicon) with Python 3.9+
- [Ollama](https://ollama.com) with a Qwen model:

  ```zsh
  ollama pull qwen2.5:7b-instruct-q4_K_M
  ```

- Optional but recommended:
  - `yt-dlp` for YouTube/Bilibili video search (`pip3 install --user yt-dlp` or `brew install yt-dlp`)
  - [LibreOffice](https://www.libreoffice.org) for document conversion (`.doc`, PDF↔Word, etc.)
  - An HTTP proxy if you need YouTube access from a restricted network

## Installation

```zsh
cd Mac_agent
./install.sh
```

The script installs the command to `~/.local/bin` and provides three entry points: `agent`, `qwen-agent`, and `run`. Ollama is started automatically if it is not running.

## Quick Start

Start an interactive session:

```zsh
agent
```

Run a single instruction without entering a session:

```zsh
agent --root ~/Projects "move all .md files in docs to archive/"
```

The interface is English. Replies follow your language — for example, Chinese instructions get Chinese replies.

Common folder names are recognized directly: `Desktop`, `Downloads`, `Documents`, `Pictures`, `Movies` (mapped to your real home-directory folders). File names may be given without extensions; the agent matches the actual file automatically (when multiple candidates exist, it picks the one matching the reader — text files for `read_file`, PDFs for `read_pdf` — or lists candidates for confirmation).

Multi-step tasks print progress (`[Round]`, `[tool]`) so you always know the agent is working, not stuck. Chat-only turns stay fast by trimming history aggressively.

Examples:

```zsh
agent "read report.pdf and summarize it"
agent "convert contract.docx to PDF and save to Desktop"
agent "search ~/Projects for files containing 'invoice'"
agent "zip the Photos folder on Desktop into Downloads"
agent "resize image.png to 50% and convert to jpg"
agent "remember: I prefer dark mode"
agent "open YouTube"
agent "open Safari"
agent "play the most-viewed piano videos on Bilibili"
agent "go to MrBeast's homepage and show what he posted recently"
```

Opening, bookmarking, and closing are immediate actions (no confirmation). `close_app` never touches system-critical apps such as Finder or Dock. App nicknames are recognized automatically (Outlook, Word, PS, VSCode, WeChat, NetEase Music, ...).

## Configuration

All settings are environment variables:

| Variable | Default | Description |
| --- | --- | --- |
| `QWEN_AGENT_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Ollama model name |
| `QWEN_AGENT_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server address |
| `QWEN_AGENT_AUDIT` | `~/.local-file-agent/audit.log` | Audit log path |
| `QWEN_AGENT_PROXY` | auto-detected | HTTP proxy, e.g. `http://127.0.0.1:7897` |

`QWEN_AGENT_PROXY` is used by curl and yt-dlp for network tools (YouTube lookups, video search, web fetching). When unset, the agent probes common local proxy ports (7897, 7890, 7891, 1080, ...) automatically and also honors `HTTPS_PROXY` / `ALL_PROXY`. Start your proxy before launching the agent, since detection is cached for the session.

## Tools

| Tool | Description |
| --- | --- |
| `scan_folder` | List files and subdirectories with sizes and readability |
| `read_file` | Read text files (≤ 512 KB, first 30,000 chars) |
| `read_pdf` | Extract PDF text (bundled pypdf, no extra install) |
| `read_word` | Read Word documents (`.docx` / `.doc`) |
| `read_rtf` | Read RTF as plain text (macOS `textutil`) |
| `convert_file` | Convert between PDF / Word / RTF / TXT (LibreOffice) |
| `search_text` | Full-text search, Chinese-aware, skips heavy directories |
| `create_archive` / `extract_archive` | Zip/unzip with path-traversal protection |
| `read_clipboard` / `write_clipboard` | Clipboard read/write |
| `process_image` | Resize / convert images (macOS `sips`) |
| `backup_folder` | Timestamped folder backup |
| `remember` | Persistent long-term memory (`~/.local-file-agent/memory.md`) |
| `open_url` / `open_tab` | Open URLs or new tabs in the default browser |
| `open_app` / `close_app` | Open / gracefully quit applications |
| `add_bookmark` / `list_bookmarks` / `open_bookmark` | Local bookmark management |
| `search_web` | Open search-engine result pages (Google/Bing/Baidu/Bilibili/YouTube) |
| `search_video` | Search YouTube/Bilibili and open the chosen video (sort by views/newest) |
| `search_creator` | Open a creator/channel search page |
| `lookup_creator` | Fuzzy name → real channel handle/UID (e.g., 野兽先生 → `@MrBeast`) |
| `fetch_web` | Fetch a page and extract readable text (YouTube/Bilibili via yt-dlp) |
| `write_file` / `move_file` / `copy_file` / `delete_file` | File operations (deletions go to Trash) |

## Security Model

- **Reads**: anywhere on disk (including system directories) — but contents go only to your local model.
- **Writes** (create/move/copy/delete/convert): restricted to `--root` and your home directory; everything else is rejected.
- **Confirmations**: every modification shows a plan and waits for your `y` before executing.
- **Deletions**: only move to Trash, never permanent.
- **Audit**: every mutation is appended to `~/.local-file-agent/audit.log`.
- **No shell execution**: the agent performs file operations directly; it never runs arbitrary shell commands.

## How It Works

- **Tool dispatch**: `main()` → `Agent` class → `run_turn()` loop; 30 tools are dispatched through a handler table.
- **Path safety**: a resolver acts like an MMU — reads are open, writes are confined to allowed roots.
- **Guardrails**: the model is monitored for fabricated tool results, unverified completion claims, refusals to read, and half-finished tasks. When a claimed action was never executed (opening a page, playing a video, opening a channel), the agent re-executes it deterministically.
- **Speed**: intent-based tool subsets, parallel read-only tools, adaptive context trimming, and a tool-free chat mode keep latency low.

## Troubleshooting

**YouTube lookups fail or resolve to the wrong channel**

YouTube is unreachable from some networks. Make sure your proxy is running before launching the agent, or set it explicitly:

```zsh
export QWEN_AGENT_PROXY=http://127.0.0.1:7897
agent
```

With a working proxy, `lookup_creator` parses YouTube's own search results and returns the real channel handle — it never relies on the model's memory for channel URLs.

**The agent seems slow**

Multi-step file tasks pay the cost of processing tool definitions on each round (a property of the 7B model, not a bug). Pure chat is lightweight and fast. Progress lines (`[Round]`, `[tool]`) show what is happening; a `thinking...` line means the model is generating, not hung.

## Limitations

- The 7B model occasionally misunderstands complex multi-step instructions; the agent self-corrects when tools return errors.
- Single-file reads are capped at 512 KB / 30,000 chars; per-round context is trimmed adaptively.
- Scanned/image-only PDFs have no text layer and cannot be extracted (OCR is not yet supported).
- PDF→Word conversion preserves text and paragraphs, but complex layouts (tables, image positions) may not be perfect.

## License

MIT — see [LICENSE](LICENSE).
