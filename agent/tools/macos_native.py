"""Zero-dependency macOS native document conversion (QuickLook/WebKit/PDFKit/textutil) and Apple Vision OCR."""

import hashlib
import html as _html
import json
import os
import re
import shutil
import subprocess
import tempfile

from ..config import HELPER_BIN_DIR

# Windows Symbol / Wingdings PUA (0xF0xx) → standard Unicode
_SYMBOL_PUA_MAP = {
    "\uf02b": "+",
    "\uf02d": "−",
    "\uf03d": "=",
    "\uf044": "Δ",
    "\uf046": "Φ",
    "\uf047": "Γ",
    "\uf04c": "Λ",
    "\uf050": "Π",
    "\uf051": "Θ",
    "\uf053": "Σ",
    "\uf057": "Ω",
    "\uf061": "α",
    "\uf062": "β",
    "\uf064": "δ",
    "\uf065": "ε",
    "\uf066": "φ",
    "\uf067": "γ",
    "\uf068": "η",
    "\uf06a": "φ",
    "\uf06b": "κ",
    "\uf06c": "λ",
    "\uf06d": "μ",
    "\uf06e": "ν",
    "\uf070": "π",
    "\uf071": "θ",
    "\uf072": "ρ",
    "\uf073": "σ",
    "\uf074": "τ",
    "\uf077": "ω",
    "\uf078": "ξ",
    "\uf079": "ψ",
    "\uf07a": "ζ",
    "\uf081": "①",
    "\uf082": "②",
    "\uf083": "③",
    "\uf084": "④",
    "\uf085": "⑤",
    "\uf086": "⑥",
    "\uf087": "⑦",
    "\uf088": "⑧",
    "\uf089": "⑨",
    "\uf08a": "⑩",
    "\uf0a2": "′",
    "\uf0a3": "≤",
    "\uf0a5": "∞",
    "\uf0ab": "↔",
    "\uf0ac": "←",
    "\uf0ad": "↑",
    "\uf0ae": "→",
    "\uf0af": "↓",
    "\uf0b0": "°",
    "\uf0b1": "±",
    "\uf0b2": "″",
    "\uf0b3": "≥",
    "\uf0b4": "×",
    "\uf0b5": "∝",
    "\uf0b6": "∂",
    "\uf0b7": "•",
    "\uf0b8": "÷",
    "\uf0b9": "≠",
    "\uf0ba": "≡",
    "\uf0bb": "≈",
    "\uf0bc": "…",
    "\uf0d0": "∠",
    "\uf0d6": "√",
    "\uf0de": "⇒",
}

_SYMBOL_ASCII_MAP = {
    "D": "Δ",
    "W": "Ω",
    "S": "Σ",
    "P": "Π",
    "F": "Φ",
    "Q": "Θ",
    "a": "α",
    "b": "β",
    "d": "δ",
    "e": "ε",
    "f": "φ",
    "g": "γ",
    "h": "η",
    "j": "φ",
    "l": "λ",
    "m": "μ",
    "p": "π",
    "q": "θ",
    "r": "ρ",
    "s": "σ",
    "t": "τ",
    "w": "ω",
}

