"""Document extraction (PDF/Word/RTF/PPT/Excel), offline Vision OCR, native macOS conversion, PDF toolkit, and images."""

import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from ..config import CONVERT_EXTS, IMAGE_EXTS, MAX_CONVERT_BYTES, MAX_READ_CHARS
from .macos_native import (
    extract_slides_text_from_quicklook_html,
    markdown_to_html,
    native_convert_to_pdf,
    native_images_to_pdf,
    native_textutil_convert,
    native_vision_ocr,
    run_quicklook_preview,
)

_TEXTUTIL_EXTS = {"docx", "doc", "rtf", "txt", "html"}
_NATIVE_PDF_SRC_EXTS = {"ppt", "pptx", "docx", "doc", "rtf", "txt", "html", "md", "markdown"}


def _parse_page_spec(spec, total_pages):
    """Parse 1-based page ranges like '1-5,8,10-12' into sorted unique 0-based indices."""
    text = (spec or "").strip()
    if not text:
        return list(range(total_pages))
    indices = []
    seen = set()
    for part in text.replace("，", ",").split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", 1)
            if len(bounds) == 2 and bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                a, b = int(bounds[0].strip()), int(bounds[1].strip())
                lo, hi = max(1, min(a, b)), min(total_pages, max(a, b))
                for p in range(lo, hi + 1):
                    if p - 1 not in seen:
                        seen.add(p - 1)
                        indices.append(p - 1)
        elif token.isdigit():
            p = int(token)
            if 1 <= p <= total_pages and (p - 1) not in seen:
                seen.add(p - 1)
                indices.append(p - 1)
    return indices


def _col_letters_to_idx(ref):
    """Convert Excel cell ref like 'AB12' -> 0-based column index."""
    m = re.match(r"([A-Za-z]+)", ref or "")
    if not m:
        return None
    col = 0
    for ch in m.group(1).upper():
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return col - 1


def _natural_sort_key(text):
    return [int(tok) if tok.isdigit() else tok.casefold() for tok in re.split(r"(\d+)", text)]


