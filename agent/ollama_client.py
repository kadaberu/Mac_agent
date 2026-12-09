"""Multi-backend LLM HTTP client (Ollama, OpenAI-compatible, and Anthropic Claude) — zero pip deps."""

import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional, Tuple

from .config import OLLAMA_KEEP_ALIVE, OLLAMA_URL
from .schemas import TOOLS
from .runtime import RuntimeConfig

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_DIRECT_API_DOMAINS = (
    "api.deepseek.com",
    "dashscope.aliyuncs.com",
    "api.moonshot.cn",
    "open.bigmodel.cn",
    "ark.cn-beijing.volces.com",
)
_SSL_CTX_CACHE = None


def _build_macos_ssl_context():
    """Build a verified SSLContext using macOS System Keychain roots (fixes python.org cafile=None with 0 pip deps)."""
    global _SSL_CTX_CACHE
    if _SSL_CTX_CACHE is not None:
        return _SSL_CTX_CACHE
    ctx = ssl.create_default_context()
    sec = shutil.which("security")
    loaded_any = False
    if sec:
        for kc in (
            "/System/Library/Keychains/SystemRootCertificates.keychain",
            "/Library/Keychains/System.keychain",
        ):
            if not os.path.exists(kc):
                continue
            try:
                proc = subprocess.run([sec, "find-certificate", "-a", "-p", kc], capture_output=True, text=True, timeout=8)
                if proc.returncode == 0 and "BEGIN CERTIFICATE" in (proc.stdout or ""):
                    ctx.load_verify_locations(cadata=proc.stdout)
                    loaded_any = True
            except Exception:
                continue
    if not loaded_any and os.path.isfile("/etc/ssl/cert.pem"):
        try:
            ctx.load_verify_locations(cafile="/etc/ssl/cert.pem")
        except Exception:
            pass
    _SSL_CTX_CACHE = ctx
    return ctx