_HTML2PDF_SWIFT = r'''
import AppKit
import Foundation
import PDFKit
import WebKit

let args = CommandLine.arguments
guard args.count >= 4 else {
    fputs("Usage: html2pdf <slides|doc|images> <out_pdf> <input...>\n", stderr)
    exit(1)
}

let mode = args[1]
let outPdfPath = args[2]

if mode == "images" {
    let inputs = Array(args.dropFirst(3))
    let doc = PDFDocument()
    for imgPath in inputs {
        guard let image = NSImage(contentsOfFile: imgPath) else {
            fputs("Cannot load image: \(imgPath)\n", stderr)
            continue
        }
        if let page = PDFPage(image: image) {
            doc.insert(page, at: doc.pageCount)
        }
    }
    guard doc.pageCount > 0 else {
        fputs("No valid images to convert\n", stderr)
        exit(1)
    }
    guard doc.write(to: URL(fileURLWithPath: outPdfPath)) else {
        fputs("Failed to write PDF: \(outPdfPath)\n", stderr)
        exit(1)
    }
    print("{\"ok\": true, \"pages\": \(doc.pageCount)}")
    exit(0)
}

let htmlPath = args[3]
let htmlURL = URL(fileURLWithPath: htmlPath)
let dirURL = htmlURL.deletingLastPathComponent()

var html = try String(contentsOf: htmlURL, encoding: .utf8)
let overrideCSS: String
if mode == "slides" {
    overrideCSS = """
    <style type="text/css">
    html, body { margin: 0 !important; padding: 0 !important; background: #ffffff !important; }
    div.slide {
      margin: 0 !important;
      padding: 0 !important;
      box-shadow: none !important;
      -webkit-box-shadow: none !important;
      border: none !important;
      overflow: hidden !important;
    }
    div.loading-slide { display: none !important; }
    </style>
    """
} else {
    overrideCSS = """
    <style type="text/css">
    html, body {
      margin: 0 !important;
      padding: 36px 42px !important;
      background: #ffffff !important;
      box-sizing: border-box !important;
      width: 595px !important;
      font-family: -apple-system, "PingFang SC", "Songti SC", "Helvetica Neue", serif;
      line-height: 1.55;
      word-wrap: break-word;
    }
    img { max-width: 100% !important; height: auto !important; }
    pre, code { white-space: pre-wrap !important; word-break: break-word !important; }
    </style>
    """
}

if let range = html.range(of: "</head>", options: .caseInsensitive) {
    html.insert(contentsOf: overrideCSS, at: range.lowerBound)
} else {
    html = overrideCSS + html
}

let patchedURL = dirURL.appendingPathComponent("_mac_agent_render.html")
try html.write(to: patchedURL, atomically: true, encoding: .utf8)

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)

class Exporter: NSObject, WKNavigationDelegate {
    let webView: WKWebView
    let finalDoc = PDFDocument()
    var pageRects: [CGRect] = []
    var currentIdx = 0

    override init() {
        let config = WKWebViewConfiguration()
        config.preferences.setValue(true, forKey: "allowFileAccessFromFileURLs")
        let initWidth: CGFloat = (mode == "slides") ? 720 : 595
        let initHeight: CGFloat = (mode == "slides") ? 540 : 842
        self.webView = WKWebView(frame: CGRect(x: 0, y: 0, width: initWidth, height: initHeight), configuration: config)
        super.init()
        self.webView.navigationDelegate = self
    }

    func start() {
        webView.loadFileURL(patchedURL, allowingReadAccessTo: dirURL)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let delay: Double = (mode == "slides") ? 1.2 : 0.6
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
            self.measureAndExport()
        }
    }

    func measureAndExport() {
        if mode == "slides" {
            let js = """
            Array.from(document.querySelectorAll('div.slide')).map(el => {
                const r = el.getBoundingClientRect();
                return { x: r.left + window.scrollX, y: r.top + window.scrollY, w: r.width, h: r.height };
            });
            """
            webView.evaluateJavaScript(js) { result, error in
                if let error = error {
                    fputs("JS error: \(error)\n", stderr)
                    exit(1)
                }
                if let items = result as? [[String: Any]], !items.isEmpty {
                    self.pageRects = items.map { d in
                        CGRect(
                            x: (d["x"] as? Double) ?? 0,
                            y: (d["y"] as? Double) ?? 0,
                            width: max(1, (d["w"] as? Double) ?? 720),
                            height: max(1, (d["h"] as? Double) ?? 540)
                        )
                    }
                    let maxW = self.pageRects.map { $0.maxX }.max() ?? 720
                    let maxH = self.pageRects.map { $0.maxY }.max() ?? 540
                    self.webView.frame = CGRect(x: 0, y: 0, width: maxW, height: maxH)
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                        self.exportNext()
                    }
                } else {
                    self.measureDocPages()
                }
            }
        } else {
            measureDocPages()
        }
    }

    func measureDocPages() {
        let js = "({ w: Math.max(document.documentElement.scrollWidth, 595), h: Math.max(document.documentElement.scrollHeight, document.body.scrollHeight, 100) })"
        webView.evaluateJavaScript(js) { result, error in
            if let error = error {
                fputs("JS error: \(error)\n", stderr)
                exit(1)
            }
            let dict = result as? [String: Any] ?? [:]
            let w = CGFloat((dict["w"] as? Double) ?? 595.0)
            let totalH = CGFloat((dict["h"] as? Double) ?? 842.0)
            let pageH: CGFloat = 842.0
            self.webView.frame = CGRect(x: 0, y: 0, width: w, height: max(totalH, pageH))
            var y: CGFloat = 0
            var rects: [CGRect] = []
            while y < totalH {
                let h = min(pageH, totalH - y)
                rects.append(CGRect(x: 0, y: y, width: w, height: max(h, 1)))
                y += pageH
            }
            if rects.isEmpty {
                rects.append(CGRect(x: 0, y: 0, width: w, height: pageH))
            }
            self.pageRects = rects
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                self.exportNext()
            }
        }
    }

    func exportNext() {
        if currentIdx >= pageRects.count {
            finish()
            return
        }
        let cfg = WKPDFConfiguration()
        cfg.rect = pageRects[currentIdx]
        webView.createPDF(configuration: cfg) { result in
            switch result {
            case .success(let data):
                if let pageDoc = PDFDocument(data: data), let page = pageDoc.page(at: 0) {
                    self.finalDoc.insert(page, at: self.finalDoc.pageCount)
                }
                self.currentIdx += 1
                self.exportNext()
            case .failure(let err):
                fputs("PDF export failed on page \(self.currentIdx + 1): \(err)\n", stderr)
                exit(1)
            }
        }
    }

    func finish() {
        let outURL = URL(fileURLWithPath: outPdfPath)
        guard finalDoc.write(to: outURL) else {
            fputs("Failed to write PDF: \(outPdfPath)\n", stderr)
            exit(1)
        }
        try? FileManager.default.removeItem(at: patchedURL)
        print("{\"ok\": true, \"pages\": \(finalDoc.pageCount)}")
        exit(0)
    }
}

let exporter = Exporter()
exporter.start()
app.run()
'''

