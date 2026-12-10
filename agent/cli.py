"""Interactive REPL, slash commands (/use, /profile, /model, /root, /lang, /undo), readline history, and CLI."""

import argparse
import contextlib
import getpass
import json
import os
import sys
from typing import Any, Callable, Dict, Optional

try:
    import readline  # Enable arrow-key navigation, line editing, and persistent history in input()
except ImportError:
    readline = None

from .config import DEFAULT_API_KEY, DEFAULT_LANG, DEFAULT_MODEL, HISTORY_FILE
from .i18n import normalize_lang, t
from .profiles import (
    PROVIDER_PRESETS,
    SUPPORTED_BACKENDS,
    load_profiles,
    remove_profile,
    resolve_api_key,
    sanitize_profile_name,
    set_active_profile,
    upsert_profile,
)


class CLIMixin:
    def _ui_lang(self):
        return self.lang_pref if self.lang_pref != "auto" else self.active_lang

    def _handle_slash_command(self, text):
        """Handle built-in REPL slash commands; return a reply string, or None if not a slash command."""
        if not text.startswith("/"):
            return None
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        lang = self._ui_lang()

        if cmd in ("/help", "/?"):
            return t("help", lang)

        if cmd == "/clear":
            self.memory = self._load_memory()
            self._clear_context()
            return t("context_cleared", lang)

        if cmd == "/use":
            if not arg:
                return f"Usage: /use <profile> (presets: {', '.join(PROVIDER_PRESETS)})"
            ok, entry = set_active_profile(arg, path=self.profiles_file)
            if not ok:
                return f"Profile not found: {arg}. Run /profile to view saved profiles or presets."
            pname = sanitize_profile_name(arg)
            self._apply_profile_entry(pname, entry)
            key_info = f", key: {self.api_key_source}" if self.backend != "ollama" else ""
            return f"Switched profile to `{self.profile_name}` ({self.backend} / {self.model}{key_info})"

        if cmd in ("/profile", "/provider", "/profiles"):
            return self._handle_profile_command(arg)

        if cmd == "/model":
            models = self._list_models()
            if not arg:
                lines = [t("model_current", lang, model=self.model)]
                if models:
                    lines.append(t("model_avail", lang, models=", ".join(models[:20])))
                return "\n".join(lines)
            if self.backend == "ollama" and models is not None and arg not in models and not any(m.startswith(arg + ":") for m in models):
                avail = ", ".join(models) if models else "(none)"
                return t("model_not_found", lang, arg=arg, avail=avail)
            self.model = arg
            store = load_profiles(self.profiles_file)
            if self.profile_name in store["profiles"]:
                entry = store["profiles"][self.profile_name]
                upsert_profile(
                    self.profile_name,
                    entry["backend"],
                    entry["base_url"],
                    self.model,
                    env_key=entry.get("env_key", ""),
                    path=self.profiles_file,
                )
            return t("model_switched", lang, model=self.model)

        if cmd == "/root":
            if not arg:
                return t("root_current", lang, root=self.root)
            new_root = os.path.realpath(os.path.expanduser(arg))
            if not os.path.isdir(new_root):
                return t("root_not_found", lang, arg=arg)
            self.root = new_root
            self.allowed_roots = [self.root, os.path.realpath(os.path.expanduser("~"))]
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0]["content"] = self._system_prompt()
            return t("root_changed", lang, root=self.root)

        if cmd == "/lang":
            if not arg:
                return t("lang_status", lang, pref=self.lang_pref, active=self.active_lang)
            new_lang = normalize_lang(arg, default=None)
            if not new_lang:
                return t("lang_invalid", lang, arg=arg)
            self.lang_pref = new_lang
            if new_lang != "auto":
                self.active_lang = new_lang
            return t("lang_switched", self._ui_lang(), pref=self.lang_pref)

        if cmd == "/memory":
            self.memory = self._load_memory()
            return self.memory if self.memory else t("memory_empty", lang)

        if cmd == "/undo":
            res = self._undo_last(confirm=True)
            return res.get("action") or res.get("error") or t("nothing_to_undo", lang)

        return t("unknown_cmd", lang, cmd=cmd)

    def _handle_profile_command(self, arg):
        """Manage model profiles (/profile list|add|use|remove); API keys are stored encrypted in macOS Keychain."""
        tokens = arg.split() if arg else []
        sub = tokens[0].lower() if tokens else "list"

        if sub in ("list", "ls"):
            store = load_profiles(self.profiles_file)
            lines = ["Saved profiles (* active):"]
            for name, entry in store["profiles"].items():
                mark = "*" if name == self.profile_name else " "
                _, src = resolve_api_key(name, entry=entry, env_override=DEFAULT_API_KEY)
                key_label = "local" if entry["backend"] == "ollama" or "127.0.0.1" in entry["base_url"] or "localhost" in entry["base_url"] else src
                lines.append(f"  {mark} {name:12s} [{entry['backend']:9s}] {entry['model']} ({entry['base_url']}, key: {key_label})")
            lines.append("Presets: " + ", ".join(PROVIDER_PRESETS))
            lines.append("Usage: /profile add <name> | /use <name> | /profile rm <name>")
            return "\n".join(lines)

        if sub == "use":
            if len(tokens) < 2:
                return "Usage: /use <name>"
            return self._handle_slash_command(f"/use {tokens[1]}")

        if sub in ("remove", "rm", "delete", "del"):
            if len(tokens) < 2:
                return "Usage: /profile rm <name>"
            target = sanitize_profile_name(tokens[1])
            ok, err = remove_profile(target, path=self.profiles_file)
            if not ok:
                return err
            if self.profile_name == target:
                store = load_profiles(self.profiles_file)
                self._apply_profile_entry("ollama", store["profiles"]["ollama"])
            return f"Removed profile `{target}` (and cleared its Keychain entry)."

        if sub == "add":
            if len(tokens) < 2:
                return f"Usage: /profile add <name> (presets: {', '.join(PROVIDER_PRESETS)})"
            raw_name = tokens[1]
            pname = sanitize_profile_name(raw_name)
            preset = PROVIDER_PRESETS.get(pname) or {}
            store = load_profiles(self.profiles_file)
            existing = store["profiles"].get(pname) or {}

            if len(tokens) >= 5 and tokens[2].lower() in SUPPORTED_BACKENDS:
                backend = tokens[2].lower()
                base_url = tokens[3]
                model = tokens[4]
                api_key = tokens[5] if len(tokens) >= 6 else ""
            else:
                def_backend = existing.get("backend") or preset.get("backend") or "openai"
                def_url = existing.get("base_url") or preset.get("base_url") or "https://api.openai.com/v1"
                def_model = existing.get("model") or preset.get("model") or ""
                try:
                    backend = (input(f"Backend ({'/'.join(SUPPORTED_BACKENDS)}) [{def_backend}]: ").strip().lower() or def_backend)
                    base_url = (input(f"Base URL [{def_url}]: ").strip() or def_url)
                    model_prompt = f"Model [{def_model}]: " if def_model else "Model: "
                    model = (input(model_prompt).strip() or def_model)
                    needs_key = backend != "ollama" and "127.0.0.1" not in base_url and "localhost" not in base_url
                    api_key = ""
                    if needs_key:
                        api_key = getpass.getpass("API Key (saved to macOS Keychain, leave blank to keep existing/env): ").strip()
                except (EOFError, KeyboardInterrupt):
                    return "Cancelled."

            ok, info = upsert_profile(
                pname,
                backend,
                base_url,
                model,
                api_key=api_key or None,
                env_key=preset.get("env_key", ""),
                activate=True,
                path=self.profiles_file,
            )
            if not ok:
                return info
            store = load_profiles(self.profiles_file)
            self._apply_profile_entry(pname, store["profiles"][pname])
            key_msg = " (API key saved to macOS Keychain)" if info == "keychain" else f" (key: {self.api_key_source})"
            return f"Saved & switched to profile `{pname}` ({self.backend} / {self.model}){key_msg}."

        if sub in load_profiles(self.profiles_file)["profiles"] or sub in PROVIDER_PRESETS:
            return self._handle_slash_command(f"/use {sub}")
        return "Usage: /profile [list | add <name> | use <name> | rm <name>]"

    @staticmethod
    def _load_history():
        if readline is None:
            return
        try:
            readline.set_history_length(500)
            if os.path.isfile(HISTORY_FILE):
                readline.read_history_file(HISTORY_FILE)
        except Exception:
            pass

    @staticmethod
    def _save_history():
        if readline is None:
            return
        try:
            os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
            readline.write_history_file(HISTORY_FILE)
        except Exception:
            pass

    def repl(self):
        self._load_history()
        lang = self._ui_lang()
        print(t("banner_title", lang))
        print(t("banner_profile", lang, profile=self.profile_name, backend=self.backend))
        print(t("banner_model", lang, model=self.model))
        print(t("banner_root", lang, root=self.root))
        print(t("banner_lang", lang, mode=self.lang_pref))
        print(t("banner_hint", lang))
        try:
            while True:
                try:
                    text = input("You> ").strip()
                except EOFError:
                    print()
                    break
                except KeyboardInterrupt:
                    print()
                    continue
                if not text:
                    continue
                if text.lower() in ("exit", "quit", "退出", "終了"):
                    break
                slash_reply = self._handle_slash_command(text)
                if slash_reply is not None:
                    print(slash_reply)
                    continue
                try:
                    reply = self.run_turn(text, stream=True)
                    if getattr(self, "_turn_interrupted", False):
                        print(t("turn_interrupted", self._ui_lang()))
                        continue
                    if not getattr(self, "_last_streamed", False):
                        print("Agent>", reply)
                except Exception as exc:
                    print(f"Error: {exc}")
        finally:
            self._save_history()


