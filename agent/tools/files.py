"""Local filesystem, search, archive, and backup tools."""

import datetime as _dt
import fnmatch
import json
import os
import re
import shutil
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor

from ..config import (
    MAX_FILES,
    MAX_NO_EXT_BYTES,
    MAX_READ_BYTES,
    MAX_READ_CHARS,
    MAX_SCAN_CHARS,
    MAX_WRITE_CHARS,
    SEARCH_EXCLUDE_DIRS,
    SKIP_DIRS,
    TEXT_EXTS,
)

_EXCLUDE_SET = set(SEARCH_EXCLUDE_DIRS) | SKIP_DIRS

_SENSITIVE_DIR_PARTS = (".ssh", ".aws", ".gnupg", ".kube")
_SENSITIVE_EXACT_NAMES = frozenset({
    ".env", ".netrc", ".git-credentials", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    "credentials", "credentials.json", "cookies.binarycookies", "login data",
})
_SENSITIVE_SAFE_ENV_NAMES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})
_SENSITIVE_EXTS = frozenset({"pem", "key", "p12", "pfx", "kdbx", "keychain", "keychain-db"})


def _is_sensitive_path(real_path):
    """Detect credential/key/secret files that must require explicit user confirmation before reading."""
    real = os.path.realpath(real_path)
    base = os.path.basename(real).lower()
    ext = os.path.splitext(base)[1].lstrip(".")
    if base.endswith(".pub"):
        return False
    if base in _SENSITIVE_EXACT_NAMES or ext in _SENSITIVE_EXTS:
        return True
    if base.startswith(".env.") and base not in _SENSITIVE_SAFE_ENV_NAMES:
        return True
    if base.startswith("id_") and (not ext or ext in ("pem", "key")):
        return True
    if base.startswith("service-account") and ext == "json":
        return True
    norm_parts = [p.lower() for p in real.split(os.sep) if p]
    if any(part in _SENSITIVE_DIR_PARTS for part in norm_parts):
        return True
    if ".docker" in norm_parts and base == "config.json":
        return True
    if "keychains" in norm_parts and "library" in norm_parts:
        return True
    return False


def _glob_parts_match(path_parts, pat_parts):
    matched = [False] * (len(path_parts) + 1)
    matched[0] = True
    for pat in pat_parts:
        if pat == "**":
            for i in range(1, len(matched)):
                matched[i] = matched[i] or matched[i - 1]
        else:
            matched = [False] + [
                matched[i] and fnmatch.fnmatchcase(path_parts[i], pat)
                for i in range(len(path_parts))
            ]
    return matched[-1]


def _matches_file_glob(name, relative, pattern):
    pat = pattern.strip().replace("\\", "/")
    while pat.startswith("./"):
        pat = pat[2:]
    if not pat:
        return True
    if "/" not in pat:
        return fnmatch.fnmatchcase(name, pat)
    rel_parts = [p for p in relative.replace("\\", "/").split("/") if p and p != "."]
    pat_parts = [p for p in pat.split("/") if p and p != "."]
    return _glob_parts_match(rel_parts, pat_parts)


def _decode_text_preserving_encoding(raw_bytes):
    """Strictly decode text bytes without silent lossy replacement; returns (text, encoding) or (None, None)."""
    if b"\x00" in raw_bytes[:8192]:
        return None, None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp932"):
        try:
            return raw_bytes.decode(enc, errors="strict"), enc
        except UnicodeDecodeError:
            continue
    return None, None


