"""Local filesystem, search, archive, and backup tools."""

import datetime as _dt
import json
import os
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
        if ext not in TEXT_EXTS:
            allow_no_ext = False
            if ext == "" and os.path.getsize(real) <= MAX_NO_EXT_BYTES:
                with open(real, "rb") as fh:
                    allow_no_ext = b"\x00" not in fh.read(8192)
            if not allow_no_ext:
                if ext == "pdf":
                    return {"error": "read_file 不能读取 PDF，请改用 read_pdf 工具"}
                if ext in ("docx", "doc"):
                    return {"error": "read_file 不能读取 Word 文件，请改用 read_word 工具"}
                if ext == "rtf":
                    return {"error": "read_file 不能读取 RTF 文件，请改用 read_rtf 工具"}
                if ext in ("pptx", "ppt"):
                    return {"error": "read_file 不能读取 PPT 课件，请改用 read_slides 工具"}
                if ext == "xlsx":
                    return {"error": "read_file 不能读取 Excel 表格，请改用 read_excel 工具"}
                if ext in ("png", "jpg", "jpeg", "heic", "tiff", "tif", "bmp", "webp"):
                    return {"error": "read_file 不能读取图片，如需识别图中文字请改用 ocr_image 工具"}
                return {"error": f"不支持读取 .{ext} 文件（如确为文本，可换用 read_file 读取无扩展名或常见文本格式）"}
        size = os.path.getsize(real)
        if size > MAX_READ_BYTES:
            return {"error": f"文件超过 {MAX_READ_BYTES // 1024} KB 限制：{path}"}
        with open(real, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(MAX_READ_CHARS + 1)
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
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
        if not self._ask([f"写入文件 {rel}（{len(content)} 字符）"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)
        result = {"ok": True, "action": f"已写入 {rel}"}
        self._audit("write_file", args, result, True)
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
        self._audit("move_file", args, result, True)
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
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"复制 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
        result = {"ok": True, "action": f"已复制 {rel_src} → {rel_dst}"}
        self._audit("copy_file", args, result, True)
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
        self._audit("delete_file", args, result, True)
        return result

    @staticmethod
    def _find_by_filename(root, query, exts, limit=30):
        """使用 os.scandir 高速按文件名匹配（适合找本地脚本/文件）。"""
        needle = query.casefold()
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
                    if needle in name.casefold():
                        hits.append(entry.path)
                        if len(hits) >= limit:
                            break
        return hits

    def _search_content(self, path, query, exts):
        rg = shutil.which("rg")
        if rg:
            cmd = [rg, "-F", "-l", "-i", "--no-messages", "--max-filesize", "2M"]
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["-g", f"!{d}"]
            for e in exts:
                cmd += ["-g", f"*.{e}"]
            cmd += ["-g", "!.*", "--", query, path]
        else:
            cmd = ["grep", "-F", "-rIl", "-i"]
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["--exclude-dir", d]
            for e in exts:
                cmd += ["--include", f"*.{e}"]
            cmd += ["--exclude", ".*", "--", query, path]
        proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
        return [line for line in proc.stdout.splitlines() if line]

    def _tool_search(self, args):
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "query 不能为空"}
        path = self._resolve(args.get("path") or ".", must_exist=True)
        if not os.path.isdir(path):
            return {"error": f"不是目录：{path}"}
        try:
            max_results = max(1, int(args.get("max_results") or 30))
        except (TypeError, ValueError):
            max_results = 30
        file_type = (args.get("file_type") or "").strip()
        exts = [
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        ]
        fallback_web = bool(args.get("fallback_web", True))
        open_first = bool(args.get("open_first", False))

        # 并行执行「文件名检索」与「全文内容检索」，优先展示文件名命中的脚本/文件
        try:
            with ThreadPoolExecutor(max_workers=2) as ex:
                fut_name = ex.submit(self._find_by_filename, path, query, exts, max_results)
                fut_content = ex.submit(self._search_content, path, query, exts)
                name_hits = fut_name.result()
                content_hits = fut_content.result()
        except subprocess.TimeoutExpired:
            return {"error": "搜索超时（目录可能过大）"}

        merged = list(dict.fromkeys(name_hits + content_hits))
        matches = [self._display(f) for f in merged[:max_results]]
        result = {
            "query": query,
            "path": self._display(path),
            "local_found": len(merged) > 0,
            "matches": matches,
            "total": len(merged),
            "truncated": len(merged) > max_results,
        }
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
        """基于 macOS 原生 Spotlight (mdfind) 的毫秒级文件名/内容/扩展名/修改时间检索。"""
        mdfind = shutil.which("mdfind")
        if not mdfind:
            return {"error": "系统缺少 mdfind（仅支持 macOS Spotlight），请改用 search_text"}

        query = (args.get("query") or "").strip()
        file_type = (args.get("file_type") or "").strip()
        name_only = bool(args.get("name_only", False))
        modified_days = args.get("modified_days")
        if not query and not file_type and modified_days is None:
            return {"error": "至少需要提供 query、file_type 或 modified_days 之一"}

        raw_scope = (args.get("path") or "").strip()
        if raw_scope in ("all", "/", "全盘"):
            scope_dir = None
        elif raw_scope:
            scope_dir = self._resolve(raw_scope, must_exist=True)
            if not os.path.isdir(scope_dir):
                return {"error": f"不是目录：{raw_scope}"}
        else:
            scope_dir = os.path.realpath(os.path.expanduser("~"))

        try:
            max_results = max(1, min(100, int(args.get("max_results") or 30)))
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
        return {
            "ok": True,
            "engine": "spotlight",
            "query": query,
            "scope": self._display(scope_dir) if scope_dir else "/",
            "matches": matches,
            "total": len(hits),
            "truncated": len(hits) > max_results,
        }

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