class CLIController:
    """Explicit REPL controller backed by shared session and runtime state.

    The legacy mixin remains available for callers that still import it.  The
    composed agent uses this controller instead, so its mutable configuration
    and conversation state have one owner.  ``compatibility_owner`` is a
    temporary bridge for existing integrations that patch Agent methods.
    """

    _SESSION_FIELDS = frozenset({
        "lang_pref", "active_lang", "messages", "turn_user_text",
        "turn_read_local", "turn_read_sensitive", "current_turn_sensitive",
        "turn_saw_untrusted", "turn_interrupted", "non_interactive",
    })
    _RUNTIME_FIELDS = frozenset({
        "root", "allowed_roots", "trash_dir", "audit_log", "profiles_file",
        "memory", "profile_name", "backend", "base_url", "model", "api_key",
        "api_key_source",
    })

    def __init__(
        self,
        session: Any,
        runtime: Any,
        compatibility_owner: Optional[Any] = None,
        callbacks: Optional[Dict[str, Callable[..., Any]]] = None,
    ) -> None:
        object.__setattr__(self, "session", session)
        object.__setattr__(self, "runtime", runtime)
        object.__setattr__(self, "compatibility_owner", compatibility_owner)
        object.__setattr__(self, "callbacks", dict(callbacks or {}))

    def __getattr__(self, name: str) -> Any:
        if name == "_turn_interrupted":
            return self.session.turn_interrupted
        if name in self._SESSION_FIELDS and hasattr(self.session, name):
            return getattr(self.session, name)
        if name in self._RUNTIME_FIELDS and hasattr(self.runtime, name):
            return getattr(self.runtime, name)
        owner = object.__getattribute__(self, "compatibility_owner")
        callbacks = object.__getattribute__(self, "callbacks")
        callback = callbacks.get(name)
        if callback is not None:
            return callback
        if owner is not None:
            override = getattr(owner, "__dict__", {}).get(name)
            if override is not None:
                return override
            class_value = getattr(type(owner), "__dict__", {}).get(name)
            if class_value is not None:
                if hasattr(class_value, "__get__"):
                    return class_value.__get__(owner, type(owner))
                return class_value
            for component_name in ("tools", "workspace", "http", "llm", "guards", "fast_path"):
                component = getattr(owner, "__dict__", {}).get(component_name)
                if component is None:
                    continue
                try:
                    return getattr(component, name)
                except AttributeError:
                    continue
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "_turn_interrupted":
            self.session.turn_interrupted = bool(value)
            return
        if name in self._SESSION_FIELDS and hasattr(self.session, name):
            setattr(self.session, name, value)
            return
        if name in self._RUNTIME_FIELDS and hasattr(self.runtime, name):
            setattr(self.runtime, name, value)
            return
        object.__setattr__(self, name, value)

    # These small wrappers keep the implementation in one place during the
    # migration while making the composed boundary independently instantiable.
    def _ui_lang(self):
        return CLIMixin._ui_lang(self)

    def _handle_slash_command(self, text):
        return CLIMixin._handle_slash_command(self, text)

    def _handle_profile_command(self, arg):
        return CLIMixin._handle_profile_command(self, arg)

    @staticmethod
    def _load_history():
        return CLIMixin._load_history()

    @staticmethod
    def _save_history():
        return CLIMixin._save_history()

    def repl(self):
        return CLIMixin.repl(self)


