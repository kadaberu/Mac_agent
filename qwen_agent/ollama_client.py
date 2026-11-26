"""Ollama local HTTP client with streaming output, keep_alive caching, and auto-launcher."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from .config import OLLAMA_KEEP_ALIVE, OLLAMA_URL
from .schemas import TOOLS


class OllamaMixin:
    def _chat(self, messages, tools=TOOLS, stream_cb=None):
        """调用本地 Ollama /api/chat。
        - 提供 stream_cb 时启用流式输出，大幅降低首字延迟（TTFT）；
        - 启用 keep_alive 让模型常驻内存，避免多轮对话重复冷加载。
        """
        use_stream = stream_cb is not None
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
            OLLAMA_URL + "/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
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
            return {"error": f"Cannot connect to Ollama ({OLLAMA_URL}): {exc}. Run: ollama serve"}

    def check_model(self):
        for attempt in range(2):
            models = self._list_models()
            if models is not None:
                if self.model in models or any(m.startswith(self.model.split(":")[0]) for m in models):
                    return
            if attempt == 0:
                print("Ollama not running, starting it...", file=sys.stderr)
                self._start_ollama()
        raise SystemExit(
            f"Cannot connect to Ollama ({OLLAMA_URL}) or find model {self.model}. "
            f"Install Ollama and run: ollama pull {self.model}"
        )

    @staticmethod
    def _list_models():
        try:
            req = urllib.request.Request(OLLAMA_URL + "/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=10) as resp:
                return [m["name"] for m in json.loads(resp.read().decode("utf-8")).get("models", [])]
        except Exception:
            return None

    @staticmethod
    def _start_ollama():
        """Ollama 未运行时自动启动（优先用 Ollama.app，其次用 ollama serve）。"""
        try:
            if os.path.isdir("/Applications/Ollama.app"):
                subprocess.Popen(["open", "-a", "Ollama"], start_new_session=True)
            else:
                with open("/tmp/qwen-agent-ollama.log", "a") as fh:
                    subprocess.Popen(
                        ["ollama", "serve"], stdout=fh, stderr=fh, start_new_session=True
                    )
            time.sleep(3)
        except Exception:
            pass