class LLMClient:
    """Own Ollama, OpenAI-compatible, and Anthropic protocol communication."""

    def __init__(
        self,
        config: RuntimeConfig,
        http: Any,
        compatibility_owner: Optional[Any] = None,
    ) -> None:
        self.config = config
        self.http = http
        self._compatibility_owner = compatibility_owner

    def __getattr__(self, name: str) -> Any:
        if hasattr(self.config, name):
            return getattr(self.config, name)
        raise AttributeError(name)

    def _compatibility_override(
        self, name: str, *args: Any, **kwargs: Any
    ) -> Tuple[bool, Any]:
        owner = self._compatibility_owner
        override = getattr(owner, "__dict__", {}).get(name) if owner is not None else None
        if override is not None:
            return True, override(*args, **kwargs)
        return False, None

    def _call_compatibility_override(
        self, name: str, fallback: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        has_override, result = self._compatibility_override(name, *args, **kwargs)
        return result if has_override else fallback(*args, **kwargs)

    def _current_backend(self):
        return (getattr(self, "backend", None) or "ollama").strip().lower()

    def _current_base_url(self):
        url = (getattr(self, "base_url", None) or OLLAMA_URL).strip().rstrip("/")
        return url or OLLAMA_URL

    def _current_api_key(self):
        return (getattr(self, "api_key", None) or "").strip()

    def _urlopen_api(self, req, timeout=180):
        """Open API HTTP request with smart proxy routing and macOS system root certificates."""
        host = (urllib.parse.urlparse(req.full_url).hostname or "").lower()
        is_direct = host in _LOCAL_HOSTS or any(host == d or host.endswith("." + d) for d in _DIRECT_API_DOMAINS)
        https_handler = urllib.request.HTTPSHandler(context=_build_macos_ssl_context())
        if is_direct:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), https_handler)
            return opener.open(req, timeout=timeout)
        proxy = self.http._call_compatibility_override(
            "_http_proxy", self.http._http_proxy
        )
        if proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
                https_handler,
            )
            return opener.open(req, timeout=timeout)
        opener = urllib.request.build_opener(https_handler)
        return opener.open(req, timeout=timeout)

    def _open_api(self, req, timeout=180):
        return self._call_compatibility_override(
            "_urlopen_api", self._urlopen_api, req, timeout=timeout
        )

    @staticmethod
    def _parse_http_error(exc, label):
        detail = str(exc)
        if isinstance(exc, urllib.error.HTTPError):
            try:
                body = exc.read().decode("utf-8", errors="replace")
                parsed = json.loads(body)
                err_obj = parsed.get("error")
                if isinstance(err_obj, dict) and err_obj.get("message"):
                    detail = f"HTTP {exc.code}: {err_obj['message']}"
                elif isinstance(err_obj, str):
                    detail = f"HTTP {exc.code}: {err_obj}"
                elif body.strip():
                    detail = f"HTTP {exc.code}: {body.strip()[:240]}"
            except Exception:
                detail = f"HTTP {exc.code}: {exc.reason}"
        return f"{label} error: {detail}"

    def _chat(self, messages, tools=TOOLS, stream_cb=None):
        backend = self._current_backend()
        if backend == "openai":
            return self._chat_openai(messages, tools=tools, stream_cb=stream_cb)
        if backend == "anthropic":
            return self._chat_anthropic(messages, tools=tools, stream_cb=stream_cb)
        return self._chat_ollama(messages, tools=tools, stream_cb=stream_cb)

    # ---------- 1. Local Ollama Protocol ----------

    def _chat_ollama(self, messages, tools=TOOLS, stream_cb=None):
        """Call local Ollama /api/chat with optional streaming and keep_alive residency."""
        use_stream = stream_cb is not None
        base_url = self._current_base_url()
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": use_stream,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0.2},
        }
        if tools is not None:
            payload["tools"] = tools
        req = urllib.request.Request(
            base_url + "/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._open_api(req, timeout=300) as resp:
                if not use_stream:
                    return json.loads(resp.read().decode("utf-8"))
                content_parts = []
                tool_calls = []
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        return {"error": chunk["error"]}
                    msg = chunk.get("message") or {}
                    piece = msg.get("content") or ""
                    if piece:
                        content_parts.append(piece)
                        stream_cb(piece)
                    if msg.get("tool_calls"):
                        tool_calls.extend(msg["tool_calls"])
                    if chunk.get("done"):
                        break
                return {
                    "message": {
                        "role": "assistant",
                        "content": "".join(content_parts),
                        "tool_calls": tool_calls,
                    }
                }
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            return {"error": f"Cannot connect to Ollama ({base_url}): {exc}. Run: ollama serve"}

    # ---------- 2. OpenAI-Compatible Protocol (DeepSeek / OpenAI / Gemini / OpenRouter / Qwen / Groq / LM Studio / llama.cpp) ----------

    @staticmethod
    def _to_openai_messages(messages):
        """Convert internal history to strict OpenAI Chat Completions format."""
        sys_parts = []
        body = []
        pending_ids = []
        call_seq = 0

        for idx, m in enumerate(messages):
            role = m.get("role")
            content = m.get("content") or ""
            if role == "system":
                if idx == 0 or idx == len(messages) - 1:
                    if content:
                        sys_parts.append(content)
                else:
                    if content:
                        body.append({"role": "user", "content": f"[System note] {content}"})
                continue

            if role == "assistant":
                tcs = m.get("tool_calls") or []
                if tcs:
                    oa_calls = []
                    pending_ids = []
                    for tc in tcs:
                        call_seq += 1
                        fn = tc.get("function") or {}
                        cid = tc.get("id") or f"call_{call_seq}"
                        args = fn.get("arguments", {})
                        args_str = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                        oa_calls.append({
                            "id": cid,
                            "type": "function",
                            "function": {"name": fn.get("name", ""), "arguments": args_str},
                        })
                        pending_ids.append(cid)
                    body.append({"role": "assistant", "content": content or None, "tool_calls": oa_calls})
                else:
                    body.append({"role": "assistant", "content": content})
                continue

            if role == "tool":
                cid = m.get("tool_call_id") or (pending_ids.pop(0) if pending_ids else f"call_{call_seq or 1}")
                body.append({"role": "tool", "tool_call_id": cid, "content": content})
                continue

            body.append({"role": role or "user", "content": content})

        out = []
        if sys_parts:
            out.append({"role": "system", "content": "\n\n".join(sys_parts)})
        out.extend(body)
        return out

    @staticmethod
    def _normalize_openai_tool_calls(raw_calls):
        normalized = []
        for idx, tc in enumerate(raw_calls or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError:
                    parsed_args = {}
            elif isinstance(raw_args, dict):
                parsed_args = raw_args
            else:
                parsed_args = {}
            normalized.append({
                "id": tc.get("id") or f"call_{idx + 1}",
                "function": {"name": fn.get("name", ""), "arguments": parsed_args},
            })
        return normalized

    def _chat_openai(self, messages, tools=TOOLS, stream_cb=None):
        base_url = self._current_base_url()
        endpoint = base_url if base_url.endswith("/chat/completions") else base_url + "/chat/completions"
        api_key = self._current_api_key()
        host = (urllib.parse.urlparse(endpoint).hostname or "").lower()
        if not api_key and host not in _LOCAL_HOSTS:
            return {"error": f"Missing API key for `{getattr(self, 'profile_name', 'openai')}`. Run `/profile add {getattr(self, 'profile_name', 'openai')}` or set MAC_AGENT_API_KEY."}

        use_stream = stream_cb is not None
        payload = {
            "model": self.model,
            "messages": self._to_openai_messages(messages),
            "temperature": 0.2,
            "stream": use_stream,
        }
        if tools:
            payload["tools"] = tools

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if "openrouter.ai" in host:
            headers["HTTP-Referer"] = "https://github.com/kadaberu/Mac_agent"
            headers["X-Title"] = "Mac Agent"

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        try:
            with self._open_api(req, timeout=180) as resp:
                if not use_stream:
                    data = json.loads(resp.read().decode("utf-8"))
                    if "error" in data:
                        err = data["error"]
                        return {"error": err.get("message", str(err)) if isinstance(err, dict) else str(err)}
                    choice = (data.get("choices") or [{}])[0]
                    msg = choice.get("message") or {}
                    return {
                        "message": {
                            "role": "assistant",
                            "content": msg.get("content") or "",
                            "tool_calls": self._normalize_openai_tool_calls(msg.get("tool_calls")),
                        }
                    }

                content_parts = []
                tc_acc = {}
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        err = chunk["error"]
                        return {"error": err.get("message", str(err)) if isinstance(err, dict) else str(err)}
                    delta = ((chunk.get("choices") or [{}])[0]).get("delta") or {}
                    piece = delta.get("content") or ""
                    if piece:
                        content_parts.append(piece)
                        stream_cb(piece)
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = tc_acc.setdefault(idx, {"id": "", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
                raw_tcs = [tc_acc[k] for k in sorted(tc_acc)]
                return {
                    "message": {
                        "role": "assistant",
                        "content": "".join(content_parts),
                        "tool_calls": self._normalize_openai_tool_calls(raw_tcs),
                    }
                }
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            return {"error": self._parse_http_error(exc, f"OpenAI-compatible API ({endpoint})")}

    # ---------- 3. Anthropic Claude Native Messages Protocol ----------

    @staticmethod
    def _to_anthropic_payload(messages, tools):
        """Convert internal history + OpenAI tool schemas to Anthropic Messages API format."""
        sys_parts = []
        raw_turns = []
        pending_ids = []
        call_seq = 0

        for idx, m in enumerate(messages):
            role = m.get("role")
            content = m.get("content") or ""
            if role == "system":
                if idx == 0 or idx == len(messages) - 1:
                    if content:
                        sys_parts.append(content)
                else:
                    if content:
                        raw_turns.append(("user", [{"type": "text", "text": f"[System note] {content}"}]))
                continue

            if role == "assistant":
                blocks = []
                if content:
                    blocks.append({"type": "text", "text": content})
                pending_ids = []
                for tc in m.get("tool_calls") or []:
                    call_seq += 1
                    fn = tc.get("function") or {}
                    cid = tc.get("id") or f"toolu_{call_seq}"
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args) if args.strip() else {}
                        except json.JSONDecodeError:
                            args = {}
                    if not isinstance(args, dict):
                        args = {}
                    blocks.append({"type": "tool_use", "id": cid, "name": fn.get("name", ""), "input": args})
                    pending_ids.append(cid)
                if blocks:
                    raw_turns.append(("assistant", blocks))
                continue

            if role == "tool":
                cid = m.get("tool_call_id") or (pending_ids.pop(0) if pending_ids else f"toolu_{call_seq or 1}")
                raw_turns.append(("user", [{"type": "tool_result", "tool_use_id": cid, "content": content or "(empty)"}]))
                continue

            raw_turns.append(("user", [{"type": "text", "text": content or " "}]))

        # Coalesce consecutive turns with the same role (Anthropic strictly requires alternating user/assistant)
        anth_messages = []
        for role, blocks in raw_turns:
            if anth_messages and anth_messages[-1]["role"] == role:
                anth_messages[-1]["content"].extend(blocks)
            else:
                anth_messages.append({"role": role, "content": list(blocks)})
        if anth_messages and anth_messages[0]["role"] != "user":
            anth_messages.insert(0, {"role": "user", "content": [{"type": "text", "text": "Continue."}]})

        anth_tools = []
        for t_def in tools or []:
            fn = t_def.get("function") or {}
            anth_tools.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            })

        return "\n\n".join(sys_parts), anth_messages, anth_tools

    def _chat_anthropic(self, messages, tools=TOOLS, stream_cb=None):
        base_url = self._current_base_url()
        if base_url.endswith("/v1/messages") or base_url.endswith("/messages"):
            endpoint = base_url
        elif base_url.endswith("/v1"):
            endpoint = base_url + "/messages"
        else:
            endpoint = base_url + "/v1/messages"

        api_key = self._current_api_key()
        if not api_key:
            pname = getattr(self, "profile_name", "claude")
            return {"error": f"Missing Anthropic API key for `{pname}`. Run `/profile add {pname}` or set ANTHROPIC_API_KEY."}

        sys_text, anth_messages, anth_tools = self._to_anthropic_payload(messages, tools)
        use_stream = stream_cb is not None
        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": 0.2,
            "messages": anth_messages,
            "stream": use_stream,
        }
        if sys_text:
            payload["system"] = sys_text
        if anth_tools:
            payload["tools"] = anth_tools

        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
        )
        try:
            with self._open_api(req, timeout=180) as resp:
                if not use_stream:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data.get("type") == "error":
                        err = data.get("error") or {}
                        return {"error": err.get("message", str(err))}
                    text_parts = []
                    tool_calls = []
                    for block in data.get("content") or []:
                        btype = block.get("type")
                        if btype == "text":
                            text_parts.append(block.get("text") or "")
                        elif btype == "tool_use":
                            tool_calls.append({
                                "id": block.get("id") or f"toolu_{len(tool_calls) + 1}",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": block.get("input") if isinstance(block.get("input"), dict) else {},
                                },
                            })
                    return {
                        "message": {
                            "role": "assistant",
                            "content": "".join(text_parts),
                            "tool_calls": tool_calls,
                        }
                    }

                text_parts = []
                tool_blocks = {}
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    try:
                        ev = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    etype = ev.get("type")
                    if etype == "error":
                        err = ev.get("error") or {}
                        return {"error": err.get("message", str(err))}
                    elif etype == "content_block_start":
                        idx = ev.get("index", 0)
                        cb = ev.get("content_block") or {}
                        if cb.get("type") == "tool_use":
                            tool_blocks[idx] = {
                                "id": cb.get("id") or f"toolu_{idx + 1}",
                                "name": cb.get("name", ""),
                                "json_parts": [],
                                "input": cb.get("input") if isinstance(cb.get("input"), dict) else {},
                            }
                    elif etype == "content_block_delta":
                        idx = ev.get("index", 0)
                        delta = ev.get("delta") or {}
                        dtype = delta.get("type")
                        if dtype == "text_delta":
                            piece = delta.get("text") or ""
                            if piece:
                                text_parts.append(piece)
                                stream_cb(piece)
                        elif dtype == "input_json_delta" and idx in tool_blocks:
                            tool_blocks[idx]["json_parts"].append(delta.get("partial_json") or "")

                tool_calls = []
                for idx in sorted(tool_blocks):
                    tb = tool_blocks[idx]
                    raw_json = "".join(tb["json_parts"]).strip()
                    args = tb["input"]
                    if raw_json:
                        try:
                            args = json.loads(raw_json)
                        except json.JSONDecodeError:
                            args = {}
                    tool_calls.append({
                        "id": tb["id"],
                        "function": {"name": tb["name"], "arguments": args if isinstance(args, dict) else {}},
                    })
                return {
                    "message": {
                        "role": "assistant",
                        "content": "".join(text_parts),
                        "tool_calls": tool_calls,
                    }
                }
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            return {"error": self._parse_http_error(exc, f"Anthropic API ({endpoint})")}

    # ---------- Startup Check & Model Discovery ----------

    def check_model(self):
        backend = self._current_backend()
        base_url = self._current_base_url()
        if backend != "ollama":
            host = (urllib.parse.urlparse(base_url).hostname or "").lower()
            if host not in _LOCAL_HOSTS and not self._current_api_key():
                pname = getattr(self, "profile_name", backend)
                print(
                    f"Warning: No API key configured for `{pname}` ({backend}). "
                    f"Run `/profile add {pname}` inside the REPL or set MAC_AGENT_API_KEY.",
                    file=sys.stderr,
                )
            return

        for attempt in range(2):
            models = self._call_compatibility_override("_list_models", self._list_models)
            if models is not None:
                if self.model in models or any(m.startswith(self.model.split(":")[0]) for m in models):
                    return
            if attempt == 0:
                print("Ollama not running, starting it...", file=sys.stderr)
                self._start_ollama()
        raise SystemExit(
            f"Cannot connect to Ollama ({base_url}) or find model {self.model}. "
            f"Install Ollama and run: ollama pull {self.model}"
        )

    def _list_models(self):
        backend = self._current_backend()
        base_url = self._current_base_url()
        if backend == "ollama":
            try:
                req = urllib.request.Request(base_url + "/api/tags", method="GET")
                with self._open_api(req, timeout=10) as resp:
                    return [m["name"] for m in json.loads(resp.read().decode("utf-8")).get("models", [])]
            except Exception:
                return None
        if backend == "openai":
            try:
                endpoint = base_url if base_url.endswith("/models") else base_url + "/models"
                headers = {}
                key = self._current_api_key()
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                req = urllib.request.Request(endpoint, headers=headers, method="GET")
                with self._open_api(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return [m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            except Exception:
                return None
        return None

    @staticmethod
    def _start_ollama():
        """Auto-start Ollama when not running (prefer Ollama.app, fall back to `ollama serve`)."""
        try:
            if os.path.isdir("/Applications/Ollama.app"):
                subprocess.Popen(["open", "-a", "Ollama"], start_new_session=True)
            else:
                with open("/tmp/mac-agent-ollama.log", "a") as fh:
                    subprocess.Popen(
                        ["ollama", "serve"], stdout=fh, stderr=fh, start_new_session=True
                    )
            time.sleep(3)
        except Exception:
            pass


OllamaMixin = LLMClient
LLMClientMixin = LLMClient
