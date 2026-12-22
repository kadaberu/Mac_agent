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
    @staticmethod
    def _soffice_output(src, ext, workdir, timeout):
        if not shutil.which("soffice"):
            raise ValueError("LibreOffice (soffice) is not installed")
        profile = os.path.join(workdir, "profile")
        cmd = [
            "soffice", f"-env:UserInstallation=file://{profile}", "--headless",
            "--convert-to", CONVERT_EXTS[ext], src, "--outdir", workdir,
        ]
        proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
        out = os.path.join(workdir, os.path.splitext(os.path.basename(src))[0] + "." + ext)
        if not os.path.isfile(out):
            tail = (proc.stderr or proc.stdout or "")[-300:]
            raise ValueError(f"LibreOffice conversion failed: {tail}")
        return out

    def _extract_soffice_txt(self, path, timeout=120):
        with tempfile.TemporaryDirectory(prefix="mac-agent-lo-") as workdir:
            try:
                out = self._soffice_output(path, "txt", workdir, timeout)
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError("Text extraction timed out (file may be too complex)") from exc
            with open(out, encoding="utf-8", errors="replace") as fh:
                return fh.read(MAX_READ_CHARS + 1)

    @staticmethod
    def _extract_textutil_txt(path, timeout=60):
        """Extract plain text from .doc / .rtf / .html via macOS built-in textutil (zero third-party deps)."""
        textutil = shutil.which("textutil")
        if not textutil:
            raise ValueError("Missing system textutil utility")
        proc = subprocess.run(
            [textutil, "-convert", "txt", "-stdout", path],
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "")[-300:]
            raise ValueError(f"textutil extraction failed: {tail}")
        return proc.stdout or ""

    @staticmethod
    def _extract_pdf_text(path, pages=""):
        """Extract PDF text using bundled pypdf; returns (text, total_pages)."""
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("Missing pypdf (vendor directory was not deployed with the project)")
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
        """Parse .docx natively (zip + XML) without LibreOffice."""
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
        """Parse .pptx natively (zip + XML), extracting per-slide body text and speaker notes."""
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
                        lines.append("[Notes] " + " ".join(nlines))
                if lines:
                    sections.append(f"=== Slide {num} ===\n" + "\n".join(lines))
        return "\n\n".join(sections), total

    def _extract_ppt_text(self, path):
        """Parse legacy .ppt natively via macOS QuickLook (with Symbol font fix), falling back to LibreOffice."""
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
        """Parse .xlsx natively (zip + XML) into clean pipe-delimited table text."""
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

            # Resolve worksheet names to XML paths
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
                        raise ValueError(f"Worksheet not found: {req} (available: {', '.join(sheet_names)})")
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
                            rows_out.append(f"... (reached {max_rows}-row limit)")
                            break
                if rows_out:
                    blocks.append(f"=== Sheet: {sname} ===\n" + "\n".join(rows_out))
        return "\n\n".join(blocks), sheet_names

    def _read_pdf(self, real, pages, ocr):
        meta = {}
        if ocr is not True:
            text, meta["total_pages"] = self._extract_pdf_text(real, pages=pages)
            if text.strip() or ocr is False:
                return text, meta
        try:
            result = native_vision_ocr(real, page_spec=pages)
        except Exception as exc:
            if ocr is True:
                raise
            raise ValueError(f"PDF has no embedded text layer and offline OCR failed: {exc}") from exc
        meta["ocr_used"] = True
        for key in ("total_pages", "ocr_pages"):
            if result.get(key) is not None:
                meta.setdefault(key, result[key])
        return result.get("text") or "", meta

    def _document_result(self, real, content, **metadata):
        self.context.session.turn_read_local = True
        self.context.session.turn_saw_untrusted = True
        return {
            "path": self.context.workspace._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
            **metadata,
        }

    def _tool_read_document(self, args):
        """Resolve and validate once, then extract text and format-specific metadata."""
        path = (args.get("path") or "").strip()
        if not path:
            return {"error": "Document path cannot be empty"}
        formats = ("pdf", "docx", "doc", "rtf", "pptx", "ppt", "xlsx")
        real = self.context.workspace._resolve(path, must_exist=True, exts=formats)
        if not os.path.isfile(real):
            return {"error": f"Not a file: {path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext not in formats:
            return {"error": f"Unsupported document format: .{ext} (supported: {' / '.join(formats)}; use read_file for plain text)"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"File exceeds the {MAX_CONVERT_BYTES // (1024 * 1024)} MB limit"}

        pages = str(args.get("pages") or "").strip()
        meta = {}
        try:
            if ext == "pdf":
                content, meta = self._read_pdf(real, pages, args.get("ocr"))
            elif ext == "docx":
                content = self._extract_docx_text(real)
            elif ext in ("doc", "rtf"):
                try:
                    content = self._extract_textutil_txt(real)
                except Exception:
                    content = self._extract_soffice_txt(real)
            elif ext == "pptx":
                slides = str(args.get("slides") or pages).strip()
                content, meta["total_slides"] = self._extract_pptx_text(real, slides_spec=slides)
            elif ext == "ppt":
                content = self._extract_ppt_text(real)
            else:
                try:
                    max_rows = max(1, min(1000, int(args.get("max_rows") or 200)))
                except (TypeError, ValueError):
                    max_rows = 200
                content, meta["sheets"] = self._extract_xlsx_text(
                    real, sheet=args.get("sheet") or "", max_rows=max_rows,
                )
        except Exception as exc:
            kind = {"ppt": "presentation", "pptx": "presentation", "xlsx": "spreadsheet", "rtf": "RTF"}
            return {"error": f"Failed to read {kind.get(ext, 'document')}: {exc}"}

        if not (content or "").strip():
            if ext == "xlsx":
                return {"error": "Worksheet is empty; no data extracted", **meta}
            if ext in ("ppt", "pptx"):
                return {"error": "No text extracted (slides may be image-only; convert to PDF first and read with OCR)"}
            return {"error": "No text extracted (the file may be blank)"}
        return self._document_result(real, content, **meta)

    def _tool_ocr_image(self, args):
        path = args.get("path", "")
        real = self.context.workspace._resolve(path, must_exist=True, exts=IMAGE_EXTS | {"pdf"})
        if not os.path.isfile(real):
            return {"error": f"Not a file: {path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext not in IMAGE_EXTS and ext != "pdf":
            return {"error": f"Unsupported file format: .{ext} (supported: png/jpg/heic/tiff/bmp/webp/pdf)"}
        pages = str(args.get("pages") or "").strip()
        try:
            ocr_res = native_vision_ocr(real, page_spec=pages)
        except Exception as exc:
            return {"error": f"Offline OCR failed: {exc}"}
        content = (ocr_res.get("text") or "").strip()
        if not content:
            return {"error": "No text recognized in the image/pages"}
        meta = {"ok": True, "engine": "apple_vision"}
        if "total_pages" in ocr_res:
            meta.update(total_pages=ocr_res["total_pages"], ocr_pages=ocr_res.get("ocr_pages"))
        return self._document_result(real, content, **meta)

    def _convert_document(self, src, dst, src_ext, dst_ext):
        if src_ext in ("md", "markdown") and dst_ext in _TEXTUTIL_EXTS:
            with open(src, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if dst_ext != "txt":
                text = markdown_to_html(text, title=os.path.splitext(os.path.basename(src))[0])
            if dst_ext not in ("txt", "html"):
                with tempfile.TemporaryDirectory(prefix="mac-agent-md-") as workdir:
                    html_path = os.path.join(workdir, "doc.html")
                    with open(html_path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    return native_textutil_convert(html_path, dst, dst_ext)
            engine = "native_markdown"
        elif src_ext == "pdf" and dst_ext == "txt":
            text, _ = self._read_pdf(src, "", None)
            engine = "pypdf"
        elif src_ext in ("ppt", "pptx") and dst_ext == "txt":
            text = self._extract_pptx_text(src)[0] if src_ext == "pptx" else self._extract_ppt_text(src)
            engine = "native_slides"
        else:
            try:
                if dst_ext == "pdf" and src_ext in _NATIVE_PDF_SRC_EXTS:
                    return native_convert_to_pdf(src, dst)
                if src_ext in _TEXTUTIL_EXTS and dst_ext in _TEXTUTIL_EXTS:
                    return native_textutil_convert(src, dst, dst_ext)
            except Exception:
                if not shutil.which("soffice"):
                    raise
            with tempfile.TemporaryDirectory(prefix="mac-agent-lo-") as workdir:
                out = self._soffice_output(src, dst_ext, workdir, timeout=300)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(out, dst)
            return {"engine": "libreoffice"}

        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(text)
        return {"engine": engine}

    def _tool_convert(self, args):
        src = self.context.workspace._resolve(args.get("src", ""), must_exist=True)
        dst = self.context.workspace._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "Source file does not exist"}
        src_ext = os.path.splitext(src)[1].lstrip(".").lower()
        if src_ext not in CONVERT_EXTS:
            return {"error": f"Unsupported source format: .{src_ext} (supported: {' / '.join(CONVERT_EXTS)})"}
        if os.path.isdir(dst):
            return {"error": "dst must include the target filename and extension (e.g., ~/Desktop/report.pdf), not just a directory"}
        dst_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        if dst_ext not in CONVERT_EXTS:
            return {"error": f"Unsupported target format: .{dst_ext} (supported: {' / '.join(CONVERT_EXTS)})"}
        if src_ext == dst_ext:
            return {"error": "Source and target formats are identical"}
        if os.path.getsize(src) > MAX_CONVERT_BYTES:
            return {"error": f"File exceeds the {MAX_CONVERT_BYTES // (1024 * 1024)} MB limit"}
        rel_src = self.context.workspace._display(src)
        rel_dst = self.context.workspace._display(dst)
        if cancelled := self.context.workspace._confirm_or_cancel("convert_file", args, f"Convert {rel_src} → {rel_dst}"):
            return cancelled

        try:
            meta = self._convert_document(src, dst, src_ext, dst_ext)
        except subprocess.TimeoutExpired:
            return {"error": "Conversion timed out (file may be too large)"}
        except Exception as exc:
            return {"error": f"Conversion failed: {exc}"}

        result = {
            "ok": True,
            "action": f"Converted {rel_src} → {rel_dst}",
            "engine": (meta or {}).get("engine", "native"),
        }
        if isinstance(meta, dict) and meta.get("pages"):
            result["pages"] = meta["pages"]
        return self.context.workspace._audit("convert_file", args, result, True)

    def _pdf_path(self, path):
        real = self.context.workspace._resolve(path, must_exist=True, exts={"pdf"})
        if not os.path.isfile(real) or not real.lower().endswith(".pdf"):
            if os.path.splitext(real)[1].lstrip(".").lower() in IMAGE_EXTS:
                raise ValueError(f"'{path}' is an image, not a PDF; use action='images_to_pdf' to combine images into a PDF")
            raise ValueError(f"Not a valid PDF file: {path}")
        return real

    def _tool_pdf_tools(self, args):
        """Zero-dependency PDF toolkit: info / merge / split(extract) / images_to_pdf."""
        action = (args.get("action") or "").strip().lower()
        if action in ("extract", "slice"):
            action = "split"
        if action not in ("info", "merge", "split", "images_to_pdf"):
            return {"error": "action must be one of: info / merge / split / images_to_pdf"}

        workspace = self.context.workspace
        inputs = args.get("inputs") or args.get("files") or []
        if isinstance(inputs, str):
            inputs = [inputs]
        first = inputs[0] if inputs else ""
        if action == "info":
            real = self._pdf_path(args.get("path") or args.get("src") or first)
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
                "path": self.context.workspace._display(real),
                "pages": pages,
                "size_bytes": os.path.getsize(real),
                "first_page_size": dims,
                "title": str(meta.get("/Title") or ""),
                "author": str(meta.get("/Author") or ""),
            }

        output = self.context.workspace._resolve(args.get("output") or args.get("dst") or "", write=True)
        if os.path.isdir(output) or not output.lower().endswith(".pdf"):
            return {"error": "output must be a specific .pdf file path (e.g., ~/Desktop/merged.pdf)"}

        dest = workspace._display(output)
        if action == "merge" and inputs and all(
            os.path.splitext(str(item))[1].lstrip(".").lower() in IMAGE_EXTS for item in inputs
        ):
            action = "images_to_pdf"
        if action == "images_to_pdf":
            return self._images_to_pdf(args, inputs, output)

        from pypdf import PdfReader, PdfWriter
        if action == "merge":
            if not isinstance(inputs, list) or len(inputs) < 2:
                return {"error": "merge requires an inputs list with at least 2 PDF files"}
            pdfs = [self._pdf_path(item) for item in inputs]
            prompt = f"Merge {len(pdfs)} PDFs → {dest}"
        else:
            src = self._pdf_path(args.get("src") or args.get("path") or first)
            page_spec = str(args.get("pages") or "").strip()
            if not page_spec:
                return {"error": "split requires a pages range, e.g. '1-5' or '1,3,5-8'"}
            reader = PdfReader(src)
            total = len(reader.pages)
            idxs = _parse_page_spec(page_spec, total)
            if not idxs:
                return {"error": f"Invalid page range: {page_spec} (source PDF has {total} pages)"}
            prompt = f"Extract pages {page_spec} ({len(idxs)} pages) from {workspace._display(src)} → {dest}"

        if cancelled := workspace._confirm_or_cancel("pdf_tools", args, prompt):
            return cancelled
        writer = PdfWriter()
        if action == "merge":
            for path in pdfs:
                for page in PdfReader(path).pages:
                    writer.add_page(page)
            summary = f"Merged {len(pdfs)} PDFs ({len(writer.pages)} pages total)"
        else:
            for idx in idxs:
                writer.add_page(reader.pages[idx])
            summary = f"Extracted {len(idxs)} pages"
        os.makedirs(os.path.dirname(output), exist_ok=True)
        with open(output, "wb") as fh:
            writer.write(fh)
        result = {"ok": True, "pages": len(writer.pages), "action": f"{summary} → {dest}"}
        return workspace._audit("pdf_tools", args, result, True)

    def _images_to_pdf(self, args, raw_inputs, output):
        if not raw_inputs and args.get("src"):
            raw_inputs = [args["src"]]
        if not raw_inputs:
            return {"error": "images_to_pdf requires a list of image paths or a folder containing images"}
        images = []
        for item in raw_inputs:
            r = self.context.workspace._resolve(item, must_exist=True)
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
                    return {"error": f"Unsupported image format: {item}"}
                images.append(r)
        if not images:
            return {"error": "No image files found to combine"}
        prompt = f"Combine {len(images)} images into PDF → {self.context.workspace._display(output)}"
        if cancelled := self.context.workspace._confirm_or_cancel("pdf_tools", args, prompt):
            return cancelled
        try:
            meta = native_images_to_pdf(images, output)
        except Exception as exc:
            return {"error": f"Failed to create PDF from images: {exc}"}
        result = {
            "ok": True,
            "pages": meta.get("pages", len(images)),
            "action": f"Combined {len(images)} images into PDF → {self.context.workspace._display(output)}",
        }
        return self.context.workspace._audit("pdf_tools", args, result, True)

    def _tool_process_image(self, args):
        src = self.context.workspace._resolve(args.get("src", ""), must_exist=True)
        dst = self.context.workspace._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "Source file does not exist"}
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
            return {"error": "Invalid size format (use e.g. '50%' or '1024')"}
        prompt = f"Process image {self.context.workspace._display(src)} → {self.context.workspace._display(dst)}"
        if cancelled := self.context.workspace._confirm_or_cancel("process_image", args, prompt):
            return cancelled
        os.makedirs(os.path.dirname(dst) or self.context.runtime.root, exist_ok=True)
        proc = subprocess.run(cmd + [src, "--out", dst], timeout=120, capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(dst):
            return {"error": f"Image processing failed: {(proc.stderr or '').strip()[:300]}"}
        result = {"ok": True, "action": f"Generated {self.context.workspace._display(dst)}"}
        return self.context.workspace._audit("process_image", args, result, True)
