# Project Guidelines

## Documentation Style (README, Release Notes, Docs)

- **Restrained tone, no marketing hype**: Avoid buzzwords (`surgical`, `seamlessly`, `blazing`, `deep`, `genuinely usable`, etc.) and never claim unbenchmarked latency numbers.
- **Macro highlights only**: Keep highlights to 3–4 high-level bullets; do not dump implementation details or try to mention every feature.
- **Concise install & usage**: State prerequisites and install steps plainly without hand-holding. Limit CLI examples to 5–6 representative commands, while keeping essential interactive syntax (such as REPL slash commands) clear enough for first-time users.
- **High-level capability table**: Group capabilities into a compact table by broad area rather than listing every internal tool name or file format pair.
- **Core security & honest trade-offs**: Summarize core safety boundaries in a few lines and note real limitations plainly (macOS-only, TCC permissions, cloud profile data destination, HTML scraper fragility).

## Engineering Red Lines

- **Zero pip dependencies**: Use Python 3.9+ stdlib, vendored `vendor/`, and native macOS tools only.
- **Security & `/undo`**: Confine writes to `--root` and `~/`, move deletions to `~/.Trash`, keep `shell=False` with no arbitrary shell tool, and gate mutations/sensitive reads/post-read external URLs with confirmation and audit logging.
- **English core, trilingual UX**: Keep internal system prompts, tool schemas, tool errors, and code comments in English; keep user-facing UI prompts, fast-path replies, TCC hints, and live instant data adapting to EN / ZH / JA.
- **Verify every change**: Run `python3 -m unittest discover -s tests -v` (and `/usr/bin/python3` when touching compatibility code) before finishing.
