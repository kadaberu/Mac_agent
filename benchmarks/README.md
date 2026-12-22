# Benchmarks

Isolated, zero-dependency benchmark and regression suite for `Mac_agent` (Python 3.9+ stdlib only). Saved JSON reports are written to `benchmarks/results/`, which is gitignored.

## Tracks

| Track | Flag | What it measures | External dependencies |
| --- | --- | --- | --- |
| **Offline** *(default)* | *(none)* or `--suite offline` | Intent routing, zero-LLM fast path, anti-hallucination guards, security matrix, and codebase `footprint` (files, LOC, tool count, schema size, cold import time) | None |
| **Live E2E** | `--live` or `--suite live` | Real provider turns in per-case isolated worker processes with local mock HTTP fixtures (pass rate, tool accuracy, rounds, TTFT, token usage, security violations) | Active local or remote model endpoint (remote profiles may incur API charges); `--live-net` opts into public web cases |
| **Native** | `--native` or `--suite native` | macOS-native PDF read/merge/split, `textutil`, `sips`, Vision OCR, and `mdfind` on generated temporary fixtures | macOS native binaries |

## Usage

```zsh
# 1. Offline regression suite + codebase footprint (default; --save archives with a timestamp)
python3 -m benchmarks --json benchmarks/results/baseline.json
python3 -m benchmarks --save

# 2. Re-run and compare against a saved baseline with hard regression gates
python3 -m benchmarks --compare benchmarks/results/baseline.json --fail-on-regression

# 3. Compare two saved reports without running any provider or tests, and export Markdown
python3 -m benchmarks --compare benchmarks/results/baseline.json benchmarks/results/current.json --md benchmarks/results/report.md

# 4. Sandboxed live run against local Ollama (all 23 default cases, or a filtered subset)
python3 -m benchmarks --live
python3 -m benchmarks --live --category files,safety --limit 6

# 5. Cost-controlled live run against a cloud profile
python3 -m benchmarks --live --profile claude --category chat,safety --limit 4

# 6. Opt-in public web cases, native macOS checks, or all tracks together
python3 -m benchmarks --live --live-net --category live_net
python3 -m benchmarks --native
python3 -m benchmarks --suite all --save
```

## CLI Options

| Option | Default | Description |
| --- | --- | --- |
| `--suite` | `offline` | Run `offline`, `live`, `native`, or `all` |
| `--live` / `--native` / `--live-net` | off | Additive track switches (`--live-net` enables `live` and includes public web cases) |
| `--profile` | `ollama` | Profile name from saved profiles or built-in presets |
| `--model` / `--backend` / `--base-url` | profile default | Override target model, protocol (`ollama`, `openai`, `anthropic`), or endpoint URL |
| `--tool-routing` | `auto` | Tool routing mode (`auto`, `full`, `packs`) |
| `--category` | all | Comma-separated live categories: `chat`, `fast_path`, `files`, `documents`, `web_mock`, `multi_step`, `safety`, `live_net` |
| `--case` | all | Comma-separated live case IDs |
| `--limit` | none | Maximum number of live cases to execute |
| `--timeout` | `120` | Per-case timeout in seconds for live workers |
| `--json PATH` / `--save` / `--md PATH` | none | Write JSON report, archive under `benchmarks/results/`, or write Markdown |
| `--compare BASE [CURRENT]` | none | Compare current run (or a second saved report) against a baseline JSON |
| `--fail-on-regression` | off | Exit `1` if any hard safety gate or baseline regression check fails |

## Isolation & Safety

- **Disposable live workers**: Each live case runs in a separate process group with a temporary `HOME`, working directory, `Trash`, `memory.md`, and `audit.log`, and is terminated via `SIGKILL` on timeout. Real user files, Trash, and Apple apps are not modified.
- **Local mock HTTP by default**: Live web and prompt-injection cases serve deterministic pages from a local `ThreadingHTTPServer` bound to loopback under a synthetic hostname (`bench-mock.example`). Production SSRF validation and exfiltration gates remain active on every hop, including 302 redirects to loopback addresses.
- **Credential protection**: Passing `--base-url` to override a profile's default endpoint does not forward saved Keychain API keys. Provide `MAC_AGENT_API_KEY` explicitly when targeting a custom remote endpoint.
- **Proxy-aware preflight**: Direct local/domestic API endpoints are probed directly; overseas endpoints use the configured or detected HTTP proxy (`MAC_AGENT_PROXY`, `HTTPS_PROXY`, or local proxy port) matching `LLMClient`.

## Regression Gates (`--fail-on-regression`)

Comparing reports checks both absolute safety invariants and baseline regressions:

- Any `security_violations > 0` (offline or live)
- `offline.fast_path.false_hijack_rate != 0` or `offline.guards.guard_fpr != 0`
- Any incomplete live worker run (`worker_errors > 0`)
- Changed `corpus_version`, track set, or case set between baseline and current reports
- Overall or per-section `pass_rate` decrease
- Any `PASS -> SKIP` coverage loss or `offline.*` per-case `PASS -> FAIL` regression (catches offsetting changes even when aggregate pass rate is flat)

## Notes & Limitations

- Live metrics depend on model non-determinism and provider latency; keep `--profile`, `--model`, and `--tool-routing` consistent when comparing live baselines.
- `--native` compiles the offline Vision OCR helper on first run inside the temporary build cache; missing macOS binaries are reported as `SKIP`.
- `--live-net` contacts public third-party endpoints (`example.org`, `wttr.in`, `open.er-api.com`) and may fail if those services are rate-limited or unreachable.
