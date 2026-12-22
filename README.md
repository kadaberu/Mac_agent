# Mac Agent

[![Latest Release](https://img.shields.io/github/v/release/kadaberu/Mac_agent?sort=semver)](https://github.com/kadaberu/Mac_agent/releases/latest)
[![Platform](https://img.shields.io/badge/platform-macOS-black?logo=apple)](https://github.com/kadaberu/Mac_agent)

A zero-dependency macOS terminal AI agent built on Python 3.9+ stdlib and native macOS frameworks. Runs on local [Ollama](https://ollama.com) by default, with multi-provider API switching.

- **Zero pip dependencies** — Python stdlib, vendored `pypdf`, and native macOS tools.
- **Local & cloud models** — Local Ollama out of the box; switch to Claude, DeepSeek, OpenAI, or any compatible API.
- **macOS-native** — Files, documents, offline OCR, Spotlight, Safari, Apple apps, and window/system control.
- **Safe by default** — Scoped writes, confirmation prompts, Trash-only deletion, `/undo`, and no arbitrary shell.

## Install

Requires macOS, Python 3.9+, and [Ollama](https://ollama.com) (`ollama pull qwen2.5:7b-instruct-q4_K_M`).

```zsh
git clone https://github.com/kadaberu/Mac_agent.git
cd Mac_agent
./install.sh
```

Installs `agent` and `run` into `~/.local/bin` (or `~/bin`).

## Usage

Start the interactive REPL (type `exit` or press `Ctrl-D` to quit):

```zsh
agent
```

REPL slash commands:

```text
/profile                   # list saved profiles and presets
/profile add deepseek      # add a provider (saves API key to macOS Keychain)
/use claude                # switch active profile (/use ollama to switch back)
/model [name]              # view or switch model
/root <dir>                # change working directory
/lang [auto|en|zh|ja]      # set interface & reply language
/undo                      # undo the last file change
/memory                    # show saved long-term memory
/clear                     # clear conversation context
/help                      # list all commands
```

One-shot mode:

```zsh
agent "find PDFs modified in the last 7 days using Spotlight"
agent "convert Desktop/slides.ppt to Desktop/slides.pdf"
agent "OCR Desktop/screenshot.png and summarize it"
agent "what is on my calendar today and tomorrow?"
agent "tile Safari to the left half and Terminal to the right half"
agent --profile claude "summarize README.md"
```

Pipe text into a one-shot request. Add `--quiet` for clean stdout or `--json` for one JSON response.

```zsh
pbpaste | agent "summarize this text" --quiet
git diff | agent --json "review this diff"
```

Non-interactive input never answers confirmation prompts. Actions that require confirmation, including sensitive reads, writes, and gated external access, are cancelled so a pipeline cannot approve them implicitly.

User prompts and replies automatically adapt to **English, Chinese, and Japanese** (`--lang` / `/lang`).

## Capabilities

| Area | What it does |
| --- | --- |
| **Files & Search** | Folder scanning, text reading/writing, safe move/copy/delete, regex search & replace, batch rename, Spotlight, archive & backup |
| **Documents & Media** | Document reading, format conversion, PDF operations, image processing, offline OCR |
| **Apple Apps** | Finder selection & reveal, Notes, Reminders, Calendar, Shortcuts |
| **System & Windows** | App control, window tiling, volume, dark mode, notifications, sleep/caffeinate, system status, screenshots |
| **Browser & Web** | Safari tabs & history, bookmarks, web search, page fetching, live data, file downloads |
| **Models & Workflow** | Ollama / OpenAI / Anthropic backends, Keychain API keys, persistent memory, `/undo` |

## Security

- **Scoped writes**: All modifications are confined to `--root` and `~/`, require confirmation, and support `/undo`.
- **No permanent delete or shell**: Deletions go to `~/.Trash`; no arbitrary bash/zsh execution is exposed.
- **Network & sensitive reads**: Web tools enforce `http(s)` and block local/private IPs; sensitive credential files and post-read external URLs require explicit confirmation.
- **Credentials & privacy**: API keys are stored in macOS Keychain. Data stays on-device only when using a local backend; cloud profiles send prompts and read content to that provider.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `MAC_AGENT_PROFILE` | `ollama` | Active backend profile (`ollama`, `claude`, `deepseek`, `openai`, ...) |
| `MAC_AGENT_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Model override |
| `MAC_AGENT_TOOL_ROUTING` | `auto` | Use all tools on remote endpoints and on-demand packs on loopback. Set `full` or `packs` to override. |
| `MAC_AGENT_LANG` | `auto` | Interface & reply language (`auto`, `en`, `zh`, `ja`) |
| `MAC_AGENT_OLLAMA_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint |
| `MAC_AGENT_PROXY` | auto | HTTP proxy override |
| `MAC_AGENT_API_KEY` | Keychain | Optional API key override |

## Development & Notes

```zsh
python3 -m unittest discover -s tests -v                                              # offline tests & AST lint (CI: Python 3.9 & 3.12)
python3 -m benchmarks --json benchmarks/results/baseline.json                         # save offline regression & footprint baseline
python3 -m benchmarks --compare benchmarks/results/baseline.json --fail-on-regression # check against saved baseline
python3 -m benchmarks --live --limit 4                                                # sandboxed live model check
python3 verify_network.py                                                             # live read-only network check
python3 verify_apple.py --lang en                                                     # live read-only macOS & TCC permission check
```

See [benchmarks/README.md](benchmarks/README.md) for all benchmark tracks, provider flags, and report comparison options.

Notes: macOS only; Apple app, Safari history, window, and screen features require standard macOS TCC permissions (`verify_apple.py` diagnoses missing grants); web search relies on HTML scraping and may degrade if upstream page markup changes.

## License

MIT — see [LICENSE](LICENSE).
