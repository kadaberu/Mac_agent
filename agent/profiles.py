"""Multi-provider profile store (~/.local-file-agent/profiles.json) and macOS Keychain API key vault.

Shared by both the CLI and future macOS GUI so users configure keys once and switch models effortlessly.
Zero external pip dependencies — stores metadata in JSON and secrets in macOS native Keychain (`security`).
"""

import json
import os
import re
import shutil
import subprocess

from .config import DEFAULT_MODEL, OLLAMA_URL, PROFILES_FILE

KEYCHAIN_SERVICE = "mac-agent.api-key"
SUPPORTED_BACKENDS = ("ollama", "openai", "anthropic")

PROVIDER_PRESETS = {
    "ollama": {
        "backend": "ollama",
        "base_url": OLLAMA_URL,
        "model": DEFAULT_MODEL,
        "needs_key": False,
        "env_key": "",
        "label": "Local Ollama (zero-config default)",
    },
    "lmstudio": {
        "backend": "openai",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "qwen2.5-7b-instruct",
        "needs_key": False,
        "env_key": "",
        "label": "Local LM Studio",
    },
    "llamacpp": {
        "backend": "openai",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "local-model",
        "needs_key": False,
        "env_key": "",
        "label": "Local llama.cpp / llama-server",
    },
    "mlx": {
        "backend": "openai",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "mlx-community/Qwen2.5-7B-Instruct-4bit",
        "needs_key": False,
        "env_key": "",
        "label": "Local Apple MLX Server",
    },
    "deepseek": {
        "backend": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "needs_key": True,
        "env_key": "DEEPSEEK_API_KEY",
        "label": "DeepSeek (deepseek-chat / deepseek-reasoner)",
    },
    "claude": {
        "backend": "anthropic",
        "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-4-5",
        "needs_key": True,
        "env_key": "ANTHROPIC_API_KEY",
        "label": "Anthropic Claude (Messages API)",
    },
    "openai": {
        "backend": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "env_key": "OPENAI_API_KEY",
        "label": "OpenAI (GPT-4o / GPT-4.1)",
    },
    "gemini": {
        "backend": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "needs_key": True,
        "env_key": "GEMINI_API_KEY",
        "label": "Google Gemini (OpenAI-compatible)",
    },
    "openrouter": {
        "backend": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "anthropic/claude-sonnet-4.5",
        "needs_key": True,
        "env_key": "OPENROUTER_API_KEY",
        "label": "OpenRouter (Multi-model gateway)",
    },
    "qwen": {
        "backend": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "needs_key": True,
        "env_key": "DASHSCOPE_API_KEY",
        "label": "Alibaba Qwen / DashScope",
    },
    "groq": {
        "backend": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "needs_key": True,
        "env_key": "GROQ_API_KEY",
        "label": "Groq Cloud",
    },
    "xai": {
        "backend": "openai",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-3-mini",
        "needs_key": True,
        "env_key": "XAI_API_KEY",
        "label": "xAI Grok",
    },
}


def sanitize_profile_name(raw):
    name = re.sub(r"[^a-zA-Z0-9._\-]+", "-", (raw or "").strip().lower()).strip("-")
    return name[:40]


def infer_backend_from_url(base_url):
    low = (base_url or "").strip().lower()
    if "anthropic" in low:
        return "anthropic"
    if ":11434" in low and "/v1" not in low:
        return "ollama"
    return "openai"