_VISION_OCR_SWIFT = r'''
import AppKit
import Foundation
import ImageIO
import PDFKit
import Vision

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: vision_ocr <image_or_pdf_path> [page_spec]\n", stderr)
    exit(1)
}

let inputPath = args[1]
let pageSpec = args.count >= 3 ? args[2] : ""
let inputURL = URL(fileURLWithPath: inputPath)

func recognizeText(cgImage: CGImage) throws -> String {
    var recognized: [String] = []
    var reqError: Error?
    let request = VNRecognizeTextRequest { req, err in
        if let err = err {
            reqError = err
            return
        }
        guard let obs = req.results as? [VNRecognizedTextObservation] else { return }
        for item in obs {
            if let top = item.topCandidates(1).first {
                recognized.append(top.string)
            }
        }
    }
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    request.recognitionLanguages = ["zh-Hans", "zh-Hant", "ja-JP", "en-US"]
    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try handler.perform([request])
    if let err = reqError {
        throw err
    }
    return recognized.joined(separator: "\n")
}

func parsePageSpec(_ spec: String, total: Int, defaultMax: Int = 20) -> [Int] {
    let trimmed = spec.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty {
        return Array(1...min(total, defaultMax))
    }
    var pages: [Int] = []
    var seen = Set<Int>()
    for part in trimmed.split(separator: ",") {
        let token = part.trimmingCharacters(in: .whitespaces)
        if token.contains("-") {
            let bounds = token.split(separator: "-", maxSplits: 1)
            if bounds.count == 2, let a = Int(bounds[0]), let b = Int(bounds[1]) {
                let lo = max(1, min(a, b))
                let hi = min(total, max(a, b))
                if lo <= hi {
                    for p in lo...hi where !seen.contains(p) {
                        seen.insert(p)
                        pages.append(p)
                    }
                }
            }
        } else if let p = Int(token), p >= 1 && p <= total && !seen.contains(p) {
            seen.insert(p)
            pages.append(p)
        }
    }
    return pages
}

func renderPDFPage(_ page: PDFPage, scale: CGFloat = 2.0) -> CGImage? {
    let bounds = page.bounds(for: .mediaBox)
    let w = max(1, Int(bounds.width * scale))
    let h = max(1, Int(bounds.height * scale))
    guard let cs = CGColorSpace(name: CGColorSpace.sRGB),
          let ctx = CGContext(
              data: nil,
              width: w,
              height: h,
              bitsPerComponent: 8,
              bytesPerRow: 0,
              space: cs,
              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
          ) else {
        return nil
    }
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    ctx.scaleBy(x: scale, y: scale)
    ctx.translateBy(x: -bounds.origin.x, y: -bounds.origin.y)
    page.draw(with: .mediaBox, to: ctx)
    return ctx.makeImage()
}

func emitJSON(_ obj: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
       let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

do {
    if inputURL.pathExtension.lowercased() == "pdf" {
        guard let doc = PDFDocument(url: inputURL) else {
            emitJSON(["ok": false, "error": "Cannot open PDF file"])
            exit(1)
        }
        let total = doc.pageCount
        let selected = parsePageSpec(pageSpec, total: total)
        var sections: [String] = []
        for p in selected {
            guard let page = doc.page(at: p - 1), let cg = renderPDFPage(page) else { continue }
            let txt = try recognizeText(cgImage: cg)
            if !txt.isEmpty {
                sections.append("--- Page \(p) ---\n\(txt)")
            }
        }
        emitJSON([
            "ok": true,
            "total_pages": total,
            "ocr_pages": selected,
            "text": sections.joined(separator: "\n\n"),
        ])
    } else {
        guard let src = CGImageSourceCreateWithURL(inputURL as CFURL, nil),
              let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
            emitJSON(["ok": false, "error": "Cannot load image file"])
            exit(1)
        }
        let txt = try recognizeText(cgImage: cg)
        emitJSON(["ok": true, "text": txt])
    }
} catch {
    emitJSON(["ok": false, "error": "\(error)"])
    exit(1)
}
'''