class FileToolsMixin:
    def _tool_scan(self, args):
        path = args.get("path") or "."
        target = self.context.workspace._resolve(path, must_exist=True)
        if not os.path.isdir(target):
            return {"error": f"Not a directory: {path}"}
        dirs, files = [], []
        truncated = False
        stack = [target]
        while stack and not truncated:
            cur = stack.pop()
            try:
                entries = sorted(os.scandir(cur), key=lambda e: e.name)
            except OSError:
                continue
            sub_dirs = []
            for entry in entries:
                name = entry.name
                if name.startswith("."):
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if name not in SKIP_DIRS:
                            dirs.append(self.context.workspace._display(entry.path))
                            sub_dirs.append(entry.path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                ext = os.path.splitext(name)[1].lstrip(".").lower()
                files.append({
                    "path": self.context.workspace._display(entry.path),
                    "size": size,
                    "readable": ext in TEXT_EXTS and size <= MAX_READ_BYTES,
                })
                if len(files) >= MAX_FILES:
                    truncated = True
                    break
            for d in reversed(sub_dirs):
                stack.append(d)
        result = {
            "root": self.context.workspace._display(self.context.runtime.root),
            "dirs": dirs,
            "files": files,
            "truncated": truncated,
        }
        if len(json.dumps(result, ensure_ascii=False)) > MAX_SCAN_CHARS:
            result["files"] = result["files"][:50]
            result["dirs"] = result["dirs"][:50]
            result["truncated"] = True
            result["note"] = "Directory listing truncated"
        return result

    def _tool_read(self, args):
        path = args.get("path", "")
        real = self.context.workspace._resolve(path, must_exist=True, exts=TEXT_EXTS | {""})
        if not os.path.isfile(real):
            return {"error": f"Not a file: {path}"}
        if os.path.islink(real):
            return {"error": f"Symlink files are not supported: {path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        base_low = os.path.basename(real).lower()
        if ext not in TEXT_EXTS and base_low not in _SENSITIVE_SAFE_ENV_NAMES and not base_low.startswith(".env."):
            allow_no_ext = False
            if ext == "" and os.path.getsize(real) <= MAX_NO_EXT_BYTES:
                with open(real, "rb") as fh:
                    allow_no_ext = b"\x00" not in fh.read(8192)
            if not allow_no_ext:
                if ext in ("pdf", "docx", "doc", "rtf", "pptx", "ppt", "xlsx"):
                    return {"error": f"read_file cannot read .{ext} documents; use read_document instead"}
                if ext in ("png", "jpg", "jpeg", "heic", "tiff", "tif", "bmp", "webp"):
                    return {"error": "read_file cannot read images; use ocr_image to extract text from images"}
                return {"error": f"Unsupported file extension .{ext} (use read_file for plain text, read_document for documents)"}
        size = os.path.getsize(real)
        if size > MAX_READ_BYTES:
            return {"error": f"File exceeds {MAX_READ_BYTES // 1024} KB limit: {path}"}
        disp = self.context.workspace._display(real)
        is_sensitive = _is_sensitive_path(real)
        if is_sensitive:
            backend_label = f"{self.context.runtime.profile_name} / {self.context.runtime.model}".strip(" /")
            audit_args = {"path": disp, "sensitive": True}
            prompt = f"Read sensitive credential/key file {disp} (contents will be sent to active model: {backend_label})"
            if cancelled := self.context.workspace._confirm_or_cancel(
                "read_file", audit_args, prompt, error="Cancelled reading sensitive file",
            ):
                return cancelled
            self.context.workspace._audit("read_file", audit_args, {"ok": True, "sensitive": True}, True)
            self.context.session.mark_sensitive_read()
        with open(real, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(MAX_READ_CHARS + 1)
        self.context.session.turn_read_local = True
        truncated = len(content) > MAX_READ_CHARS
        result = {
            "path": disp,
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }
        if is_sensitive:
            # The dispatcher strips this private marker before sending the
            # result to the model, while retaining it in session history.
            result["_sensitive_read"] = True
        return result

    def _tool_write(self, args):
        path = args.get("path", "")
        content = args.get("content", "")
        if not isinstance(content, str):
            return {"error": "content must be a string"}
        if len(content) > MAX_WRITE_CHARS:
            return {"error": f"Content exceeds {MAX_WRITE_CHARS} character limit"}
        dst = self.context.workspace._resolve(path, write=True)
        rel = self.context.workspace._display(dst)
        existed = os.path.isfile(dst)
        prompt_desc = (
            f"Overwrite file {rel} ({len(content)} chars; previous version backed up for /undo)"
            if existed else f"Write new file {rel} ({len(content)} chars)"
        )
        if cancelled := self.context.workspace._confirm_or_cancel("write_file", {"path": rel}, prompt_desc):
            return cancelled
        backup_path = self.context.workspace._backup_file_for_undo(dst) if existed else None
        os.makedirs(os.path.dirname(dst) or self.context.runtime.root, exist_ok=True)
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)
        result = {"ok": True, "action": f"Wrote {rel}"}
        undo_meta = (
            {"type": "write_file", "path": dst, "existed": True, "backup": backup_path}
            if existed and backup_path
            else {"type": "write_file", "path": dst, "existed": False}
        )
        return self.context.workspace._audit("write_file", {"path": rel, "chars": len(content)}, result, True, undo=undo_meta)

    def _tool_move(self, args):
        return self._transfer_file(args, move=True)

    def _tool_copy(self, args):
        return self._transfer_file(args, move=False)

    def _transfer_file(self, args, *, move):
        workspace = self.context.workspace
        tool, verb = ("move_file", "Move") if move else ("copy_file", "Copy")
        src = workspace._resolve(args.get("src", ""), must_exist=True, write=move)
        dst = workspace._resolve(args.get("dst", ""), write=True)
        if os.path.isdir(dst):
            dst = workspace._resolve(os.path.join(dst, os.path.basename(src)), write=True)
        if src == dst:
            return {"error": "Source and destination are identical"}
        if os.path.isdir(src) and dst.startswith(src + os.sep):
            return {"error": f"Cannot {verb.lower()} a directory into its own subdirectory"}
        if not move and os.path.exists(dst):
            return {"error": f"Destination already exists; aborted to avoid overwrite: {workspace._display(dst)}"}

        route = f"{workspace._display(src)} -> {workspace._display(dst)}"
        if cancelled := workspace._confirm_or_cancel(tool, args, f"{verb} {route}"):
            return cancelled
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if move:
            shutil.move(src, dst)
            undo = {"type": "move", "from": src, "to": dst}
        else:
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            undo = {"type": "copy", "dst": dst}
        result = {"ok": True, "action": f"{'Moved' if move else 'Copied'} {route}"}
        return workspace._audit(tool, args, result, True, undo=undo)

    def _tool_delete(self, args):
        real = self.context.workspace._resolve(args.get("path", ""), must_exist=True, write=True)
        rel = self.context.workspace._display(real)
        if real in self.context.runtime.allowed_roots:
            return {"error": f"Cannot delete root directory itself: {rel}"}
        prompt = f"Move {rel} to Trash (reversible via /undo)"
        if cancelled := self.context.workspace._confirm_or_cancel("delete_file", args, prompt):
            return cancelled
        trash_path = self.context.workspace._move_to_trash(real)
        result = {"ok": True, "action": f"Moved {rel} to Trash"}
        undo = {"type": "delete", "original": real, "trash": trash_path}
        return self.context.workspace._audit("delete_file", args, result, True, undo=undo)

    @staticmethod
    def _find_by_filename(root, query, exts, limit=30, regex=False, case_sensitive=False, compiled_rx=None):
        """Fast filename search via os.scandir (supports substring and regex)."""
        needle = query if case_sensitive else query.casefold()
        ext_set = set(exts) if exts else None
        hits = []
        stack = [root]
        visited_dirs = 0
        while stack and len(hits) < limit and visited_dirs < 2000:
            cur = stack.pop()
            visited_dirs += 1
            try:
                it = os.scandir(cur)
            except OSError:
                continue
            with it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if name not in _EXCLUDE_SET:
                                stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if ext_set is not None:
                        e = os.path.splitext(name)[1].lstrip(".").lower()
                        if e not in ext_set:
                            continue
                    if regex and compiled_rx is not None:
                        matched = bool(compiled_rx.search(name))
                    else:
                        hay = name if case_sensitive else name.casefold()
                        matched = needle in hay
                    if matched:
                        hits.append(entry.path)
                        if len(hits) >= limit:
                            break
        return hits

    @staticmethod
    def _search_content_python_regex(path, compiled_rx, exts, show_lines=False, max_lines=60):
        """Pure-Python regex full-text search (supports lookarounds/\\d/\\s/\\w without rg or BSD grep limits)."""
        ext_set = set(exts) if exts else None
        file_hits = []
        line_hits = []
        stack = [path]
        visited_dirs = 0
        while stack and visited_dirs < 2000:
            cur = stack.pop()
            visited_dirs += 1
            try:
                it = os.scandir(cur)
            except OSError:
                continue
            with it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if name not in _EXCLUDE_SET:
                                stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_size > 2 * 1024 * 1024 or st.st_size == 0:
                            continue
                    except OSError:
                        continue
                    if ext_set is not None:
                        e = os.path.splitext(name)[1].lstrip(".").lower()
                        if e not in ext_set:
                            continue
                    try:
                        with open(entry.path, "rb") as fh:
                            raw = fh.read()
                        if b"\x00" in raw[:8192]:
                            continue
                        text = raw.decode("utf-8", errors="replace")
                    except OSError:
                        continue
                    if not compiled_rx.search(text):
                        continue
                    file_hits.append(entry.path)
                    if show_lines and len(line_hits) < max_lines:
                        for lineno, line in enumerate(text.splitlines(), 1):
                            if compiled_rx.search(line):
                                line_hits.append((entry.path, lineno, line.strip()[:160]))
                                if len(line_hits) >= max_lines:
                                    break
        return file_hits, line_hits

    def _search_content(self, path, query, exts, regex=False, case_sensitive=False,
                        show_lines=False, compiled_rx=None, max_lines=60):
        rg = shutil.which("rg")
        if regex:
            if rg:
                cmd = [rg, "--no-messages", "--max-filesize", "2M"]
                cmd.append("-n" if show_lines else "-l")
                if not case_sensitive:
                    cmd.append("-i")
                for d in SEARCH_EXCLUDE_DIRS:
                    cmd += ["-g", f"!{d}"]
                for e in exts:
                    cmd += ["-g", f"*.{e}"]
                cmd += ["-g", "!.*", "--", query, path]
                proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
                # rg exit code 2 means advanced PCRE syntax (e.g. lookarounds/backrefs); fall back cleanly to Python re.
                if proc.returncode != 2:
                    if not show_lines:
                        return [ln for ln in proc.stdout.splitlines() if ln], []
                    file_hits, line_hits = [], []
                    seen_files = set()
                    for ln in proc.stdout.splitlines():
                        parts = ln.split(":", 2)
                        if len(parts) < 3:
                            continue
                        fpath, lno_s, txt = parts
                        if fpath not in seen_files:
                            seen_files.add(fpath)
                            file_hits.append(fpath)
                        if len(line_hits) < max_lines and lno_s.isdigit():
                            line_hits.append((fpath, int(lno_s), txt.strip()[:160]))
                    return file_hits, line_hits
            return self._search_content_python_regex(
                path, compiled_rx, exts, show_lines=show_lines, max_lines=max_lines
            )

        if rg:
            cmd = [rg, "-F", "-n" if show_lines else "-l", "--no-messages", "--max-filesize", "2M"]
            if not case_sensitive:
                cmd.append("-i")
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["-g", f"!{d}"]
            for e in exts:
                cmd += ["-g", f"*.{e}"]
            cmd += ["-g", "!.*", "--", query, path]
        else:
            cmd = ["grep", "-F", "-rIn" if show_lines else "-rIl"]
            if not case_sensitive:
                cmd.append("-i")
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["--exclude-dir", d]
            for e in exts:
                cmd += ["--include", f"*.{e}"]
            cmd += ["--exclude", ".*", "--", query, path]
        proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
        if not show_lines:
            return [line for line in proc.stdout.splitlines() if line], []
        file_hits, line_hits = [], []
        seen_files = set()
        for ln in proc.stdout.splitlines():
            parts = ln.split(":", 2)
            if len(parts) < 3:
                continue
            fpath, lno_s, txt = parts
            if fpath not in seen_files:
                seen_files.add(fpath)
                file_hits.append(fpath)
            if len(line_hits) < max_lines and lno_s.isdigit():
                line_hits.append((fpath, int(lno_s), txt.strip()[:160]))
        return file_hits, line_hits

    def _tool_search(self, args):
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "query cannot be empty"}
        path = self.context.workspace._resolve(args.get("path") or ".", must_exist=True)
        try:
            max_results = max(1, int(args.get("limit") or args.get("max_results") or 30))
        except (TypeError, ValueError):
            max_results = 30
        file_type = (args.get("file_type") or args.get("ext") or "").strip()
        exts = [
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        ]
        use_regex = bool(args.get("regex", False))
        case_sensitive = bool(args.get("case_sensitive", False))
        show_lines = bool(args.get("show_lines", False))
        compiled_rx = None
        if use_regex:
            try:
                compiled_rx = re.compile(query, 0 if case_sensitive else re.I)
            except re.error as exc:
                return {"error": f"Invalid regex syntax: {exc}"}

        # Single-file search support
        if os.path.isfile(path):
            line_hits = []
            try:
                with open(path, "rb") as fh:
                    raw = fh.read(MAX_READ_BYTES)
                text = raw.decode("utf-8", errors="replace")
                q_low = query.casefold()
                for lno, line in enumerate(text.splitlines(), 1):
                    matched = (
                        bool(compiled_rx.search(line))
                        if use_regex
                        else ((query in line) if case_sensitive else (q_low in line.casefold()))
                    )
                    if matched:
                        line_hits.append((path, lno, line.strip()[:220]))
                        if len(line_hits) >= max_results * 2:
                            break
            except OSError as exc:
                return {"error": f"Failed to read file: {exc}"}
            disp = self.context.workspace._display(path)
            result = {
                "query": query,
                "regex": use_regex,
                "path": disp,
                "local_found": len(line_hits) > 0,
                "matches": [disp] if line_hits else [],
                "total": len(line_hits),
                "truncated": len(line_hits) >= max_results * 2,
            }
            if line_hits:
                self.context.session.turn_read_local = True
                result["lines"] = [f"{disp}:{lno}: {txt}" for _, lno, txt in line_hits]
            return result

        if not os.path.isdir(path):
            return {"error": f"Path is neither a file nor a directory: {path}"}
        default_fallback = not use_regex
        fb_raw = args.get("web_fallback") if "web_fallback" in args else args.get("fallback_web", default_fallback)
        fallback_web = bool(fb_raw)
        open_first = bool(args.get("open_first", False))

        try:
            with ThreadPoolExecutor(max_workers=2) as ex:
                fut_name = ex.submit(
                    self._find_by_filename,
                    path, query, exts, max_results, use_regex, case_sensitive, compiled_rx,
                )
                fut_content = ex.submit(
                    self._search_content,
                    path, query, exts, use_regex, case_sensitive, show_lines, compiled_rx, max_results * 2,
                )
                name_hits = fut_name.result()
                content_hits, line_hits = fut_content.result()
        except subprocess.TimeoutExpired:
            return {"error": "Search timed out (directory may be too large)"}

        merged = list(dict.fromkeys(name_hits + content_hits))
        matches = [self.context.workspace._display(f) for f in merged[:max_results]]
        result = {
            "query": query,
            "regex": use_regex,
            "path": self.context.workspace._display(path),
            "local_found": len(merged) > 0,
            "matches": matches,
            "total": len(merged),
            "truncated": len(merged) > max_results,
        }
        if show_lines and line_hits:
            result["lines"] = [
                f"{self.context.workspace._display(fp)}:{lno}: {txt}"
                for fp, lno, txt in line_hits[: max_results * 2]
            ]
        if merged:
            self.context.session.turn_read_local = True
        elif fallback_web and hasattr(self, "_tool_search_web"):
            web_q = query
            if exts and "脚本" not in query and "script" not in query.lower() and not any(e in query.lower() for e in exts):
                web_q = f"{query} {' '.join(exts[:2])}"
            web_res = self._tool_search_web({
                "query": web_q,
                "open_first": open_first,
            })
            result["web_fallback"] = web_res
            if web_res.get("ok"):
                result["ok"] = True
                result["note"] = "Not found locally; automatically fell back to web search"
        return result

    @staticmethod
    def _mdfind_escape(text):
        return (text or "").replace("\\", "\\\\").replace('"', '\\"')

    def _tool_spotlight_search(self, args):
        """Fast macOS Spotlight (mdfind) search by keyword, extension, modified days, and optional Python regex filter."""
        mdfind = shutil.which("mdfind")
        if not mdfind:
            return {"error": "mdfind not found (macOS Spotlight only); use search_text instead"}

        query = (args.get("query") or "").strip()
        file_type = (args.get("ext") or args.get("file_type") or "").strip()
        name_only = bool(args.get("name_only", False))
        modified_days = args.get("days") if args.get("days") is not None else args.get("modified_days")
        regex_str = (args.get("regex") or "").strip()
        case_sensitive = bool(args.get("case_sensitive", False))

        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, 0 if case_sensitive else re.I)
            except re.error as exc:
                return {"error": f"Invalid regex syntax: {exc}"}

        if not query and not file_type and modified_days is None and not regex_str:
            return {"error": "Provide at least one of query, regex, ext/file_type, or days/modified_days"}

        raw_scope = (args.get("scope") or args.get("path") or "").strip()
        if raw_scope in ("all", "/", "全盘"):
            scope_dir = None
        elif raw_scope:
            scope_dir = self.context.workspace._resolve(raw_scope, must_exist=True)
            if not os.path.isdir(scope_dir):
                return {"error": f"Not a directory: {raw_scope}"}
        else:
            scope_dir = os.path.realpath(os.path.expanduser("~"))

        try:
            max_results = max(1, min(100, int(args.get("limit") or args.get("max_results") or 30)))
        except (TypeError, ValueError):
            max_results = 30

        clauses = []
        if query:
            esc = self._mdfind_escape(query)
            if name_only:
                clauses.append(f'kMDItemFSName == "*{esc}*"cd')
            else:
                clauses.append(f'(kMDItemFSName == "*{esc}*"cd || kMDItemTextContent == "*{esc}*"cd)')

        exts = [
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        ]
        if exts:
            ext_clauses = [f'kMDItemFSName == "*.{self._mdfind_escape(e)}"cd' for e in exts]
            clauses.append("(" + " || ".join(ext_clauses) + ")")

        if modified_days is not None:
            try:
                days = max(0, int(modified_days))
                clauses.append(f"kMDItemFSContentChangeDate >= $time.today(-{days})")
            except (TypeError, ValueError):
                return {"error": "days / modified_days must be a non-negative integer"}

        if not clauses:
            clauses.append('kMDItemFSName == "*"')

        expr = " && ".join(clauses)
        cmd = [mdfind]
        if scope_dir:
            cmd += ["-onlyin", scope_dir]
        cmd.append(expr)

        try:
            proc = subprocess.run(cmd, timeout=20, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return {"error": "Spotlight search timed out; narrow the scope or add a keyword"}
        if proc.returncode != 0 and not proc.stdout:
            return {"error": f"Spotlight search failed: {(proc.stderr or '').strip()[:200]}"}

        noise_markers = (
            "/.Trash/", "/Library/", "/node_modules/", "/.git/",
            "/__pycache__/", "/.cache/", "/.venv/", "/.npm/",
        )
        hits = []
        for line in proc.stdout.splitlines():
            p = line.strip()
            if not p or any(mk in p for mk in noise_markers):
                continue
            if compiled_rx is not None and not compiled_rx.search(os.path.basename(p)):
                continue
            try:
                real_p = os.path.realpath(p)
                st = os.stat(real_p)
                if not os.path.isfile(real_p):
                    continue
                hits.append((st.st_mtime, st.st_size, real_p))
            except OSError:
                continue

        hits.sort(key=lambda x: x[0], reverse=True)
        matches = [
            {
                "path": self.context.workspace._display(p),
                "size": sz,
                "modified": _dt.datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M"),
            }
            for mt, sz, p in hits[:max_results]
        ]
        res = {
            "ok": True,
            "engine": "spotlight",
            "query": query,
            "scope": self.context.workspace._display(scope_dir) if scope_dir else "/",
            "matches": matches,
            "total": len(hits),
            "truncated": len(hits) > max_results,
        }
        if regex_str:
            res["regex"] = regex_str
        return res

    def _tool_regex_replace(self, args):
        """Safe batch regex replace: content replacement (encoding-preserving) or directory batch rename."""
        pattern = args.get("pattern")
        replacement = args.get("replacement")
        if not isinstance(pattern, str) or not pattern:
            return {"error": "pattern cannot be empty"}
        if not isinstance(replacement, str):
            return {"error": "replacement must be a string"}

        mode = (args.get("mode") or "content").strip().lower()
        if mode not in ("content", "rename"):
            return {"error": "mode must be 'content' or 'rename'"}
        raw_glob = args.get("file_glob")
        if raw_glob is not None and not isinstance(raw_glob, str):
            return {"error": "file_glob must be a string"}
        file_glob = (raw_glob or "").strip()
        if mode == "rename" and file_glob:
            return {"error": "file_glob is supported only in content mode"}

        case_sensitive = bool(args.get("case_sensitive", True if mode == "content" else False))
        dry_run = bool(args.get("dry_run", False))
        flags = 0 if case_sensitive else re.I
        if mode == "content":
            flags |= re.MULTILINE
        try:
            rx = re.compile(pattern, flags)
        except re.error as exc:
            return {"error": f"Invalid regex syntax: {exc}"}

        target = self.context.workspace._resolve(args.get("path") or ".", must_exist=True, write=True)

        if mode == "rename":
            if not os.path.isdir(target):
                return {"error": f"rename mode requires a directory path: {args.get('path')}"}
            try:
                entries = sorted(os.listdir(target))
            except OSError as exc:
                return {"error": f"Failed to list directory: {exc}"}

            planned = []
            seen_dst = set()
            for name in entries:
                if name.startswith("."):
                    continue
                src_p = os.path.join(target, name)
                if os.path.islink(src_p):
                    continue
                try:
                    new_name, count = rx.subn(replacement, name)
                except re.error as exc:
                    return {"error": f"Invalid replacement template: {exc}"}
                if count == 0 or new_name == name:
                    continue
                if not new_name or "/" in new_name or new_name in (".", "..") or new_name.startswith("."):
                    return {"error": f"Generated invalid filename: {name} -> {new_name!r}"}
                dst_p = os.path.join(target, new_name)
                if dst_p in seen_dst:
                    return {"error": f"Batch rename collision: multiple files would become {new_name}"}
                seen_dst.add(dst_p)
                planned.append((src_p, dst_p, name, new_name))

            if not planned:
                return {"ok": True, "changed": 0, "action": "No files matched the regex for renaming"}

            src_set = {s for s, _, _, _ in planned}
            for _, dst_p, old_n, new_n in planned:
                if os.path.exists(dst_p) and dst_p not in src_set:
                    return {"error": f"Target already exists; aborted to avoid overwrite: {old_n} -> {new_n}"}

            preview = [f"{old_n} -> {new_n}" for _, _, old_n, new_n in planned]
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "changed": len(planned),
                    "preview": preview[:50],
                }
            steps = [f"Batch regex rename {len(planned)} item(s) in {self.context.workspace._display(target)}:"] + [
                f"  {line}" for line in preview[:20]
            ]
            if len(preview) > 20:
                steps.append(f"  ... ({len(preview) - 20} more)")
            if cancelled := self.context.workspace._confirm_or_cancel("regex_replace", args, steps):
                return cancelled

            temp_moves = []
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
            for idx, (src_p, dst_p, _, _) in enumerate(planned):
                tmp_p = os.path.join(target, f".mac-agent-ren-{stamp}-{idx}")
                os.rename(src_p, tmp_p)
                temp_moves.append((tmp_p, dst_p))
            for tmp_p, dst_p in temp_moves:
                os.rename(tmp_p, dst_p)

            result = {
                "ok": True,
                "mode": "rename",
                "changed": len(planned),
                "renamed": preview[:50],
                "action": f"Batch renamed {len(planned)} item(s)",
            }
            undo = {"type": "batch_rename", "pairs": [[src, dst] for src, dst, _, _ in planned]}
            return self.context.workspace._audit("regex_replace", args, result, True, undo=undo)

        # mode == "content"
        file_type = (args.get("file_type") or "").strip()
        exts = {
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        }
        candidates = []
        if os.path.isfile(target):
            name = os.path.basename(target)
            rel = self.context.workspace._display(target)
            if not file_glob or _matches_file_glob(name, rel, file_glob):
                candidates = [target]
        elif os.path.isdir(target):
            for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _EXCLUDE_SET]
                for name in sorted(filenames):
                    fpath = os.path.join(dirpath, name)
                    if name.startswith(".") or os.path.islink(fpath):
                        continue
                    ext = os.path.splitext(name)[1].lstrip(".").lower()
                    if (exts and ext not in exts) or (not exts and not file_glob and ext not in TEXT_EXTS):
                        continue
                    relative = os.path.relpath(fpath, target)
                    if file_glob and not _matches_file_glob(name, relative, file_glob):
                        continue
                    candidates.append(fpath)
                    if len(candidates) >= 200:
                        break
                if len(candidates) >= 200:
                    break

        edits = []
        skipped_encoding = []
        total_subs = 0
        for fpath in candidates:
            try:
                if os.path.getsize(fpath) > MAX_READ_BYTES:
                    continue
                with open(fpath, "rb") as fh:
                    raw = fh.read()
                text, enc = _decode_text_preserving_encoding(raw)
                if text is None:
                    skipped_encoding.append(self.context.workspace._display(fpath))
                    continue
            except OSError:
                continue
            try:
                new_text, count = rx.subn(replacement, text)
            except re.error as exc:
                return {"error": f"Invalid replacement template: {exc}"}
            if count > 0 and new_text != text:
                if len(new_text) > MAX_WRITE_CHARS:
                    return {"error": f"Replaced content exceeds length limit: {self.context.workspace._display(fpath)}"}
                try:
                    encoded_new = new_text.encode(enc)
                except UnicodeEncodeError:
                    return {"error": f"Replacement cannot be losslessly encoded in original {enc}: {self.context.workspace._display(fpath)}"}
                edits.append((fpath, encoded_new, enc, count))
                total_subs += count

        if not edits:
            out = {"ok": True, "files_changed": 0, "replacements": 0, "action": "No matching text content found"}
            if skipped_encoding:
                out["skipped_unknown_encoding"] = skipped_encoding[:20]
            return out

        summary = [f"{self.context.workspace._display(fp)} ({cnt} hit(s), {enc})" for fp, _, enc, cnt in edits]
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "files_changed": len(edits),
                "replacements": total_subs,
                "preview": summary[:30],
            }

        steps = [
            f"Regex replace {pattern!r} -> {replacement!r} ({len(edits)} file(s), {total_subs} hit(s); backed up for /undo):"
        ] + [f"  {s}" for s in summary[:15]]
        if len(summary) > 15:
            steps.append(f"  ... ({len(summary) - 15} more file(s))")
        if cancelled := self.context.workspace._confirm_or_cancel("regex_replace", args, steps):
            return cancelled

        backups = []
        for fpath, encoded_new, _enc, _cnt in edits:
            bpath = self.context.workspace._backup_file_for_undo(fpath)
            if bpath:
                backups.append({"path": fpath, "backup": bpath})
            with open(fpath, "wb") as fh:
                fh.write(encoded_new)

        result = {
            "ok": True,
            "mode": "content",
            "files_changed": len(edits),
            "replacements": total_subs,
            "files": summary[:30],
            "action": f"Replaced {total_subs} occurrence(s) across {len(edits)} file(s)",
        }
        if skipped_encoding:
            result["skipped_unknown_encoding"] = skipped_encoding[:20]
        undo = {"type": "regex_content", "backups": backups} if backups else None
        return self.context.workspace._audit("regex_replace", args, result, True, undo=undo)

    def _tool_create_archive(self, args):
        files = args.get("files") or args.get("sources") or []
        if not isinstance(files, list) or not files:
            return {"error": "files must be a non-empty list of paths"}
        output = self.context.workspace._resolve(args.get("output") or args.get("dst") or "", write=True)
        if not output.lower().endswith(".zip"):
            return {"error": "Only .zip archives are supported"}
        srcs = [self.context.workspace._resolve(path, must_exist=True) for path in files]
        prompt = f"Create zip archive from {len(srcs)} item(s) -> {self.context.workspace._display(output)}"
        if cancelled := self.context.workspace._confirm_or_cancel("create_archive", args, prompt):
            return cancelled
        os.makedirs(os.path.dirname(output) or self.context.runtime.root, exist_ok=True)
        out_real = os.path.realpath(output)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
            for src in srcs:
                base = os.path.basename(src.rstrip(os.sep))
                if os.path.isdir(src):
                    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
                        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
                        for name in filenames:
                            if name.startswith("."):
                                continue
                            full = os.path.join(dirpath, name)
                            if os.path.islink(full) or os.path.realpath(full) == out_real:
                                continue
                            zf.write(full, os.path.join(base, os.path.relpath(full, src)))
                elif not os.path.islink(src) and os.path.realpath(src) != out_real:
                    zf.write(src, base)
        result = {"ok": True, "action": f"Created archive -> {self.context.workspace._display(output)}"}
        return self.context.workspace._audit("create_archive", args, result, True)

    def _tool_extract_archive(self, args):
        archive = self.context.workspace._resolve(args.get("archive") or args.get("src") or "", must_exist=True)
        if not archive.lower().endswith(".zip"):
            return {"error": "Only .zip archives are supported"}
        dest = self.context.workspace._resolve(args.get("dest") or args.get("dst") or "", write=True)
        prompt = f"Extract {self.context.workspace._display(archive)} -> {self.context.workspace._display(dest)}"
        if cancelled := self.context.workspace._confirm_or_cancel("extract_archive", args, prompt):
            return cancelled
        os.makedirs(dest, exist_ok=True)
        try:
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    target = os.path.realpath(os.path.join(dest, info.filename))
                    if target != dest and not target.startswith(dest + os.sep):
                        return {"error": f"Archive contains unsafe path traversal entry; aborted: {info.filename}"}
                zf.extractall(dest)
        except zipfile.BadZipFile:
            return {"error": "Not a valid zip archive"}
        result = {"ok": True, "action": f"Extracted archive to {self.context.workspace._display(dest)}"}
        return self.context.workspace._audit("extract_archive", args, result, True)

    def _tool_backup(self, args):
        src = self.context.workspace._resolve(args.get("src", ""), must_exist=True)
        if not os.path.isdir(src):
            return {"error": "backup_folder only supports directories"}
        dst_dir = self.context.workspace._resolve(args.get("dst_dir") or args.get("dst") or "", write=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        name = os.path.basename(src.rstrip(os.sep)) or "backup"
        dest = os.path.join(dst_dir, f"{name}-{stamp}")
        prompt = f"Back up {self.context.workspace._display(src)} -> {self.context.workspace._display(dest)}"
        if cancelled := self.context.workspace._confirm_or_cancel("backup_folder", args, prompt):
            return cancelled
        self._copy_tree(src, dest)
        result = {"ok": True, "action": f"Backed up to {self.context.workspace._display(dest)}"}
        return self.context.workspace._audit("backup_folder", args, result, True)

    @classmethod
    def _copy_tree(cls, src, dst):
        """Copy a directory tree while skipping hidden files and symlinks."""
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if name.startswith("."):
                continue
            s = os.path.join(src, name)
            d = os.path.join(dst, name)
            if os.path.islink(s):
                continue
            if os.path.isdir(s):
                cls._copy_tree(s, d)
            else:
                shutil.copy2(s, d)