def keychain_set(profile_name, api_key):
    """Store or update an API key in macOS Keychain via `security -i` stdin (key never exposed in ps argv)."""
    sec = shutil.which("security")
    if not sec:
        return False, "macOS `security` CLI not found; set MAC_AGENT_API_KEY instead."
    safe_prof = sanitize_profile_name(profile_name)
    if not safe_prof:
        return False, "Invalid profile name for Keychain."
    hex_pw = (api_key or "").encode("utf-8").hex()
    stdin_cmd = f'add-generic-password -U -s "{KEYCHAIN_SERVICE}" -a "{safe_prof}" -X {hex_pw}\n'
    try:
        proc = subprocess.run(
            [sec, "-i"],
            input=stdin_cmd,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            return True, ""
        return False, (proc.stderr or proc.stdout or "keychain error").strip()
    except Exception as exc:
        return False, str(exc)


def keychain_get(profile_name):
    """Read an API key from macOS Keychain; returns empty string if absent."""
    sec = shutil.which("security")
    if not sec or not profile_name:
        return ""
    try:
        proc = subprocess.run(
            [sec, "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", profile_name, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    return ""


def keychain_delete(profile_name):
    sec = shutil.which("security")
    if not sec or not profile_name:
        return False
    try:
        proc = subprocess.run(
            [sec, "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", profile_name],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _default_store():
    return {
        "active": "ollama",
        "profiles": {
            "ollama": {
                "backend": "ollama",
                "base_url": OLLAMA_URL,
                "model": DEFAULT_MODEL,
            },
        },
    }


def load_profiles(path=None):
    """Load saved provider profiles (always guaranteeing the built-in `ollama` profile exists)."""
    store_path = path or PROFILES_FILE
    data = _default_store()
    if os.path.isfile(store_path):
        try:
            with open(store_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                profs = loaded.get("profiles")
                if isinstance(profs, dict):
                    for k, v in profs.items():
                        if isinstance(v, dict) and v.get("backend") in SUPPORTED_BACKENDS:
                            entry = {
                                "backend": v["backend"],
                                "base_url": (v.get("base_url") or "").strip().rstrip("/"),
                                "model": (v.get("model") or "").strip(),
                            }
                            if v.get("env_key"):
                                entry["env_key"] = str(v["env_key"]).strip()
                            data["profiles"][k] = entry
                act = loaded.get("active")
                if isinstance(act, str) and act in data["profiles"]:
                    data["active"] = act
        except Exception:
            pass
    return data


def save_profiles(store, path=None):
    """Save provider profile metadata atomically (strictly excluding secrets)."""
    store_path = path or PROFILES_FILE
    os.makedirs(os.path.dirname(store_path), exist_ok=True)
    clean_profiles = {}
    for k, v in (store.get("profiles") or {}).items():
        if not isinstance(v, dict):
            continue
        entry = {
            "backend": v.get("backend", "openai"),
            "base_url": (v.get("base_url") or "").strip().rstrip("/"),
            "model": (v.get("model") or "").strip(),
        }
        if v.get("env_key"):
            entry["env_key"] = str(v["env_key"]).strip()
        clean_profiles[k] = entry
    payload = {
        "active": store.get("active") if store.get("active") in clean_profiles else "ollama",
        "profiles": clean_profiles,
    }
    tmp_path = store_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, store_path)
    return payload


def upsert_profile(name, backend, base_url, model, api_key=None, env_key="", activate=False, path=None):
    """Create or update a profile; store api_key in macOS Keychain if provided."""
    clean_name = sanitize_profile_name(name)
    if not clean_name:
        return False, "Invalid profile name."
    if backend not in SUPPORTED_BACKENDS:
        return False, f"Unsupported backend: {backend}. Choose from: {', '.join(SUPPORTED_BACKENDS)}"
    base_url = (base_url or "").strip().rstrip("/")
    model = (model or "").strip()
    if not base_url or not model:
        return False, "base_url and model are required."

    key_note = ""
    if api_key:
        ok, err = keychain_set(clean_name, api_key.strip())
        if not ok:
            return False, f"Failed to save API key to macOS Keychain: {err}"
        key_note = "keychain"

    store = load_profiles(path)
    entry = {"backend": backend, "base_url": base_url, "model": model}
    if env_key:
        entry["env_key"] = env_key
    elif clean_name in PROVIDER_PRESETS and PROVIDER_PRESETS[clean_name].get("env_key"):
        entry["env_key"] = PROVIDER_PRESETS[clean_name]["env_key"]
    store["profiles"][clean_name] = entry
    if activate:
        store["active"] = clean_name
    save_profiles(store, path)
    return True, key_note


def remove_profile(name, path=None):
    clean_name = sanitize_profile_name(name)
    if clean_name == "ollama":
        return False, "Cannot remove the built-in `ollama` profile."
    store = load_profiles(path)
    if clean_name not in store["profiles"]:
        return False, f"Profile not found: {name}"
    del store["profiles"][clean_name]
    if store.get("active") == clean_name:
        store["active"] = "ollama"
    save_profiles(store, path)
    keychain_delete(clean_name)
    return True, ""


def set_active_profile(name, path=None):
    """Switch active profile (supports saved profiles OR built-in presets on the fly)."""
    clean_name = sanitize_profile_name(name)
    store = load_profiles(path)
    if clean_name in store["profiles"]:
        store["active"] = clean_name
        save_profiles(store, path)
        return True, store["profiles"][clean_name]
    if clean_name in PROVIDER_PRESETS:
        preset = PROVIDER_PRESETS[clean_name]
        entry = {
            "backend": preset["backend"],
            "base_url": preset["base_url"].rstrip("/"),
            "model": preset["model"],
        }
        if preset.get("env_key"):
            entry["env_key"] = preset["env_key"]
        store["profiles"][clean_name] = entry
        store["active"] = clean_name
        save_profiles(store, path)
        return True, entry
    return False, None


def resolve_api_key(profile_name, entry=None, explicit_key="", env_override=""):
    """Resolve API key with source label: explicit -> MAC_AGENT_API_KEY -> Keychain -> provider env."""
    if explicit_key:
        return explicit_key.strip(), "cli"
    if env_override:
        return env_override.strip(), "env"
    kc = keychain_get(profile_name)
    if kc:
        return kc, "keychain"
    env_var = (entry or {}).get("env_key") or PROVIDER_PRESETS.get(profile_name, {}).get("env_key", "")
    if env_var:
        val = (os.environ.get(env_var) or "").strip()
        if val:
            return val, f"env:{env_var}"
    return "", "none"