def fix_quicklook_html(raw_html):
    """Fix missing Symbol / Wingdings PUA glyphs in macOS QuickLook exports of Windows Office decks."""
    html = raw_html
    for pua, uni in _SYMBOL_PUA_MAP.items():
        if pua in html:
            html = html.replace(pua, uni)

    sym_classes = {
        cls
        for cls, fam in re.findall(r"\.(s\d+)\.[^}]*font-family:([^;}]+)", html)
        if "symbol" in fam.lower()
    }
    for cls in sym_classes:
        pat = re.compile(rf'(<span class="{cls}">)([^<]*)(</span>)')

        def _repl(m):
            txt = m.group(2)
            # Replace only standalone single-letter symbols outside HTML entities (preserves words like cos/sin).
            pieces = re.split(r"(&[A-Za-z0-9#]+;)", txt)
            for idx in range(0, len(pieces), 2):
                pieces[idx] = re.sub(
                    r"(?<![A-Za-z])([A-Za-z])(?![A-Za-z])",
                    lambda mm: _SYMBOL_ASCII_MAP.get(mm.group(1), mm.group(1)),
                    pieces[idx],
                )
            return m.group(1) + "".join(pieces) + m.group(3)

        html = pat.sub(_repl, html)

    html = re.sub(
        r'font-family:\s*"(?:Symbol|Wingdings(?: 2)?)"',
        'font-family:"Times New Roman", "Songti SC", "PingFang SC", serif',
        html,
    )
    return html


def extract_slides_text_from_quicklook_html(raw_html):
    """Extract per-slide text from QuickLook-exported Preview.html."""
    fixed = fix_quicklook_html(raw_html)
    parts = re.split(r'<div class="slide"[^>]*>', fixed)
    if len(parts) <= 1:
        cleaned = re.sub(r"(?is)<(head|style|script)[^>]*>.*?</\1>", " ", fixed)
        cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
        return re.sub(r"\s+", " ", _html.unescape(cleaned)).strip()
    slides = []
    for idx, chunk in enumerate(parts[1:], 1):
        chunk = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", chunk)
        chunk = re.sub(r"(?is)</(p|div|li|tr)>", "\n", chunk)
        chunk = re.sub(r"(?s)<[^>]+>", " ", chunk)
        chunk = _html.unescape(chunk)
        lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in chunk.splitlines()]
        # Filter boilerplate navigation button text found in legacy Chinese slide decks
        filtered = [ln for ln in lines if ln and ln not in ("返 回", "上 页", "下 页", "首 页", "返回", "上页", "下页")]
        if filtered:
            slides.append(f"=== Slide {idx} ===\n" + "\n".join(filtered))
    return "\n\n".join(slides)


