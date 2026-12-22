"""Offline documents tests."""

import json
import os
import zipfile
from unittest.mock import Mock, patch

from agent_case import AgentCase
from agent.tools.macos_native import extract_slides_text_from_quicklook_html, fix_quicklook_html


class TestDocuments(AgentCase):
    def test_read_document_checks_size_once_and_respects_ocr_mode(self):
        open(os.path.join(self.tmpdir, "scan.pdf"), "wb").close()
        read = self.a.tools.handlers._tool_read_document
        with patch.object(self.a.tools.handlers, "_extract_pdf_text", return_value=("", 2)) as extract, \
             patch("agent.tools.documents.native_vision_ocr", return_value={"text": "scan", "total_pages": 2}) as ocr:
            with patch("agent.tools.documents.MAX_CONVERT_BYTES", -1):
                self.assertIn("limit", read({"path": "scan"})["error"])
            extract.assert_not_called()
            self.assertIn("No text", read({"path": "scan", "ocr": False})["error"])
            ocr.assert_not_called()
            result = read({"path": "scan", "pages": "2", "ocr": True})
            self.assertEqual((result["content"], result["total_pages"]), ("scan", 2))
            self.assertTrue(result["ocr_used"])
            self.assertTrue(self.a.session.turn_saw_untrusted)
            extract.assert_called_once()
            self.assertEqual(ocr.call_args.kwargs["page_spec"], "2")

    def test_native_conversion_failure_uses_temporary_soffice_output(self):
        open(os.path.join(self.tmpdir, "notes.rtf"), "w").close()

        def convert(cmd, **kwargs):
            with open(os.path.join(cmd[-1], "notes.txt"), "w") as fh:
                fh.write("converted")
            return Mock(returncode=0)

        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("agent.tools.documents.native_textutil_convert", side_effect=ValueError("unsupported")), \
             patch("shutil.which", return_value="soffice"), patch("subprocess.run", side_effect=convert) as run:
            result = self.a.tools.execute_tool("convert_file", {"src": "notes.rtf", "dst": "out/result.txt"})
        self.assertEqual(result["engine"], "libreoffice")
        self.assertFalse(os.path.exists(run.call_args.args[0][-1]))
        with open(os.path.join(self.tmpdir, "out", "result.txt")) as fh:
            self.assertEqual(fh.read(), "converted")

    def test_convert_directory_dst_gives_clear_error(self):
        src = os.path.join(self.tmpdir, "a.txt")
        dst_dir = os.path.join(self.tmpdir, "out")
        os.makedirs(dst_dir)
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("hello")
        res = self.a.tools.execute_tool("convert_file", {"src": "a.txt", "dst": "out"})
        self.assertIn("not just a directory", res.get("error", ""))

    def test_fix_quicklook_html_symbol_and_wingdings_glyphs(self):
        raw = (
            '<style>.s30.s30 {font-family:"Symbol";} .s26.s26 {font-family:"Wingdings";}</style>'
            '<div class="slide"><p><span class="s30">10\uf057 cos\uf06a \uf044 w</span>'
            '<span class="s26">\uf083</span></p><p>下 页</p></div>'
        )
        fixed = fix_quicklook_html(raw)
        self.assertIn("10Ω cosφ Δ ω", fixed)
        self.assertIn("③", fixed)
        self.assertNotIn('"Symbol"', fixed)
        extracted = extract_slides_text_from_quicklook_html(raw)
        self.assertIn("=== Slide 1 ===", extracted)
        self.assertIn("10Ω", extracted)
        self.assertNotIn("下 页", extracted)

    def test_read_pptx_and_xlsx_native_xml(self):
        pptx_path = os.path.join(self.tmpdir, "deck.pptx")
        with zipfile.ZipFile(pptx_path, "w") as zf:
            zf.writestr(
                "ppt/slides/slide1.xml",
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Chapter 1</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
            zf.writestr(
                "ppt/slides/slide2.xml",
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Three Phase Circuits</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            )
            zf.writestr(
                "ppt/notesSlides/notesSlide2.xml",
                '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
                ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<a:p><a:r><a:t>Key exam topic</a:t></a:r></a:p></p:notes>',
            )
        res_ppt = self.a.tools.execute_tool("read_document", {"path": "deck.pptx"})
        self.assertEqual(res_ppt["total_slides"], 2)
        self.assertIn("Chapter 1", res_ppt["content"])
        self.assertIn("Three Phase Circuits", res_ppt["content"])
        self.assertIn("Key exam topic", res_ppt["content"])

        res_ppt2 = self.a.tools.execute_tool("read_document", {"path": "deck.pptx", "slides": "2"})
        self.assertNotIn("Chapter 1", res_ppt2["content"])
        self.assertIn("Three Phase Circuits", res_ppt2["content"])
        self.assertEqual(self.a.tools.execute_tool("read_document", {"path": "deck", "pages": "2"}), res_ppt2)

        xlsx_path = os.path.join(self.tmpdir, "grades.xlsx")
        with zipfile.ZipFile(xlsx_path, "w") as zf:
            zf.writestr(
                "xl/sharedStrings.xml",
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<si><t>Name</t></si><si><t>Score</t></si><si><t>Alice</t></si></sst>',
            )
            zf.writestr(
                "xl/workbook.xml",
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
                ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
            )
            zf.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            )
            zf.writestr(
                "xl/worksheets/sheet1.xml",
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>98</v></c></row>'
                '</sheetData></worksheet>',
            )
        res_xls = self.a.tools.execute_tool("read_document", {"path": "grades.xlsx"})
        self.assertEqual(res_xls["sheets"], ["Results"])
        self.assertIn("Name | Score", res_xls["content"])
        self.assertIn("Alice | 98", res_xls["content"])

    def test_pdf_tools_info_merge_split_and_ocr_fallback(self):
        from pypdf import PdfWriter
        p1 = os.path.join(self.tmpdir, "a.pdf")
        p2 = os.path.join(self.tmpdir, "b.pdf")
        merged = os.path.join(self.tmpdir, "merged.pdf")
        split_out = os.path.join(self.tmpdir, "split.pdf")
        for path, count in ((p1, 2), (p2, 3)):
            w = PdfWriter()
            for _ in range(count):
                w.add_blank_page(width=612, height=792)
            with open(path, "wb") as fh:
                w.write(fh)

        info = self.a.tools.execute_tool("pdf_tools", {"action": "info", "src": "a.pdf"})
        self.assertTrue(info["ok"])
        self.assertEqual(info["pages"], 2)

        with patch.object(self.a.workspace, "_ask", return_value=True):
            mres = self.a.tools.execute_tool("pdf_tools", {"action": "merge", "inputs": ["a.pdf", "b.pdf"], "output": "merged.pdf"})
            self.assertTrue(mres["ok"])
            self.assertEqual(mres["pages"], 5)
            self.assertTrue(os.path.isfile(merged))

            sres = self.a.tools.execute_tool("pdf_tools", {"action": "split", "src": "merged.pdf", "pages": "2-4", "output": "split.pdf"})
            self.assertTrue(sres["ok"])
            self.assertEqual(sres["pages"], 3)
            self.assertTrue(os.path.isfile(split_out))

        # Blank/scanned PDF automatically falls back to Vision OCR
        fake_ocr = {"ok": True, "total_pages": 2, "ocr_pages": [1, 2], "text": "--- Page 1 ---\nScanned text OK"}
        with patch("agent.tools.documents.native_vision_ocr", return_value=fake_ocr) as mock_ocr:
            rpdf = self.a.tools.execute_tool("read_document", {"path": "a.pdf"})
        self.assertTrue(rpdf["ocr_used"])
        self.assertIn("Scanned text OK", rpdf["content"])
        mock_ocr.assert_called_once()

    def test_convert_file_routes_natively_without_libreoffice(self):
        ppt = os.path.join(self.tmpdir, "lecture.ppt")
        with open(ppt, "wb") as fh:
            fh.write(b"fake-ppt")
        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("shutil.which", return_value=None), \
             patch("agent.tools.documents.native_convert_to_pdf", return_value={"ok": True, "engine": "macos_native", "pages": 12}) as mock_conv:
            res = self.a.tools.execute_tool("convert_file", {"src": "lecture.ppt", "dst": "lecture.pdf"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine"], "macos_native")
        self.assertEqual(res["pages"], 12)
        mock_conv.assert_called_once()

    def test_japanese_instant_data_and_ocr_language_support(self):
        from agent.tools.instant_data import fetch_instant_answer
        from agent.tools import macos_native

        # Vision OCR Swift helper includes ja-JP
        self.assertIn('"ja-JP"', macos_native._VISION_OCR_SWIFT)

        def fake_fetch(url, **kwargs):
            if "open.er-api.com/v6/latest/USD" in url:
                return json.dumps({"rates": {"JPY": 152.5, "CNY": 7.25}})
            if "gold-api.com/price/XAU" in url:
                return json.dumps({"price": 3110.34768})
            if "coingecko.com" in url:
                return json.dumps({"bitcoin": {"usd": 90000, "cny": 650000, "jpy": 13725000, "usd_24h_change": 2.1}})
            if "qt.gtimg.cn/q=usTM" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "丰田汽车", "TM.N", "217.22", "212.10", "216.50"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "2026-12-04 16:00:01", "5.12", "2.41", "218.00", "215.00"
                return 'v_usTM="' + "~".join(fields) + '";'
            if "wttr.in/" in url and "lang=ja" in url:
                return json.dumps({
                    "current_condition": [{"temp_C": "13", "FeelsLikeC": "11", "humidity": "85", "windspeedKmph": "10", "lang_ja": [{"value": "小雨"}]}],
                    "nearest_area": [{"areaName": [{"value": "Tokyo"}], "country": [{"value": "Japan"}]}],
                    "weather": [{"mintempC": "9", "maxtempC": "15"}],
                })
            return None

        self.assertIn("Asia/Tokyo", fetch_instant_answer("東京は今何時ですか", fake_fetch))
        self.assertIn("15,250.00 JPY", fetch_instant_answer("100ドルは日本円でいくら？", fake_fetch))
        self.assertIn("円/g", fetch_instant_answer("今日の金価格はいくら？", fake_fetch))
        self.assertIn("JPY", fetch_instant_answer("ビットコインの現在価格は？", fake_fetch))
        self.assertIn("217.22 USD", fetch_instant_answer("トヨタの株価は？", fake_fetch))
        w_ja = fetch_instant_answer("東京の今の天気は？", fake_fetch)
        self.assertIn("13°C", w_ja)
        self.assertIn("小雨", w_ja)
