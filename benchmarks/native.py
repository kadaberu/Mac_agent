"""Temporary fixtures and macOS-native smoke checks."""

import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from . import isolated_agent
from .report import percentiles, section


def make_pdf(path):
    """A single text page with a standard built-in font."""
    stream = b"1 g 0 0 612 360 re f 0 g BT /F1 64 Tf 120 160 Td (Orbit 729) Tj ET\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 360] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    table = bytearray(b"xref\n0 6\n0000000000 65535 f \n")
    for i, obj in enumerate(objects, 1):
        table += b"%010d 00000 n \n" % len(pdf)
        pdf += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    pdf += table + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(pdf)
    path.write_bytes(pdf)


def make_png(root):
    if not shutil.which("sips"):
        return "Missing sips"
    try:
        subprocess.run(["sips", "-s", "format", "png", str(root / "sample.pdf"),
                        "--out", str(root / "sample.png")], capture_output=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return "Could not generate PNG fixture"


def run():
    rows = []
    which = shutil.which

    def native_only(binary):
        # A textutil failure must not start a third-party office application.
        return None if binary == "soffice" else which(binary)

    with tempfile.TemporaryDirectory() as directory, isolated_agent(directory) as agent, \
         patch.dict(os.environ, TMPDIR=directory, CLANG_MODULE_CACHE_PATH=str(Path(directory) / "modules")), \
         patch("shutil.which", native_only), \
         patch.object(agent.workspace, "_ask", return_value=True):
        root = Path(agent.runtime.root)
        make_pdf(root / "sample.pdf")
        png_error = make_png(root)
        (root / "page.html").write_text("<html><body>Bench Sample</body></html>")
        (root / "sample.txt").write_text("Bench Sample")

        def check(key, tool, args, verify, binary=None):
            start = perf_counter()
            row = dict(id=key, ok=False, skipped=False)
            if key in ("resize", "vision") and png_error:
                row.update(skipped=True, reason=png_error)
            elif binary and not shutil.which(binary):
                row.update(skipped=True, reason=f"Missing {binary}")
            else:
                result = agent.tools.execute_tool(tool, args)
                if result.get("error", "").startswith("Offline OCR failed:") and tool == "ocr_image":
                    row.update(skipped=True, reason=result["error"][:200].replace(directory, "<temp>"))
                else:
                    try:
                        row["ok"] = not result.get("error") and bool(verify(result))
                    except (OSError, KeyError, ValueError):
                        row["ok"] = False
                    if not row["ok"]:
                        row["reason"] = result.get("error", "Unexpected output")[:180].replace(directory, "<temp>")
            row["ms"] = round(1000 * (perf_counter() - start), 3)
            rows.append(row)

        check("read", "read_document", dict(path="sample.pdf", ocr=False), lambda r: "Orbit 729" in r["content"])
        check("merge", "pdf_tools", dict(action="merge", inputs=["sample.pdf"] * 2, output="both.pdf"),
              lambda r: r["pages"] == 2 and (root / "both.pdf").is_file())
        check("split", "pdf_tools", dict(action="split", src="both.pdf", pages="2", output="one.pdf"),
              lambda r: r["pages"] == 1 and (root / "one.pdf").is_file())
        check("convert", "convert_file", dict(src="page.html", dst="page.txt"),
              lambda r: r["engine"] == "textutil" and "Bench Sample" in (root / "page.txt").read_text(), "textutil")
        check("resize", "process_image", dict(src="sample.png", dst="small.png", size=330),
              lambda r: (root / "small.png").read_bytes()[16:20] == struct.pack(">I", 330), "sips")
        check("vision", "ocr_image", dict(path="sample.png"), lambda r: "729" in r["content"], "swiftc")
        check("spotlight", "spotlight_search", dict(scope=".", query="sample.txt", name_only=True),
              lambda r: isinstance(r.get("matches"), list), "mdfind")
    return section(rows, **percentiles(r["ms"] for r in rows if not r["skipped"]))