def ensure_swift_helper(name, source):
    """Compile and cache a macOS Swift helper binary by source content hash under ~/.local-file-agent/bin/."""
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:10]
    os.makedirs(HELPER_BIN_DIR, exist_ok=True)
    bin_path = os.path.join(HELPER_BIN_DIR, f"{name}-{digest}")
    if os.path.isfile(bin_path) and os.access(bin_path, os.X_OK):
        return bin_path

    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise RuntimeError("Missing swiftc (run `xcode-select --install`, or install LibreOffice)")

    # Remove older cached binaries with the same helper name
    try:
        for entry in os.listdir(HELPER_BIN_DIR):
            if entry.startswith(f"{name}-") and entry != os.path.basename(bin_path):
                try:
                    os.remove(os.path.join(HELPER_BIN_DIR, entry))
                except OSError:
                    pass
    except OSError:
        pass

    workdir = tempfile.mkdtemp(prefix=f"mac-agent-{name}-")
    try:
        src_path = os.path.join(workdir, f"{name}.swift")
        tmp_bin = os.path.join(workdir, name)
        with open(src_path, "w", encoding="utf-8") as fh:
            fh.write(source)
        proc = subprocess.run(
            [swiftc, "-O", src_path, "-o", tmp_bin],
            timeout=120,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or not os.path.isfile(tmp_bin):
            tail = (proc.stderr or proc.stdout or "")[-400:]
            raise RuntimeError(f"Failed to compile macOS native helper {name}: {tail}")
        os.chmod(tmp_bin, 0o755)
        shutil.move(tmp_bin, bin_path)
        return bin_path
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run_quicklook_preview(src_path, out_dir, timeout=90):
    """Run macOS native qlmanage to generate a .qlpreview bundle and return Preview.html path."""
    ql = shutil.which("qlmanage")
    if not ql:
        raise RuntimeError("Missing qlmanage; cannot run macOS native QuickLook export")
    proc = subprocess.run(
        [ql, "-o", out_dir, "-p", src_path],
        timeout=timeout,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-300:]
        raise RuntimeError(f"QuickLook rendering failed: {tail}")
    for entry in os.listdir(out_dir):
        if entry.endswith(".qlpreview"):
            preview_html = os.path.join(out_dir, entry, "Preview.html")
            if os.path.isfile(preview_html):
                return preview_html
    raise RuntimeError("QuickLook did not generate Preview.html (format may be unsupported)")


def markdown_to_html(md_text, title=""):
    """Zero-dependency Markdown -> styled HTML renderer for native WebKit PDF / HTML conversion."""
    def _inline(seg):
        code_slots = []

        def _stash_code(m):
            code_slots.append(f"<code>{_html.escape(m.group(1))}</code>")
            return f"\x00CODE{len(code_slots) - 1}\x00"

        s = re.sub(r"`([^`\n]+)`", _stash_code, seg)
        s = _html.escape(s)
        s = re.sub(r"\*\*([^\n*]+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"__([^\n_]+?)__", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<!\*)\*([^\n*]+?)\*(?!\*)", r"<em>\1</em>", s)
        s = re.sub(
            r"\[([^\]]+)\]\((https?://[^)\s]+|mailto:[^)\s]+)\)",
            r'<a href="\2">\1</a>',
            s,
        )
        for idx, code_html in enumerate(code_slots):
            s = s.replace(f"\x00CODE{idx}\x00", code_html)
        return s

    lines = (md_text or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()
    out = []
    in_code = False
    code_buf = []
    list_tag = None
    para_buf = []

    def _flush_para():
        if para_buf:
            out.append("<p>" + "<br>\n".join(_inline(p) for p in para_buf) + "</p>")
            para_buf.clear()

    def _close_list():
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            _flush_para()
            _close_list()
            if not in_code:
                in_code = True
                code_buf = []
            else:
                out.append("<pre><code>" + _html.escape("\n".join(code_buf)) + "</code></pre>")
                in_code = False
                code_buf = []
            continue
        if in_code:
            code_buf.append(line)
            continue
        if not stripped:
            _flush_para()
            _close_list()
            continue
        m_h = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if m_h:
            _flush_para()
            _close_list()
            lvl = len(m_h.group(1))
            out.append(f"<h{lvl}>{_inline(m_h.group(2).strip())}</h{lvl}>")
            continue
        if re.match(r"^(?:---+|\*\*\*+|___+)$", stripped):
            _flush_para()
            _close_list()
            out.append("<hr>")
            continue
        m_q = re.match(r"^>\s?(.*)$", stripped)
        if m_q:
            _flush_para()
            _close_list()
            out.append(f"<blockquote>{_inline(m_q.group(1))}</blockquote>")
            continue
        m_ul = re.match(r"^[-*+]\s+(.+)$", stripped)
        if m_ul:
            _flush_para()
            if list_tag != "ul":
                _close_list()
                list_tag = "ul"
                out.append("<ul>")
            out.append(f"<li>{_inline(m_ul.group(1))}</li>")
            continue
        m_ol = re.match(r"^\d+\.\s+(.+)$", stripped)
        if m_ol:
            _flush_para()
            if list_tag != "ol":
                _close_list()
                list_tag = "ol"
                out.append("<ol>")
            out.append(f"<li>{_inline(m_ol.group(1))}</li>")
            continue
        _close_list()
        para_buf.append(stripped)

    if in_code and code_buf:
        out.append("<pre><code>" + _html.escape("\n".join(code_buf)) + "</code></pre>")
    _flush_para()
    _close_list()

    safe_title = _html.escape(title or "Document")
    body = "\n".join(out)
    return (
        "<!doctype html>\n<html><head><meta charset=\"utf-8\">"
        f"<title>{safe_title}</title>"
        "<style>"
        "body{max-width:760px;margin:36px auto;padding:0 24px;"
        "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans','Helvetica Neue',sans-serif;"
        "font-size:15px;line-height:1.68;color:#1f2328;}"
        "h1,h2,h3{margin-top:1.4em;margin-bottom:0.5em;line-height:1.3;}"
        "h1{border-bottom:1px solid #d0d7de;padding-bottom:0.25em;}"
        "pre{background:#f6f8fa;padding:12px 14px;border-radius:6px;overflow-x:auto;}"
        "code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:0.92em;background:#f6f8fa;padding:1px 4px;border-radius:4px;}"
        "pre code{background:none;padding:0;}"
        "blockquote{margin:1em 0;padding:0 1em;color:#57606a;border-left:3px solid #d0d7de;}"
        "hr{border:none;border-top:1px solid #d0d7de;margin:1.5em 0;}"
        "ul,ol{padding-left:1.6em;}"
        "</style></head><body>\n"
        f"{body}\n</body></html>\n"
    )


def native_convert_to_pdf(src_path, dst_path, timeout=240):
    """Zero-LibreOffice PDF conversion via macOS native QuickLook/textutil + WebKit/PDFKit."""
    ext = os.path.splitext(src_path)[1].lstrip(".").lower()
    helper = ensure_swift_helper("mac-agent-html2pdf", _HTML2PDF_SWIFT)
    workdir = tempfile.mkdtemp(prefix="mac-agent-pdf-")
    try:
        if ext in ("ppt", "pptx"):
            preview_html = run_quicklook_preview(src_path, workdir, timeout=min(120, timeout))
            with open(preview_html, "r", encoding="utf-8", errors="replace") as fh:
                fixed = fix_quicklook_html(fh.read())
            fixed_path = os.path.join(os.path.dirname(preview_html), "Preview_fixed.html")
            with open(fixed_path, "w", encoding="utf-8") as fh:
                fh.write(fixed)
            mode = "slides"
            html_input = fixed_path
        elif ext == "html":
            # Stage in a temp workdir before WebKit rendering so we never write _mac_agent_render.html into a read-only or out-of-sandbox source directory.
            with open(src_path, "r", encoding="utf-8", errors="replace") as fh:
                raw_html = fh.read()
            src_dir = os.path.dirname(os.path.realpath(src_path))
            base_href = f"file://{_html.escape(src_dir, quote=True)}/"
            if not re.search(r"<base\b", raw_html, re.I):
                base_tag = f'<base href="{base_href}">'
                if re.search(r"<head\b[^>]*>", raw_html, re.I):
                    raw_html = re.sub(r"(<head\b[^>]*>)", rf"\1{base_tag}", raw_html, count=1, flags=re.I)
                else:
                    raw_html = base_tag + raw_html
            html_input = os.path.join(workdir, "doc.html")
            with open(html_input, "w", encoding="utf-8") as fh:
                fh.write(raw_html)
            mode = "doc"
        elif ext in ("md", "markdown"):
            with open(src_path, "r", encoding="utf-8", errors="replace") as fh:
                md_text = fh.read()
            html_input = os.path.join(workdir, "doc.html")
            with open(html_input, "w", encoding="utf-8") as fh:
                fh.write(markdown_to_html(md_text, title=os.path.splitext(os.path.basename(src_path))[0]))
            mode = "doc"
        elif ext in ("docx", "doc", "rtf", "txt"):
            textutil = shutil.which("textutil")
            if not textutil:
                raise RuntimeError("Missing system textutil utility")
            html_input = os.path.join(workdir, "doc.html")
            proc = subprocess.run(
                [textutil, "-convert", "html", "-output", html_input, src_path],
                timeout=90,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0 or not os.path.isfile(html_input):
                # Fall back to QuickLook for complex .doc/.docx files
                preview_html = run_quicklook_preview(src_path, workdir, timeout=90)
                with open(preview_html, "r", encoding="utf-8", errors="replace") as fh:
                    fixed = fix_quicklook_html(fh.read())
                html_input = os.path.join(os.path.dirname(preview_html), "Preview_fixed.html")
                with open(html_input, "w", encoding="utf-8") as fh:
                    fh.write(fixed)
            mode = "doc"
        else:
            raise ValueError(f"Native PDF conversion does not support .{ext}")

        os.makedirs(os.path.dirname(dst_path) or ".", exist_ok=True)
        proc = subprocess.run(
            [helper, mode, dst_path, html_input],
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0 or not os.path.isfile(dst_path):
            tail = (proc.stderr or proc.stdout or "")[-300:]
            raise RuntimeError(f"PDF export failed: {tail}")
        pages = None
        for line in reversed(proc.stdout.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    pages = json.loads(line).get("pages")
                    break
                except json.JSONDecodeError:
                    pass
        return {"ok": True, "engine": "macos_native", "pages": pages}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def native_textutil_convert(src_path, dst_path, dst_ext, timeout=90):
    """Convert between docx / doc / rtf / txt / html using macOS native textutil."""
    textutil = shutil.which("textutil")
    if not textutil:
        raise RuntimeError("Missing system textutil utility")
    os.makedirs(os.path.dirname(dst_path) or ".", exist_ok=True)
    proc = subprocess.run(
        [textutil, "-convert", dst_ext, "-output", dst_path, src_path],
        timeout=timeout,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not os.path.isfile(dst_path):
        tail = (proc.stderr or proc.stdout or "")[-300:]
        raise RuntimeError(f"textutil conversion failed: {tail}")
    return {"ok": True, "engine": "textutil"}


def native_images_to_pdf(image_paths, dst_path, timeout=120):
    """Merge multiple images (HEIC/PNG/JPG/TIFF) into a multi-page PDF."""
    helper = ensure_swift_helper("mac-agent-html2pdf", _HTML2PDF_SWIFT)
    os.makedirs(os.path.dirname(dst_path) or ".", exist_ok=True)
    proc = subprocess.run(
        [helper, "images", dst_path] + list(image_paths),
        timeout=timeout,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not os.path.isfile(dst_path):
        tail = (proc.stderr or proc.stdout or "")[-300:]
        raise RuntimeError(f"Failed to combine images into PDF: {tail}")
    pages = len(image_paths)
    for line in reversed(proc.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                pages = json.loads(line).get("pages", pages)
                break
            except json.JSONDecodeError:
                pass
    return {"ok": True, "engine": "macos_native", "pages": pages}


def native_vision_ocr(path, page_spec="", timeout=180):
    """Run offline multilingual OCR on an image or scanned PDF via macOS Apple Vision."""
    helper = ensure_swift_helper("mac-agent-ocr", _VISION_OCR_SWIFT)
    cmd = [helper, path]
    if page_spec:
        cmd.append(str(page_spec))
    proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
    raw = (proc.stdout or "").strip()
    data = None
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                pass
    if proc.returncode != 0 or not isinstance(data, dict) or not data.get("ok"):
        err = (data or {}).get("error") if isinstance(data, dict) else ""
        tail = err or (proc.stderr or raw)[-300:] or "Vision OCR failed"
        raise RuntimeError(tail)
    return data


_WEB_RENDER_SWIFT = r'''
import AppKit
import Darwin
import Foundation
import WebKit

let args = CommandLine.arguments
guard args.count >= 2, let targetURL = URL(string: args[1]) else {
    fputs("Usage: webrender <url> [wait_seconds] [accept_language]\n", stderr)
    exit(1)
}
let waitSec = args.count >= 3 ? (Double(args[2]) ?? 1.8) : 1.8
let acceptLang = args.count >= 4 ? args[3] : "en-US,en;q=0.9"

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)

func emitJSON(_ obj: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
       let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

func allowsWebNavigation(_ url: URL?) -> Bool {
    guard let url = url, ["http", "https"].contains(url.scheme?.lowercased() ?? ""),
          let rawHost = url.host else { return false }
    let host = rawHost.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]."))
    let local = ["localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
                 "local", "internal", "home.arpa", "metadata.google.internal", "metadata.goog", "metadata"]
    if local.contains(where: { host == $0 || host.hasSuffix("." + $0) }) { return false }

    // Parse abbreviated, octal and hexadecimal IPv4 literals as well as dotted decimal.
    var address = in_addr()
    if inet_aton(host, &address) == 1 {
        let ip = UInt32(bigEndian: address.s_addr)
        let a = ip >> 24, b = (ip >> 16) & 255
        switch (a, b) {
        case (0, _), (10, _), (100, 64...127), (127, _), (169, 254),
             (172, 16...31), (192, 168), (198, 18...19), (224..., _):
            return false
        default:
            return ![0xc00000, 0xc00002, 0xc63364, 0xcb0071].contains(ip >> 8)
        }
    }
    if host.contains(":") {
        // Only global unicast IPv6, excluding documentation and mapped IPv4.
        var bytes = [UInt8](repeating: 0, count: 16)
        return inet_pton(AF_INET6, host, &bytes) == 1 && bytes[0] & 0xe0 == 0x20
            && !bytes.starts(with: [0x20, 0x01, 0x0d, 0xb8])
    }
    return host.contains(".") && !host.contains("%")
}

class PageRenderer: NSObject, WKNavigationDelegate {
    let webView: WKWebView
    let targetURL: URL
    let waitSec: Double
    var finished = false

    init(url: URL, waitSec: Double) {
        self.targetURL = url.isFileURL ? url.resolvingSymlinksInPath() : url
        self.waitSec = waitSec
        let cfg = WKWebViewConfiguration()
        if targetURL.isFileURL {
            cfg.preferences.setValue(true, forKey: "allowFileAccessFromFileURLs")
        }
        self.webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 1280, height: 900), configuration: cfg)
        self.webView.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15"
        super.init()
        self.webView.navigationDelegate = self
    }

    func start() {
        if targetURL.isFileURL {
            webView.loadFileURL(targetURL, allowingReadAccessTo: targetURL.deletingLastPathComponent())
        } else {
            var req = URLRequest(url: targetURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 18)
            req.setValue(acceptLang, forHTTPHeaderField: "Accept-Language")
            webView.load(req)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 12.0) {
            if !self.finished {
                self.extractAndExit()
            }
        }
    }

    func blockNavigation(_ url: URL?) -> Never {
        finished = true
        webView.stopLoading()
        let target = url?.host ?? url?.scheme ?? "unknown target"
        emitJSON(["ok": false, "error": "Blocked unsafe navigation to \(target)"])
        exit(2)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = navigationAction.request.url
        guard targetURL.isFileURL || allowsWebNavigation(url) else {
            decisionHandler(.cancel)
            if navigationAction.targetFrame?.isMainFrame == true { blockNavigation(url) }
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
        if !targetURL.isFileURL, let url = webView.url, !allowsWebNavigation(url) {
            blockNavigation(url)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + self.waitSec) {
            if !self.finished {
                self.extractAndExit()
            }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if !finished {
            finished = true
            emitJSON(["ok": false, "error": error.localizedDescription])
            exit(1)
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if !finished {
            finished = true
            emitJSON(["ok": false, "error": "WebKit content process terminated"])
            exit(1)
        }
    }

    func extractAndExit() {
        finished = true
        let js = """
        (() => {
            const title = (document.title || '').trim();
            const href = window.location.href || '';
            const mainEl = document.querySelector('main, article, [role="main"]') || document.body;
            let text = mainEl ? (mainEl.innerText || '') : '';
            if (text.trim().length < 80 && document.body) {
                text = document.body.innerText || '';
            }
            const seen = new Set();
            const links = [];
            for (const a of document.querySelectorAll('a[href]')) {
                const u = a.href || '';
                if (!u.startsWith('http://') && !u.startsWith('https://')) continue;
                if (seen.has(u)) continue;
                const t = (a.innerText || a.getAttribute('title') || '').replace(/\\s+/g, ' ').trim();
                if (!t) continue;
                seen.add(u);
                links.push({ text: t.slice(0, 120), url: u });
                if (links.length >= 40) break;
            }
            return JSON.stringify({ ok: true, title, url: href, text, links });
        })();
        """
        webView.evaluateJavaScript(js) { res, err in
            if let jsonStr = res as? String {
                print(jsonStr)
                exit(0)
            }
            emitJSON(["ok": false, "error": err?.localizedDescription ?? "JS extraction failed"])
            exit(1)
        }
    }
}

let renderer = PageRenderer(url: targetURL, waitSec: waitSec)
renderer.start()
app.run()
'''


def native_render_webpage(url, wait_sec=1.8, timeout=25, accept_lang=""):
    """Render a JS/SPA webpage headlessly via macOS native WKWebView and extract text and links."""
    helper = ensure_swift_helper("mac-agent-webrender", _WEB_RENDER_SWIFT)
    command = [helper, url, str(wait_sec)]
    if accept_lang:
        command.append(accept_lang)
    proc = subprocess.run(
        command,
        timeout=timeout,
        capture_output=True,
        text=True,
    )
    raw = (proc.stdout or "").strip()
    data = None
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                pass
    if proc.returncode != 0 or not isinstance(data, dict) or not data.get("ok"):
        err = (data or {}).get("error") if isinstance(data, dict) else ""
        if proc.returncode == 2 and err:
            raise PermissionError(err)
        tail = err or (proc.stderr or raw)[-300:] or "WebKit rendering failed"
        raise RuntimeError(tail)
    return data
