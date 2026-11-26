"""Document extraction (PDF / Word / RTF), format conversion, and macOS image processing."""

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from ..config import CONVERT_EXTS, MAX_CONVERT_BYTES, MAX_READ_CHARS


class DocumentToolsMixin:
    def _extract_soffice_txt(self, path, timeout=120):
        """用 LibreOffice 把 .doc 等格式转成 txt 并读取文字。"""
        workdir = tempfile.mkdtemp(prefix="qwen-lo-")
        profile = os.path.join(workdir, "profile")
        cmd = [
            "soffice",
            f"-env:UserInstallation=file://{profile}",
            "--headless",
            "--convert-to", "txt:Text",
            path,
            "--outdir", workdir,
        ]
        try:
            proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
            out = os.path.join(workdir, os.path.splitext(os.path.basename(path))[0] + ".txt")
            if not os.path.exists(out):
                tail = (proc.stderr or proc.stdout or "")[-300:]
                raise ValueError(f"无法提取文字：{tail}")
            with open(out, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(MAX_READ_CHARS + 1)
        except subprocess.TimeoutExpired:
            raise TimeoutError("文字提取超时（该文件可能过于复杂）")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    @staticmethod
    def _extract_pdf_text(path):
        """用内置 pypdf 提取 PDF 文字。"""
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("缺少 pypdf（vendor 目录未随项目一起部署）")
        reader = PdfReader(path)
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)

    @staticmethod
    def _extract_docx_text(path):
        """原生解析 .docx（zip + XML），不依赖 LibreOffice。"""
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(path) as zf:
            xml_data = zf.read("word/document.xml")
        root = ET.fromstring(xml_data)
        lines = []
        for paragraph in root.iter(ns + "p"):
            text = "".join(node.text or "" for node in paragraph.iter(ns + "t")).strip()
            if text:
                lines.append(text)
        return "\n".join(lines)

    def _read_document(self, args, kind):
        path = args.get("path", "")
        doc_exts = {"pdf"} if kind == "pdf" else {"docx", "doc"}
        real = self._resolve(path, must_exist=True, exts=doc_exts)
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if kind == "pdf" and ext != "pdf":
            return {"error": "read_pdf 只支持 .pdf 文件"}
        if kind == "word" and ext not in ("docx", "doc"):
            return {"error": "read_word 只支持 .docx / .doc 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        try:
            if kind == "pdf":
                content = self._extract_pdf_text(real)
            elif ext == "docx":
                content = self._extract_docx_text(real)
            else:
                content = self._extract_soffice_txt(real)
        except Exception as exc:
            return {"error": f"读取失败：{exc}"}
        content = content or ""
        if not content.strip():
            return {"error": "没有提取到文字（可能是扫描件/图片型 PDF，或文件为空白）"}
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _tool_read_pdf(self, args):
        return self._read_document(args, "pdf")

    def _tool_read_word(self, args):
        return self._read_document(args, "word")

    def _extract_rtf_text(self, path):
        """用 macOS 自带 textutil 提取 RTF 纯文本；失败则退回 LibreOffice。"""
        workdir = tempfile.mkdtemp(prefix="qwen-rtf-")
        out = os.path.join(workdir, "out.txt")
        try:
            try:
                subprocess.run(
                    ["textutil", "-convert", "txt", "-output", out, path],
                    timeout=60, capture_output=True, text=True,
                )
                if os.path.exists(out):
                    with open(out, "r", encoding="utf-8", errors="replace") as fh:
                        return fh.read(MAX_READ_CHARS + 1)
            except (subprocess.SubprocessError, OSError):
                pass
            return self._extract_soffice_txt(path)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _tool_read_rtf(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts={"rtf"})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        if os.path.splitext(real)[1].lstrip(".").lower() != "rtf":
            return {"error": "read_rtf 只支持 .rtf 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        try:
            content = self._extract_rtf_text(real)
        except Exception as exc:
            return {"error": f"读取失败：{exc}"}
        content = content or ""
        if not content.strip():
            return {"error": "没有提取到文字"}
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _tool_convert(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        src_ext = os.path.splitext(src)[1].lstrip(".").lower()
        if src_ext not in CONVERT_EXTS:
            return {"error": f"不支持的源格式：.{src_ext}（支持 pdf / docx / doc / rtf / txt）"}
        if os.path.isdir(dst):
            return {"error": "dst 需要包含目标文件名和扩展名（例如 桌面/报告.pdf），不能只填目录"}
        dst_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        if dst_ext not in CONVERT_EXTS:
            return {"error": f"不支持的目标格式：.{dst_ext}（支持 pdf / docx / doc / rtf / txt）"}
        if src_ext == dst_ext:
            return {"error": "源和目标格式相同"}
        if os.path.getsize(src) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"转换 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        workdir = tempfile.mkdtemp(prefix="qwen-lo-")
        try:
            profile = os.path.join(workdir, "profile")
            cmd = [
                "soffice",
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--convert-to", CONVERT_EXTS[dst_ext],
                src,
                "--outdir", workdir,
            ]
            try:
                proc = subprocess.run(cmd, timeout=300, capture_output=True, text=True)
            except subprocess.TimeoutExpired:
                return {"error": "转换超时（300 秒）"}
            out = os.path.join(workdir, os.path.splitext(os.path.basename(src))[0] + "." + dst_ext)
            if not os.path.exists(out):
                tail = (proc.stderr or proc.stdout or "")[-300:]
                return {"error": f"转换失败：{tail}"}
            os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
            shutil.move(out, dst)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        result = {"ok": True, "action": f"已转换 {rel_src} → {rel_dst}"}
        self._audit("convert_file", args, result, True)
        return result

    def _tool_process_image(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        size = args.get("size")
        quality = args.get("quality")
        out_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        fmt_map = {
            "jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif",
            "tiff": "tiff", "bmp": "bmp", "heic": "heic",
        }
        cmd = ["sips"]
        try:
            if size:
                if str(size).strip().endswith("%"):
                    pct = float(str(size).strip()[:-1]) / 100.0
                    dim = subprocess.run(
                        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", src],
                        capture_output=True, text=True, timeout=30,
                    ).stdout
                    w = int(re.search(r"pixelWidth: (\d+)", dim).group(1))
                    h = int(re.search(r"pixelHeight: (\d+)", dim).group(1))
                    cmd += ["-z", str(max(1, int(h * pct))), str(max(1, int(w * pct)))]
                else:
                    cmd += ["-Z", str(int(str(size).strip()))]
            if out_ext in fmt_map:
                cmd += ["-s", "format", fmt_map[out_ext]]
            if quality is not None:
                cmd += ["-s", "formatOptions", str(int(quality))]
        except (ValueError, AttributeError):
            return {"error": "size 格式不对（例如 50% 或 1024）"}
        if not self._ask([f"处理图片 {self._display(src)} → {self._display(dst)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        proc = subprocess.run(cmd + [src, "--out", dst], timeout=120, capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(dst):
            return {"error": f"图片处理失败：{(proc.stderr or '').strip()[:300]}"}
        result = {"ok": True, "action": f"已生成 {self._display(dst)}"}
        self._audit("process_image", args, result, True)
        return result