class DocumentToolsMixin:
    def _extract_soffice_txt(self, path, timeout=120):
        """用 LibreOffice 把 .doc / .ppt 等格式转成 txt 并读取文字。"""
        if not shutil.which("soffice"):
            raise ValueError("未安装 LibreOffice（soffice）")
        workdir = tempfile.mkdtemp(prefix="mac-agent-lo-")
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
    def _extract_textutil_txt(path, timeout=60):
        """用 macOS 自带 textutil 提取 .doc / .rtf / .html 纯文本（零第三方依赖）。"""
        textutil = shutil.which("textutil")
        if not textutil:
            raise ValueError("系统缺少 textutil")
        proc = subprocess.run(
            [textutil, "-convert", "txt", "-stdout", path],
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "")[-300:]
            raise ValueError(f"textutil 读取失败：{tail}")
        return proc.stdout or ""

    @staticmethod
    def _extract_pdf_text(path, pages=""):
        """用内置 pypdf 提取 PDF 文字，返回 (text, total_pages)。"""
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("缺少 pypdf（vendor 目录未随项目一起部署）")
        reader = PdfReader(path)
        total = len(reader.pages)
        idxs = _parse_page_spec(pages, total)
        parts = []
        for idx in idxs:
            txt = (reader.pages[idx].extract_text() or "").strip()
            if txt:
                if pages:
                    parts.append(f"--- Page {idx + 1} ---\n{txt}")
                else:
                    parts.append(txt)
        return "\n\n".join(parts), total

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

    @staticmethod
    def _extract_pptx_text(path, slides_spec=""):
        """原生解析 .pptx（zip + XML），按页提取幻灯片正文与备注，零外部依赖。"""
        a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            slide_files = []
            for n in names:
                m = re.match(r"^ppt/slides/slide(\d+)\.xml$", n)
                if m:
                    slide_files.append((int(m.group(1)), n))
            slide_files.sort(key=lambda x: x[0])
            total = len(slide_files)
            selected = _parse_page_spec(slides_spec, total)
            sections = []
            for idx in selected:
                num, sname = slide_files[idx]
                root = ET.fromstring(zf.read(sname))
                lines = []
                for para in root.iter(a_ns + "p"):
                    line = "".join(t.text or "" for t in para.iter(a_ns + "t")).strip()
                    if line:
                        lines.append(line)
                notes_path = f"ppt/notesSlides/notesSlide{num}.xml"
                if notes_path in names:
                    nroot = ET.fromstring(zf.read(notes_path))
                    nlines = []
                    for para in nroot.iter(a_ns + "p"):
                        ln = "".join(t.text or "" for t in para.iter(a_ns + "t")).strip()
                        if ln and ln != str(num):
                            nlines.append(ln)
                    if nlines:
                        lines.append("[备注] " + " ".join(nlines))
                if lines:
                    sections.append(f"=== Slide {num} ===\n" + "\n".join(lines))
        return "\n\n".join(sections), total

    def _extract_ppt_text(self, path):
        """原生解析旧版 .ppt：优先用 macOS QuickLook 预览文本（含符号修复），失败再试 LibreOffice。"""
        workdir = tempfile.mkdtemp(prefix="mac-agent-ppt-")
        try:
            preview_html = run_quicklook_preview(path, workdir, timeout=90)
            with open(preview_html, "r", encoding="utf-8", errors="replace") as fh:
                return extract_slides_text_from_quicklook_html(fh.read())
        except Exception:
            return self._extract_soffice_txt(path)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    @staticmethod
    def _extract_xlsx_text(path, sheet="", max_rows=200):
        """原生解析 .xlsx（zip + XML），输出清晰的表格文本，零外部依赖。"""
        main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
        pkg_rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"

        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            shared = []
            if "xl/sharedStrings.xml" in names:
                sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in sroot.findall(main_ns + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(main_ns + "t")))

            # 解析工作表名称与路径映射
            sheet_entries = []
            if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
                rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                rid_to_target = {}
                for rel in rels_root.findall(pkg_rel_ns + "Relationship"):
                    rid = rel.attrib.get("Id")
                    target = (rel.attrib.get("Target") or "").lstrip("/")
                    if rid and target:
                        if not target.startswith("xl/"):
                            target = "xl/" + target
                        rid_to_target[rid] = target
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in wb_root.iter(main_ns + "sheet"):
                    sname = sh.attrib.get("name") or "Sheet"
                    rid = sh.attrib.get(rel_ns + "id")
                    target = rid_to_target.get(rid, "")
                    if target in names:
                        sheet_entries.append((sname, target))
            if not sheet_entries:
                ws_files = sorted(
                    (n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)),
                    key=_natural_sort_key,
                )
                sheet_entries = [(f"Sheet{i + 1}", f) for i, f in enumerate(ws_files)]

            sheet_names = [s[0] for s in sheet_entries]
            selected = sheet_entries
            req = str(sheet or "").strip()
            if req:
                if req.isdigit() and 1 <= int(req) <= len(sheet_entries):
                    selected = [sheet_entries[int(req) - 1]]
                else:
                    matched = [s for s in sheet_entries if s[0].casefold() == req.casefold()]
                    if not matched:
                        matched = [s for s in sheet_entries if req.casefold() in s[0].casefold()]
                    if not matched:
                        raise ValueError(f"找不到工作表：{req}（可用：{', '.join(sheet_names)}）")
                    selected = matched

            blocks = []
            for sname, spath in selected:
                wroot = ET.fromstring(zf.read(spath))
                rows_out = []
                row_count = 0
                for row in wroot.iter(main_ns + "row"):
                    cells = []
                    for c in row.findall(main_ns + "c"):
                        col_idx = _col_letters_to_idx(c.attrib.get("r", ""))
                        ctype = c.attrib.get("t", "")
                        val = ""
                        if ctype == "s":
                            v = c.find(main_ns + "v")
                            if v is not None and (v.text or "").isdigit():
                                si = int(v.text)
                                val = shared[si] if 0 <= si < len(shared) else ""
                        elif ctype == "inlineStr":
                            val = "".join(t.text or "" for t in c.iter(main_ns + "t"))
                        elif ctype == "b":
                            v = c.find(main_ns + "v")
                            val = "TRUE" if (v is not None and v.text == "1") else "FALSE"
                        else:
                            v = c.find(main_ns + "v")
                            if v is not None and v.text is not None:
                                val = v.text
                        val = val.replace("\n", " ").strip()
                        if col_idx is not None:
                            while len(cells) < col_idx:
                                cells.append("")
                            if col_idx < len(cells):
                                cells[col_idx] = val
                            else:
                                cells.append(val)
                        else:
                            cells.append(val)
                    while cells and not cells[-1]:
                        cells.pop()
                    if any(cells):
                        rows_out.append(" | ".join(cells))
                        row_count += 1
                        if row_count >= max_rows:
                            rows_out.append(f"...（已达到 {max_rows} 行上限）")
                            break
                if rows_out:
                    blocks.append(f"=== Sheet: {sname} ===\n" + "\n".join(rows_out))
        return "\n\n".join(blocks), sheet_names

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

        pages = str(args.get("pages") or "").strip()
        force_ocr = args.get("ocr")
        ocr_used = False
        total_pages = None
        ocr_pages = None

        try:
            if kind == "pdf":
                if force_ocr is True:
                    ocr_res = native_vision_ocr(real, page_spec=pages)
                    content = ocr_res.get("text") or ""
                    total_pages = ocr_res.get("total_pages")
                    ocr_pages = ocr_res.get("ocr_pages")
                    ocr_used = True
                else:
                    content, total_pages = self._extract_pdf_text(real, pages=pages)
                    # 扫描件/图片型 PDF 无文字层 → 自动触发 macOS Vision 离线 OCR
                    if not (content or "").strip() and force_ocr is not False:
                        try:
                            ocr_res = native_vision_ocr(real, page_spec=pages)
                            content = ocr_res.get("text") or ""
                            ocr_pages = ocr_res.get("ocr_pages")
                            ocr_used = True
                        except Exception as ocr_exc:
                            return {
                                "error": f"PDF 没有内嵌文字层，且离线 OCR 失败：{ocr_exc}",
                            }
            elif ext == "docx":
                content = self._extract_docx_text(real)
            else:
                try:
                    content = self._extract_textutil_txt(real)
                except Exception:
                    content = self._extract_soffice_txt(real)
        except Exception as exc:
            return {"error": f"读取失败：{exc}"}

        content = content or ""
        if not content.strip():
            return {"error": "没有提取到文字（文件可能为空白）"}
        truncated = len(content) > MAX_READ_CHARS
        result = {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }
        if total_pages is not None:
            result["total_pages"] = total_pages
        if ocr_used:
            result["ocr_used"] = True
            if ocr_pages is not None:
                result["ocr_pages"] = ocr_pages
        self._turn_saw_untrusted = True
        return result

    def _tool_read_document(self, args):
        """统一文档阅读入口：按扩展名自动分发至 PDF / Word / RTF / PPT / Excel 解析器。"""
        path = (args.get("path") or "").strip()
        if not path:
            return {"error": "文档路径 path 不能为空"}
        doc_exts = {"pdf", "docx", "doc", "rtf", "pptx", "ppt", "xlsx"}
        real = self._resolve(path, must_exist=True, exts=doc_exts)
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        forwarded = dict(args, path=real)
        if ext == "pdf":
            return self._read_document(forwarded, "pdf")
        if ext in ("docx", "doc"):
            return self._read_document(forwarded, "word")
        if ext == "rtf":
            return self._tool_read_rtf(forwarded)
        if ext in ("pptx", "ppt"):
            if not forwarded.get("slides") and forwarded.get("pages"):
                forwarded["slides"] = forwarded["pages"]
            return self._tool_read_slides(forwarded)
        if ext == "xlsx":
            return self._tool_read_excel(forwarded)
        return {"error": f"不支持的文档格式：.{ext}（支持 pdf / docx / doc / rtf / pptx / ppt / xlsx；纯文本请用 read_file）"}

    def _tool_read_pdf(self, args):
        return self._read_document(args, "pdf")

    def _tool_read_word(self, args):
        return self._read_document(args, "word")

    def _tool_read_slides(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts={"pptx", "ppt"})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext not in ("pptx", "ppt"):
            return {"error": "read_slides 只支持 .pptx / .ppt 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        slides_spec = str(args.get("slides") or "").strip()
        total_slides = None
        try:
            if ext == "pptx":
                content, total_slides = self._extract_pptx_text(real, slides_spec=slides_spec)
            else:
                content = self._extract_ppt_text(real)
        except Exception as exc:
            return {"error": f"读取课件失败：{exc}"}
        if not (content or "").strip():
            return {"error": "没有提取到文字（课件可能全为图片；可先转为 PDF 再用 OCR 读取）"}
        res = {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
        }
        if total_slides is not None:
            res["total_slides"] = total_slides
        return res

    def _tool_read_excel(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts={"xlsx"})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext != "xlsx":
            return {"error": "read_excel 目前支持 .xlsx 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        sheet = args.get("sheet") or ""
        try:
            max_rows = max(1, min(1000, int(args.get("max_rows") or 200)))
        except (TypeError, ValueError):
            max_rows = 200
        try:
            content, sheet_names = self._extract_xlsx_text(real, sheet=sheet, max_rows=max_rows)
        except Exception as exc:
            return {"error": f"读取表格失败：{exc}"}
        if not content.strip():
            return {"error": "工作表为空，没有提取到数据", "sheets": sheet_names}
        return {
            "path": self._display(real),
            "sheets": sheet_names,
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
        }

    def _tool_ocr_image(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts=IMAGE_EXTS | {"pdf"})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext not in IMAGE_EXTS and ext != "pdf":
            return {"error": f"不支持的文件格式：.{ext}（支持 png/jpg/heic/tiff/bmp/webp/pdf）"}
        pages = str(args.get("pages") or "").strip()
        try:
            ocr_res = native_vision_ocr(real, page_spec=pages)
        except Exception as exc:
            return {"error": f"离线 OCR 失败：{exc}"}
        content = (ocr_res.get("text") or "").strip()
        if not content:
            return {"error": "未在图片/页面中识别到文字"}
        res = {
            "ok": True,
            "path": self._display(real),
            "engine": "apple_vision",
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
        }
        if "total_pages" in ocr_res:
            res["total_pages"] = ocr_res["total_pages"]
            res["ocr_pages"] = ocr_res.get("ocr_pages")
        return res

    def _extract_rtf_text(self, path):
        """用 macOS 自带 textutil 提取 RTF 纯文本；失败则退回 LibreOffice。"""
        try:
            return self._extract_textutil_txt(path)
        except Exception:
            return self._extract_soffice_txt(path)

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

    def _convert_with_soffice(self, src, dst, dst_ext):
        if not shutil.which("soffice"):
            raise RuntimeError("未安装 LibreOffice（soffice）")
        workdir = tempfile.mkdtemp(prefix="mac-agent-lo-")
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
            proc = subprocess.run(cmd, timeout=300, capture_output=True, text=True)
            out = os.path.join(workdir, os.path.splitext(os.path.basename(src))[0] + "." + dst_ext)
            if not os.path.exists(out):
                tail = (proc.stderr or proc.stdout or "")[-300:]
                raise RuntimeError(f"LibreOffice 转换失败：{tail}")
            os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
            shutil.move(out, dst)
            return {"ok": True, "engine": "libreoffice"}
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _tool_convert(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        src_ext = os.path.splitext(src)[1].lstrip(".").lower()
        if src_ext not in CONVERT_EXTS:
            return {"error": f"不支持的源格式：.{src_ext}（支持 {' / '.join(CONVERT_EXTS)}）"}
        if os.path.isdir(dst):
            return {"error": "dst 需要包含目标文件名和扩展名（例如 桌面/报告.pdf），不能只填目录"}
        dst_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        if dst_ext not in CONVERT_EXTS:
            return {"error": f"不支持的目标格式：.{dst_ext}（支持 {' / '.join(CONVERT_EXTS)}）"}
        if src_ext == dst_ext:
            return {"error": "源和目标格式相同"}
        if os.path.getsize(src) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"转换 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}

        meta = None
        last_err = None
        try:
            # 1) 文档/PPT/HTML → PDF：优先走 macOS 原生 QuickLook/textutil + WebKit/PDFKit（零 LibreOffice 依赖）
            if dst_ext == "pdf" and src_ext in _NATIVE_PDF_SRC_EXTS:
                try:
                    meta = native_convert_to_pdf(src, dst)
                except Exception as exc:
                    last_err = exc
                    if shutil.which("soffice"):
                        meta = self._convert_with_soffice(src, dst, dst_ext)
                    else:
                        raise
            # 2) Markdown → HTML / TXT / Word / RTF：原生渲染（零外部依赖）
            elif src_ext in ("md", "markdown") and dst_ext == "html":
                with open(src, "r", encoding="utf-8", errors="replace") as fh:
                    md_text = fh.read()
                os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
                with open(dst, "w", encoding="utf-8") as fh:
                    fh.write(markdown_to_html(md_text, title=os.path.splitext(os.path.basename(src))[0]))
                meta = {"ok": True, "engine": "native_markdown"}
            elif src_ext in ("md", "markdown") and dst_ext == "txt":
                with open(src, "r", encoding="utf-8", errors="replace") as fh:
                    md_text = fh.read()
                os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
                with open(dst, "w", encoding="utf-8") as fh:
                    fh.write(md_text)
                meta = {"ok": True, "engine": "native_markdown"}
            elif src_ext in ("md", "markdown") and dst_ext in ("docx", "doc", "rtf"):
                with open(src, "r", encoding="utf-8", errors="replace") as fh:
                    md_text = fh.read()
                md_tmp = tempfile.mkdtemp(prefix="mac-agent-md-")
                try:
                    tmp_html = os.path.join(md_tmp, "doc.html")
                    with open(tmp_html, "w", encoding="utf-8") as fh:
                        fh.write(markdown_to_html(md_text, title=os.path.splitext(os.path.basename(src))[0]))
                    meta = native_textutil_convert(tmp_html, dst, dst_ext)
                finally:
                    shutil.rmtree(md_tmp, ignore_errors=True)
            # 3) docx / doc / rtf / txt / html 互转：走 macOS 原生 textutil
            elif src_ext in _TEXTUTIL_EXTS and dst_ext in _TEXTUTIL_EXTS:
                try:
                    meta = native_textutil_convert(src, dst, dst_ext)
                except Exception as exc:
                    last_err = exc
                    if shutil.which("soffice"):
                        meta = self._convert_with_soffice(src, dst, dst_ext)
                    else:
                        raise
            # 3) PDF → TXT：用内置 pypdf（扫描件自动 Vision OCR）
            elif src_ext == "pdf" and dst_ext == "txt":
                text, _ = self._extract_pdf_text(src)
                if not text.strip():
                    text = native_vision_ocr(src).get("text") or ""
                os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
                with open(dst, "w", encoding="utf-8") as fh:
                    fh.write(text)
                meta = {"ok": True, "engine": "pypdf"}
            # 4) PPT / PPTX → TXT：原生提取正文
            elif src_ext in ("ppt", "pptx") and dst_ext == "txt":
                if src_ext == "pptx":
                    text, _ = self._extract_pptx_text(src)
                else:
                    text = self._extract_ppt_text(src)
                os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
                with open(dst, "w", encoding="utf-8") as fh:
                    fh.write(text)
                meta = {"ok": True, "engine": "native_slides"}
            # 5) 其他罕见组合（如 pdf → docx）：尝试 LibreOffice
            else:
                meta = self._convert_with_soffice(src, dst, dst_ext)
        except subprocess.TimeoutExpired:
            return {"error": "转换超时（文件可能过大）"}
        except Exception as exc:
            detail = str(exc) or str(last_err or "")
            return {"error": f"转换失败：{detail}"}

        result = {
            "ok": True,
            "action": f"已转换 {rel_src} → {rel_dst}",
            "engine": (meta or {}).get("engine", "native"),
        }
        if isinstance(meta, dict) and meta.get("pages"):
            result["pages"] = meta["pages"]
        self._audit("convert_file", args, result, True)
        return result

    def _tool_pdf_tools(self, args):
        """零依赖 PDF 工具箱：info / merge / split(extract) / images_to_pdf。"""
        action = (args.get("action") or "").strip().lower()
        if action in ("extract", "slice"):
            action = "split"
        if action not in ("info", "merge", "split", "images_to_pdf"):
            return {"error": "action 仅支持 info / merge / split / images_to_pdf"}

        if action == "info":
            raw_path = args.get("path") or args.get("src") or ((args.get("inputs") or [""])[0])
            real = self._resolve(raw_path, must_exist=True, exts={"pdf"})
            if not os.path.isfile(real) or not real.lower().endswith(".pdf"):
                return {"error": f"不是有效的 PDF 文件：{raw_path}"}
            from pypdf import PdfReader
            reader = PdfReader(real)
            pages = len(reader.pages)
            dims = None
            if pages > 0:
                box = reader.pages[0].mediabox
                dims = {"width_pt": round(float(box.width), 1), "height_pt": round(float(box.height), 1)}
            meta = reader.metadata or {}
            return {
                "ok": True,
                "path": self._display(real),
                "pages": pages,
                "size_bytes": os.path.getsize(real),
                "first_page_size": dims,
                "title": str(meta.get("/Title") or ""),
                "author": str(meta.get("/Author") or ""),
            }

        output = self._resolve(args.get("output") or args.get("dst") or "", write=True)
        if os.path.isdir(output) or not output.lower().endswith(".pdf"):
            return {"error": "output 必须是具体的 .pdf 文件路径（例如 桌面/合并.pdf）"}

        if action == "merge":
            raw_inputs = args.get("inputs") or args.get("files") or []
            if isinstance(raw_inputs, str):
                raw_inputs = [raw_inputs]
            # 若调用方对图片列表误用 action='merge'（如「把两张图合并成一个 PDF」），自动无缝转交 images_to_pdf
            if raw_inputs and all(
                os.path.splitext(str(it))[1].lstrip(".").lower() in IMAGE_EXTS
                for it in raw_inputs
            ):
                action = "images_to_pdf"
            else:
                if not isinstance(raw_inputs, list) or len(raw_inputs) < 2:
                    return {"error": "merge 需要 inputs 列表且至少包含 2 个 PDF 文件"}
                pdfs = []
                for item in raw_inputs:
                    r = self._resolve(item, must_exist=True, exts={"pdf"})
                    ext_i = os.path.splitext(r)[1].lstrip(".").lower()
                    if not os.path.isfile(r) or ext_i != "pdf":
                        if ext_i in IMAGE_EXTS:
                            return {"error": f"「{item}」是图片而非 PDF；若要将图片合成为 PDF，请使用 action='images_to_pdf'"}
                        return {"error": f"不是有效的 PDF 文件：{item}"}
                    pdfs.append(r)
                if not self._ask([f"合并 {len(pdfs)} 个 PDF → {self._display(output)}"]):
                    return {"error": "用户取消", "cancelled": True}
                from pypdf import PdfReader, PdfWriter
                writer = PdfWriter()
                total_pages = 0
                for p in pdfs:
                    reader = PdfReader(p)
                    for page in reader.pages:
                        writer.add_page(page)
                        total_pages += 1
                os.makedirs(os.path.dirname(output) or self.root, exist_ok=True)
                with open(output, "wb") as fh:
                    writer.write(fh)
                result = {
                    "ok": True,
                    "pages": total_pages,
                    "action": f"已合并 {len(pdfs)} 个 PDF（共 {total_pages} 页）→ {self._display(output)}",
                }
                self._audit("pdf_tools", args, result, True)
                return result

        if action == "split":
            raw_src = args.get("src") or args.get("path") or ((args.get("inputs") or [""])[0])
            src = self._resolve(raw_src, must_exist=True, exts={"pdf"})
            if not os.path.isfile(src) or not src.lower().endswith(".pdf"):
                return {"error": f"不是有效的 PDF 文件：{raw_src}"}
            page_spec = str(args.get("pages") or "").strip()
            if not page_spec:
                return {"error": "split 需要指定 pages 页码范围，例如 '1-5' 或 '1,3,5-8'"}
            from pypdf import PdfReader, PdfWriter
            reader = PdfReader(src)
            total = len(reader.pages)
            idxs = _parse_page_spec(page_spec, total)
            if not idxs:
                return {"error": f"页码范围无效：{page_spec}（源文件共 {total} 页）"}
            if not self._ask([f"从 {self._display(src)} 提取第 {page_spec} 页（共 {len(idxs)} 页）→ {self._display(output)}"]):
                return {"error": "用户取消", "cancelled": True}
            writer = PdfWriter()
            for i in idxs:
                writer.add_page(reader.pages[i])
            os.makedirs(os.path.dirname(output) or self.root, exist_ok=True)
            with open(output, "wb") as fh:
                writer.write(fh)
            result = {
                "ok": True,
                "pages": len(idxs),
                "action": f"已提取 {len(idxs)} 页 → {self._display(output)}",
            }
            self._audit("pdf_tools", args, result, True)
            return result

        # images_to_pdf
        raw_inputs = args.get("inputs") or args.get("files") or []
        if isinstance(raw_inputs, str):
            raw_inputs = [raw_inputs]
        if not raw_inputs and args.get("src"):
            raw_inputs = [args["src"]]
        if not raw_inputs:
            return {"error": "images_to_pdf 需要提供图片路径列表或图片文件夹"}
        images = []
        for item in raw_inputs:
            r = self._resolve(item, must_exist=True)
            if os.path.isdir(r):
                entries = sorted(os.listdir(r), key=_natural_sort_key)
                for e in entries:
                    if e.startswith("."):
                        continue
                    full = os.path.join(r, e)
                    ext = os.path.splitext(e)[1].lstrip(".").lower()
                    if os.path.isfile(full) and ext in IMAGE_EXTS:
                        images.append(full)
            elif os.path.isfile(r):
                ext = os.path.splitext(r)[1].lstrip(".").lower()
                if ext not in IMAGE_EXTS:
                    return {"error": f"不是支持的图片格式：{item}"}
                images.append(r)
        if not images:
            return {"error": "没有找到可合成的图片文件"}
        if not self._ask([f"将 {len(images)} 张图片合成为 PDF → {self._display(output)}"]):
            return {"error": "用户取消", "cancelled": True}
        try:
            meta = native_images_to_pdf(images, output)
        except Exception as exc:
            return {"error": f"合成 PDF 失败：{exc}"}
        result = {
            "ok": True,
            "pages": meta.get("pages", len(images)),
            "action": f"已将 {len(images)} 张图片合成为 PDF → {self._display(output)}",
        }
        self._audit("pdf_tools", args, result, True)
        return result

    def _tool_process_image(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        size = args.get("size") if args.get("size") is not None else args.get("resize")
        quality = args.get("quality")
        out_ext = (args.get("format") or os.path.splitext(dst)[1]).lstrip(".").lower()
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
