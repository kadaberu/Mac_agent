"""Local filesystem, search, archive, and backup tools."""

import datetime as _dt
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
        target = self._resolve(path, must_exist=True)
        if not os.path.isdir(target):
            return {"error": f"不是目录：{path}"}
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
                            dirs.append(self._display(entry.path))
                            sub_dirs.append(entry.path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                ext = os.path.splitext(name)[1].lstrip(".").lower()
                files.append({
                    "path": self._display(entry.path),
                    "size": size,
                    "readable": ext in TEXT_EXTS and size <= MAX_READ_BYTES,
                })
                if len(files) >= MAX_FILES:
                    truncated = True
                    break
            for d in reversed(sub_dirs):
                stack.append(d)
        result = {
            "root": self._display(self.root),
            "dirs": dirs,
            "files": files,
            "truncated": truncated,
        }
        if len(json.dumps(result, ensure_ascii=False)) > MAX_SCAN_CHARS:
            result["files"] = result["files"][:50]
            result["dirs"] = result["dirs"][:50]
            result["truncated"] = True
            result["note"] = "清单过大，已截断"
        return result

    def _tool_read(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts=TEXT_EXTS | {""})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        if os.path.islink(real):
            return {"error": f"不支持符号链接文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        base_low = os.path.basename(real).lower()
        if ext not in TEXT_EXTS and base_low not in _SENSITIVE_SAFE_ENV_NAMES and not base_low.startswith(".env."):
            allow_no_ext = False
            if ext == "" and os.path.getsize(real) <= MAX_NO_EXT_BYTES:
                with open(real, "rb") as fh:
                    allow_no_ext = b"\x00" not in fh.read(8192)
            if not allow_no_ext:
                if ext in ("pdf", "docx", "doc", "rtf", "pptx", "ppt", "xlsx"):
                    return {"error": f"read_file 不能读取 .{ext} 文档，请改用 read_document 工具"}
                if ext in ("png", "jpg", "jpeg", "heic", "tiff", "tif", "bmp", "webp"):
                    return {"error": "read_file 不能读取图片，如需识别图中文字请改用 ocr_image 工具"}
                return {"error": f"不支持读取 .{ext} 文件（纯文本请用 read_file，文档请用 read_document）"}
        size = os.path.getsize(real)
        if size > MAX_READ_BYTES:
            return {"error": f"文件超过 {MAX_READ_BYTES // 1024} KB 限制：{path}"}
        disp = self._display(real)
        is_sensitive = _is_sensitive_path(real)
        if is_sensitive:
            backend_label = f"{getattr(self, 'profile_name', 'local')} / {getattr(self, 'model', '')}".strip(" /")
            if not self._ask([f"读取敏感凭证/密钥文件 {disp}（内容将发送至当前模型：{backend_label}）"]):
                res = {"error": "用户取消读取敏感文件", "cancelled": True}
                self._audit("read_file", {"path": disp, "sensitive": True}, res, False)
                return res
            self._audit("read_file", {"path": disp, "sensitive": True}, {"ok": True, "sensitive": True}, True)
            self._turn_read_sensitive = True
        with open(real, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(MAX_READ_CHARS + 1)
        self._turn_read_local = True
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": disp,
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _tool_write(self, args):
        path = args.get("path", "")
        content = args.get("content", "")
        if not isinstance(content, str):
            return {"error": "content 必须是文本"}
        if len(content) > MAX_WRITE_CHARS:
            return {"error": f"内容超过 {MAX_WRITE_CHARS} 字符限制"}
        dst = self._resolve(path, write=True)
        rel = self._display(dst)
        existed = os.path.isfile(dst)
        prompt_desc = f"覆盖写入文件 {rel}（{len(content)} 字符，旧版本将自动备份支持 /undo）" if existed else f"写入新文件 {rel}（{len(content)} 字符）"
        if not self._ask([prompt_desc]):
            res = {"error": "用户取消", "cancelled": True}
            self._audit("write_file", {"path": rel}, res, False)
            return res
        backup_path = self._backup_file_for_undo(dst) if existed else None
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)
        result = {"ok": True, "action": f"已写入 {rel}"}
        undo_meta = (
            {"type": "write_file", "path": dst, "existed": True, "backup": backup_path}
            if existed and backup_path
            else {"type": "write_file", "path": dst, "existed": False}
        )
        self._audit("write_file", {"path": rel, "chars": len(content)}, result, True, undo=undo_meta)
        return result

    def _tool_move(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True, write=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.basename(src))
        if os.path.realpath(src) == os.path.realpath(dst):
            return {"error": "源和目标相同"}
        if os.path.isdir(src) and os.path.realpath(dst).startswith(os.path.realpath(src) + os.sep):
            return {"error": "不能将目录移动到其自身子目录中"}
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"移动 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        shutil.move(src, dst)
        result = {"ok": True, "action": f"已移动 {rel_src} → {rel_dst}"}
        self._audit("move_file", args, result, True, undo={"type": "move", "from": src, "to": dst})
        return result

    def _tool_copy(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True, write=False)
        dst = self._resolve(args.get("dst", ""), write=True)
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.basename(src))
        if os.path.realpath(src) == os.path.realpath(dst):
            return {"error": "源和目标相同"}
        if os.path.isdir(src) and os.path.realpath(dst).startswith(os.path.realpath(src) + os.sep):
            return {"error": "不能将目录复制到其自身子目录中"}
        if os.path.exists(dst):
            return {"error": f"目标已存在，为避免覆盖已中止：{self._display(dst)}（请先删除或指定新路径）"}
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"复制 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=False)
        else:
            shutil.copy2(src, dst)
        result = {"ok": True, "action": f"已复制 {rel_src} → {rel_dst}"}
        self._audit("copy_file", args, result, True, undo={"type": "copy", "dst": dst})
        return result

    def _tool_delete(self, args):
        real = self._resolve(args.get("path", ""), must_exist=True, write=True)
        rel = self._display(real)
        if real in self.allowed_roots:
            return {"error": f"不能删除目录本身：{rel}"}
        if not self._ask([f"删除 {rel}（移入废纸篓，可恢复）"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(self.trash_dir, exist_ok=True)
        base = os.path.basename(real)
        trash_path = os.path.join(self.trash_dir, base)
        if os.path.exists(trash_path):
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S")
            trash_path = os.path.join(self.trash_dir, f"{base}.{stamp}")
        shutil.move(real, trash_path)
        result = {"ok": True, "action": f"已删除 {rel}，移入废纸篓"}
        self._audit("delete_file", args, result, True, undo={"type": "delete", "original": real, "trash": trash_path})
        return result

    @staticmethod
    def _find_by_filename(root, query, exts, limit=30, regex=False, case_sensitive=False, compiled_rx=None):
        """使用 os.scandir 高速按文件名匹配（支持子串与正则表达式）。"""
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
        """纯 Python 正则全文检索（兼容 \\d/\\s/\\w/前瞻后顾等完整正则，不依赖 rg 或受限的 BSD grep）。"""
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
                # rg 返回 2 表示使用了 PCRE 高级语法（如前瞻/反向引用），无缝回退纯 Python re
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
            return {"error": "query 不能为空"}
        path = self._resolve(args.get("path") or ".", must_exist=True)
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
                return {"error": f"正则表达式语法错误：{exc}"}

        # 单文件搜索支持：用户或模型直接传 path="verify_apple.py" 时直接按行检索该文件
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
                return {"error": f"读取文件失败：{exc}"}
            disp = self._display(path)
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
                result["lines"] = [f"{disp}:{lno}: {txt}" for _, lno, txt in line_hits]
            return result

        if not os.path.isdir(path):
            return {"error": f"路径既不是文件也不是目录：{path}"}
        # 正则模式默认不把原始正则串拿去联网搜索（除非显式传 web_fallback/fallback_web=true）
        default_fallback = not use_regex
        fb_raw = args.get("web_fallback") if "web_fallback" in args else args.get("fallback_web", default_fallback)
        fallback_web = bool(fb_raw)
        open_first = bool(args.get("open_first", False))

        # 并行执行「文件名检索」与「全文内容检索」，优先展示文件名命中的脚本/文件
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
            return {"error": "搜索超时（目录可能过大）"}

        merged = list(dict.fromkeys(name_hits + content_hits))
        matches = [self._display(f) for f in merged[:max_results]]
        result = {
            "query": query,
            "regex": use_regex,
            "path": self._display(path),
            "local_found": len(merged) > 0,
            "matches": matches,
            "total": len(merged),
            "truncated": len(merged) > max_results,
        }
        if show_lines and line_hits:
            result["lines"] = [
                f"{self._display(fp)}:{lno}: {txt}"
                for fp, lno, txt in line_hits[: max_results * 2]
            ]
        # 本地未检索到脚本/文件时，自动联网检索相关结果（并在需要时打开首条结果）
        if not merged and fallback_web and hasattr(self, "_tool_search_web"):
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
                result["note"] = "本地未找到匹配文件或脚本，已自动联网检索并返回相关结果"
        return result

    @staticmethod
    def _mdfind_escape(text):
        return (text or "").replace("\\", "\\\\").replace('"', '\\"')

    def _tool_spotlight_search(self, args):
        """基于 macOS 原生 Spotlight (mdfind) 的毫秒级检索，支持关键词/扩展名/修改天数及可选 Python 正则过滤。"""
        mdfind = shutil.which("mdfind")
        if not mdfind:
            return {"error": "系统缺少 mdfind（仅支持 macOS Spotlight），请改用 search_text"}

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
                return {"error": f"正则表达式语法错误：{exc}"}

        if not query and not file_type and modified_days is None and not regex_str:
            return {"error": "至少需要提供 query、regex、ext/file_type 或 days/modified_days 之一"}

        raw_scope = (args.get("scope") or args.get("path") or "").strip()
        if raw_scope in ("all", "/", "全盘"):
            scope_dir = None
        elif raw_scope:
            scope_dir = self._resolve(raw_scope, must_exist=True)
            if not os.path.isdir(scope_dir):
                return {"error": f"不是目录：{raw_scope}"}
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
                return {"error": "modified_days 必须是非负整数"}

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
            return {"error": "Spotlight 检索超时，请缩小检索目录或补充关键词"}
        if proc.returncode != 0 and not proc.stdout:
            return {"error": f"Spotlight 检索失败：{(proc.stderr or '').strip()[:200]}"}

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
                "path": self._display(p),
                "size": sz,
                "modified": _dt.datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M"),
            }
            for mt, sz, p in hits[:max_results]
        ]
        res = {
            "ok": True,
            "engine": "spotlight",
            "query": query,
            "scope": self._display(scope_dir) if scope_dir else "/",
            "matches": matches,
            "total": len(hits),
            "truncated": len(hits) > max_results,
        }
        if regex_str:
            res["regex"] = regex_str
        return res

    def _tool_regex_replace(self, args):
        """安全的正则表达式批量替换工具：支持文本内容替换（mode='content'）或目录文件批量重命名（mode='rename'）。"""
        pattern = args.get("pattern")
        replacement = args.get("replacement")
        if not isinstance(pattern, str) or not pattern:
            return {"error": "pattern 不能为空"}
        if not isinstance(replacement, str):
            return {"error": "replacement 必须是字符串"}

        mode = (args.get("mode") or "content").strip().lower()
        if mode not in ("content", "rename"):
            return {"error": "mode 仅支持 'content'（文本替换）或 'rename'（文件批量重命名）"}

        case_sensitive = bool(args.get("case_sensitive", True if mode == "content" else False))
        dry_run = bool(args.get("dry_run", False))
        flags = 0 if case_sensitive else re.I
        if mode == "content":
            flags |= re.MULTILINE
        try:
            rx = re.compile(pattern, flags)
        except re.error as exc:
            return {"error": f"正则表达式语法错误：{exc}"}

        target = self._resolve(args.get("path") or ".", must_exist=True, write=True)

        if mode == "rename":
            if not os.path.isdir(target):
                return {"error": f"rename 模式需要指定目录路径：{args.get('path')}"}
            try:
                entries = sorted(os.listdir(target))
            except OSError as exc:
                return {"error": f"无法读取目录：{exc}"}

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
                    return {"error": f"替换模板语法错误：{exc}"}
                if count == 0 or new_name == name:
                    continue
                if not new_name or "/" in new_name or new_name in (".", "..") or new_name.startswith("."):
                    return {"error": f"生成了非法文件名：{name} → {new_name!r}"}
                dst_p = os.path.join(target, new_name)
                if dst_p in seen_dst:
                    return {"error": f"批量重命名存在重名冲突：多个文件都将变为 {new_name}"}
                seen_dst.add(dst_p)
                planned.append((src_p, dst_p, name, new_name))

            if not planned:
                return {"ok": True, "changed": 0, "action": "没有匹配该正则的文件需要重命名"}

            src_set = {s for s, _, _, _ in planned}
            for _, dst_p, old_n, new_n in planned:
                if os.path.exists(dst_p) and dst_p not in src_set:
                    return {"error": f"目标文件已存在，已中止避免覆盖：{old_n} → {new_n}"}

            preview = [f"{old_n} → {new_n}" for _, _, old_n, new_n in planned]
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "changed": len(planned),
                    "preview": preview[:50],
                }
            steps = [f"正则批量重命名 {self._display(target)} 中 {len(planned)} 项："] + [
                f"  {line}" for line in preview[:20]
            ]
            if len(preview) > 20:
                steps.append(f"  ...（另 {len(preview) - 20} 项）")
            if not self._ask(steps):
                return {"error": "用户取消", "cancelled": True}

            # 两阶段重命名避免 A→B、B→A 这类循环碰撞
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
                "action": f"已按正则批量重命名 {len(planned)} 项",
            }
            undo_pairs = [[src_p, dst_p] for src_p, dst_p, _, _ in planned]
            self._audit("regex_replace", args, result, True, undo={"type": "batch_rename", "pairs": undo_pairs})
            return result

        # mode == "content"
        file_type = (args.get("file_type") or "").strip()
        exts = {
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        }
        candidates = []
        if os.path.isfile(target):
            candidates.append(target)
        elif os.path.isdir(target):
            for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in _EXCLUDE_SET]
                for fname in sorted(filenames):
                    if fname.startswith("."):
                        continue
                    ext = os.path.splitext(fname)[1].lstrip(".").lower()
                    if exts and ext not in exts:
                        continue
                    if not exts and ext not in TEXT_EXTS:
                        continue
                    full = os.path.join(dirpath, fname)
                    if not os.path.islink(full):
                        candidates.append(full)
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
                    skipped_encoding.append(self._display(fpath))
                    continue
            except OSError:
                continue
            try:
                new_text, count = rx.subn(replacement, text)
            except re.error as exc:
                return {"error": f"替换模板语法错误：{exc}"}
            if count > 0 and new_text != text:
                if len(new_text) > MAX_WRITE_CHARS:
                    return {"error": f"替换后文件超过长度限制：{self._display(fpath)}"}
                try:
                    encoded_new = new_text.encode(enc)
                except UnicodeEncodeError:
                    return {"error": f"替换文本无法用原编码 {enc} 无损保存：{self._display(fpath)}（已中止避免损坏编码）"}
                edits.append((fpath, encoded_new, enc, count))
                total_subs += count

        if not edits:
            out = {"ok": True, "files_changed": 0, "replacements": 0, "action": "未找到匹配的文本内容"}
            if skipped_encoding:
                out["skipped_unknown_encoding"] = skipped_encoding[:20]
            return out

        summary = [f"{self._display(fp)}（{cnt} 处，{enc}）" for fp, _, enc, cnt in edits]
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "files_changed": len(edits),
                "replacements": total_subs,
                "preview": summary[:30],
            }

        steps = [
            f"正则替换 {pattern!r} → {replacement!r}（共 {len(edits)} 个文件，{total_subs} 处，已自动备份支持 /undo）："
        ] + [f"  {s}" for s in summary[:15]]
        if len(summary) > 15:
            steps.append(f"  ...（另 {len(summary) - 15} 个文件）")
        if not self._ask(steps):
            return {"error": "用户取消", "cancelled": True}

        backups = []
        for fpath, encoded_new, _enc, _cnt in edits:
            bpath = self._backup_file_for_undo(fpath)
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
            "action": f"已完成正则替换：{len(edits)} 个文件共 {total_subs} 处",
        }
        if skipped_encoding:
            result["skipped_unknown_encoding"] = skipped_encoding[:20]
        self._audit(
            "regex_replace", args, result, True,
            undo={"type": "regex_content", "backups": backups} if backups else None,
        )
        return result

    def _tool_create_archive(self, args):
        files = args.get("files") or []
        if not isinstance(files, list) or not files:
            return {"error": "files 必须是文件/文件夹路径列表"}
        output = self._resolve(args.get("output", ""), write=True)
        if not output.lower().endswith(".zip"):
            return {"error": "目前只支持 .zip 格式"}
        srcs = []
        for f in files:
            real = self._resolve(f, must_exist=True)
            if os.path.exists(real):
                srcs.append(real)
        if not srcs:
            return {"error": "没有找到要打包的文件"}
        if not self._ask([f"打包 {len(srcs)} 个文件/文件夹 → {self._display(output)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(output) or self.root, exist_ok=True)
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
        result = {"ok": True, "action": f"已打包 → {self._display(output)}"}
        self._audit("create_archive", args, result, True)
        return result

    def _tool_extract_archive(self, args):
        archive = self._resolve(args.get("archive", ""), must_exist=True)
        if not archive.lower().endswith(".zip"):
            return {"error": "目前只支持解压 .zip 格式"}
        dest = self._resolve(args.get("dest", ""), write=True)
        if not self._ask([f"解压 {self._display(archive)} → {self._display(dest)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(dest, exist_ok=True)
        try:
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    target = os.path.realpath(os.path.join(dest, info.filename))
                    if target != dest and not target.startswith(dest + os.sep):
                        return {"error": f"压缩包内含非法路径，已中止：{info.filename}"}
                zf.extractall(dest)
        except zipfile.BadZipFile:
            return {"error": "不是有效的 zip 文件"}
        result = {"ok": True, "action": f"已解压到 {self._display(dest)}"}
        self._audit("extract_archive", args, result, True)
        return result

    def _tool_backup(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        if not os.path.isdir(src):
            return {"error": "只能备份文件夹"}
        dst_dir = self._resolve(args.get("dst_dir", ""), write=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        name = os.path.basename(src.rstrip(os.sep)) or "backup"
        dest = os.path.join(dst_dir, f"{name}-{stamp}")
        if not self._ask([f"备份 {self._display(src)} → {self._display(dest)}"]):
            return {"error": "用户取消", "cancelled": True}
        self._copy_tree(src, dest)
        result = {"ok": True, "action": f"已备份到 {self._display(dest)}"}
        self._audit("backup_folder", args, result, True)
        return result

    @classmethod
    def _copy_tree(cls, src, dst):
        """复制目录树：跳过隐藏文件、符号链接。"""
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