def run_cli(agent_cls):
    from . import __version__

    parser = argparse.ArgumentParser(description="Local terminal file & web assistant (mac-agent)")
    parser.add_argument("--version", action="version", version=f"mac-agent {__version__}")
    parser.add_argument("--root", default=".", help="working dir; agent may only modify files inside it (default: current dir)")
    parser.add_argument("--profile", default=None, help="saved profile or preset name (ollama / claude / deepseek / openai / gemini / openrouter / lmstudio / ...)")
    parser.add_argument("--backend", default=None, choices=SUPPORTED_BACKENDS, help="override backend protocol: ollama / openai / anthropic")
    parser.add_argument("--base-url", default=None, help="override API base URL")
    parser.add_argument("--api-key", default=None, help="override API key for this invocation")
    parser.add_argument("--model", default=None, help=f"override model name (default: active profile or {DEFAULT_MODEL})")
    parser.add_argument("--trash-dir", default=None, help="trash dir (default: ~/.Trash)")
    parser.add_argument("--lang", default=DEFAULT_LANG, help="UI & reply language: auto / en / zh / ja (default: auto)")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress progress and tool diagnostics on stderr (one-shot mode)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one JSON object on stdout (one-shot mode)",
    )
    parser.add_argument("instruction", nargs="?", help="one-shot instruction (omit to start interactive REPL)")
    args = parser.parse_args()

    # Reading stdin only when it is not a terminal keeps the normal REPL
    # responsive while allowing commands such as `git diff | agent "review"`.
    stdin_is_tty = bool(getattr(sys.stdin, "isatty", lambda: True)())
    piped_input = ""
    if not stdin_is_tty:
        piped_input = sys.stdin.read()
    has_piped_input = bool(piped_input.strip())
    one_shot = bool(args.instruction or has_piped_input)
    instruction = args.instruction
    if has_piped_input:
        if instruction:
            instruction = f"{instruction}\n\nPiped stdin content:\n{piped_input}"
        else:
            instruction = f"Process the following piped stdin content:\n{piped_input}"
    if not stdin_is_tty and not instruction:
        parser.error("non-interactive stdin requires an instruction or non-empty piped input")

    agent = agent_cls(
        args.root,
        model=args.model,
        trash_dir=args.trash_dir,
        lang=args.lang,
        profile=args.profile,
        backend=args.backend,
        base_url=args.base_url,
        api_key=args.api_key,
    )
    # Tool confirmation prompts must never block a pipeline. The central
    # PathMixin gate turns these requests into ordinary cancelled results.
    agent._non_interactive = (not stdin_is_tty) or args.json
    if args.json and not one_shot:
        parser.error("--json requires an instruction or piped stdin")
    @contextlib.contextmanager
    def _stderr_context():
        if not args.quiet:
            yield
            return
        with open(os.devnull, "w", encoding="utf-8") as quiet_stderr:
            with contextlib.redirect_stderr(quiet_stderr):
                yield

    with _stderr_context():
        agent.check_model()
    if one_shot:
        try:
            with _stderr_context():
                reply = agent.run_turn(instruction, stream=not args.json)
        except KeyboardInterrupt:
            reply = "Interrupted."
            if args.json:
                print(json.dumps({"ok": False, "error": reply}, ensure_ascii=False))
            else:
                print(reply, file=sys.stderr)
            return
        if getattr(agent, "_turn_interrupted", False):
            reply = t("turn_interrupted", agent._ui_lang())
            if args.json:
                print(json.dumps({"ok": False, "error": reply}, ensure_ascii=False))
            else:
                print(reply, file=sys.stderr)
            return
        if args.json:
            print(json.dumps({"ok": True, "reply": reply}, ensure_ascii=False))
        elif not getattr(agent, "_last_streamed", False):
            print("Agent>", reply)
    else:
        agent.repl()
