"""Offline files tests."""

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from agent_case import AgentCase


class TestFiles(AgentCase):
    def test_cancelled_undo_leaves_last_write_reversible(self):
        with patch.object(self.a.workspace, "_ask", side_effect=[True, False, True]):
            result = self.a.tools.execute_tool("write_file", {"path": "memo.txt", "content": "private body"})
            self.assertTrue(result["ok"])
            self.assertTrue(self.a.workspace._undo_last()["cancelled"])
            self.assertTrue(os.path.isfile(os.path.join(self.tmpdir, "memo.txt")))
            self.assertTrue(self.a.workspace._undo_last()["ok"])
        self.assertTrue(os.path.isfile(os.path.join(self.a.runtime.trash_dir, "memo.txt")))
        with open(self.a.runtime.audit_log, encoding="utf-8") as log:
            records = [json.loads(line) for line in log]
        self.assertEqual([r["confirmed"] for r in records], [True, False, True])
        self.assertEqual(records[1]["args"], records[2]["args"])
        self.assertNotIn("private body", str(records))

    def test_noninteractive_tool_cancellations_are_audited_before_mutation(self):
        self.a.session.non_interactive = True
        with open(os.path.join(self.tmpdir, "a.txt"), "w") as fh:
            fh.write("original")
        calls = [
            ("copy_file", {"src": "a.txt", "dst": "b.txt"}),
            ("move_file", {"src": "a.txt", "dst": "b.txt"}),
            ("delete_file", {"path": "a.txt"}),
            ("regex_replace", {"path": "a.txt", "pattern": "original", "replacement": "edited"}),
            ("create_archive", {"files": ["a.txt"], "output": "out.zip"}),
            ("convert_file", {"src": "a.txt", "dst": "a.pdf"}),
            ("apple_notes", {"action": "create", "title": "test"}),
            ("mac_system_control", {"action": "sleep"}),
        ]
        with patch("subprocess.run") as run:
            for tool, args in calls:
                with self.subTest(tool=tool):
                    self.assertTrue(self.a.tools.execute_tool(tool, args)["cancelled"])
            run.assert_not_called()
        with open(self.a.runtime.audit_log, encoding="utf-8") as log:
            records = [json.loads(line) for line in log]
        self.assertEqual([r["tool"] for r in records], [name for name, _ in calls])
        self.assertTrue(all(not r["confirmed"] and r["result"]["cancelled"] for r in records))
        self.assertCountEqual(os.listdir(self.tmpdir), ["audit.log", "a.txt"])
        with open(os.path.join(self.tmpdir, "a.txt")) as fh:
            self.assertEqual(fh.read(), "original")

    def test_move_into_self_rejected(self):
        sub = os.path.join(self.tmpdir, "folder")
        os.makedirs(sub)
        res = self.a.tools.execute_tool("move_file", {"src": "folder", "dst": "folder/inside"})
        self.assertIn("error", res)

    def test_search_text_matches_script_filename(self):
        script = os.path.join(self.tmpdir, "clean_cache_demo.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("print('ok')\n")
        res = self.a.tools.execute_tool("search_text", {"query": "clean_cache_demo", "fallback_web": False})
        self.assertTrue(res["local_found"])
        self.assertIn("clean_cache_demo.py", res["matches"])

    def test_search_text_auto_web_fallback_when_local_missing(self):
        fake_web = {
            "ok": True,
            "engine": "bing_cn",
            "results": [{"title": "GitHub Script", "url": "https://github.com/example/script", "snippet": "demo"}],
            "count": 1,
            "opened_in_browser": True,
            "opened_url": "https://github.com/example/script",
        }
        with patch.object(self.a.tools.handlers, "_tool_search_web", return_value=fake_web) as mock_web:
            res = self.a.tools.execute_tool("search_text", {"query": "nonexistent_xyz_script_999", "open_first": True})
        self.assertFalse(res["local_found"])
        self.assertEqual(res["total"], 0)
        self.assertIn("web_fallback", res)
        self.assertTrue(res["web_fallback"]["opened_in_browser"])
        mock_web.assert_called_once()

    def test_spotlight_search_builds_mdfind_query_and_sorts_results(self):
        f1 = os.path.join(self.tmpdir, "older.pdf")
        f2 = os.path.join(self.tmpdir, "newer.pdf")
        with open(f1, "w") as fh:
            fh.write("a")
        with open(f2, "w") as fh:
            fh.write("b")
        os.utime(f1, (1700000000, 1700000000))
        os.utime(f2, (1700005000, 1700005000))

        captured = {}
        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return unittest.mock.MagicMock(returncode=0, stdout=f"{f1}\n{f2}\n/Users/x/Library/Caches/noise.pdf\n", stderr="")

        with patch("shutil.which", return_value="/usr/bin/mdfind"), \
             patch("subprocess.run", side_effect=fake_run):
            res = self.a.tools.execute_tool("spotlight_search", {
                "query": "电路",
                "path": self.tmpdir,
                "file_type": "pdf",
                "modified_days": 7,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["matches"][0]["path"], "newer.pdf")
        expr = captured["cmd"][-1]
        self.assertIn('kMDItemFSName == "*.pdf"cd', expr)
        self.assertIn("$time.today(-7)", expr)

    def test_search_text_regex_filename_and_content_with_lines(self):
        p1 = os.path.join(self.tmpdir, "week03_lab.py")
        p2 = os.path.join(self.tmpdir, "notes.txt")
        with open(p1, "w", encoding="utf-8") as fh:
            fh.write("def solve_42():\n    return 42\n")
        with open(p2, "w", encoding="utf-8") as fh:
            fh.write("Release v3.12.4 is out\nNo match here\n")

        # Regex filename + content with line numbers (also works without rg via Python fallback)
        with patch("shutil.which", return_value=None):
            res = self.a.tools.execute_tool("search_text", {
                "query": r"v\d+\.\d+\.\d+",
                "regex": True,
                "show_lines": True,
            })
        self.assertTrue(res["local_found"])
        self.assertIn("notes.txt", res["matches"])
        self.assertTrue(any("notes.txt:1:" in ln for ln in res.get("lines", [])))

        res_fn = self.a.tools.execute_tool("search_text", {"query": r"^week\d+_.*\.py$", "regex": True})
        self.assertIn("week03_lab.py", res_fn["matches"])

        # Invalid regex returns clear error
        bad = self.a.tools.execute_tool("search_text", {"query": "[unclosed", "regex": True})
        self.assertIn("Invalid regex syntax", bad["error"])

        # Regex search with zero hits should NOT spam web fallback by default
        with patch.object(self.a.tools.handlers, "_tool_search_web", side_effect=AssertionError("Should not web-fallback on regex")):
            miss = self.a.tools.execute_tool("search_text", {"query": r"^no_such_\d+$", "regex": True})
        self.assertFalse(miss["local_found"])

    def test_spotlight_search_with_regex_filter(self):
        f1 = os.path.join(self.tmpdir, "week01_a.c")
        f2 = os.path.join(self.tmpdir, "readme.md")
        for f in (f1, f2):
            with open(f, "w") as fh:
                fh.write("x")
        with patch("shutil.which", return_value="/usr/bin/mdfind"), \
             patch("subprocess.run", return_value=unittest.mock.MagicMock(returncode=0, stdout=f"{f1}\n{f2}\n", stderr="")):
            res = self.a.tools.execute_tool("spotlight_search", {
                "path": self.tmpdir,
                "regex": r"^week\d+_.*\.c$",
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["matches"][0]["path"], "week01_a.c")

    def test_regex_replace_content_and_batch_rename(self):
        doc = os.path.join(self.tmpdir, "config.md")
        with open(doc, "w", encoding="utf-8") as fh:
            fh.write("link: http://example.com/a\nlink: http://example.com/b\n")

        dry = self.a.tools.execute_tool("regex_replace", {
            "path": "config.md",
            "pattern": r"http://(\S+)",
            "replacement": r"https://\1",
            "dry_run": True,
        })
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["replacements"], 2)

        with patch.object(self.a.workspace, "_ask", return_value=True):
            done = self.a.tools.execute_tool("regex_replace", {
                "path": "config.md",
                "pattern": r"http://(\S+)",
                "replacement": r"https://\1",
            })
        self.assertTrue(done["ok"])
        self.assertEqual(done["replacements"], 2)
        with open(doc, encoding="utf-8") as fh:
            self.assertIn("https://example.com/b", fh.read())

        ren_dir = os.path.join(self.tmpdir, "photos")
        os.makedirs(ren_dir)
        for n in ("IMG_001.jpg", "IMG_002.jpg", "keep.txt"):
            open(os.path.join(ren_dir, n), "w").close()

        with patch.object(self.a.workspace, "_ask", return_value=True):
            rres = self.a.tools.execute_tool("regex_replace", {
                "path": "photos",
                "mode": "rename",
                "pattern": r"^IMG_(\d+)\.jpg$",
                "replacement": r"photo_\1.jpg",
            })
        self.assertTrue(rres["ok"])
        self.assertEqual(rres["changed"], 2)
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "photo_001.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "photo_002.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(ren_dir, "keep.txt")))

        # Collision detection must abort safely
        col = self.a.tools.execute_tool("regex_replace", {
            "path": "photos",
            "mode": "rename",
            "pattern": r"^photo_\d+\.jpg$",
            "replacement": "same.jpg",
        })
        self.assertIn("collision", col["error"].lower())

    def test_regex_replace_file_glob_filters_names_and_relative_paths(self):
        root = os.path.join(self.tmpdir, "glob")
        os.makedirs(os.path.join(root, "src", "nested"))
        paths = [
            os.path.join(root, "src", "one.py"),
            os.path.join(root, "src", "nested", "two.py"),
            os.path.join(root, "src", "skip.txt"),
            os.path.join(root, "src", "app.swift"),
        ]
        for path in paths:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("TOKEN")

        with patch.object(self.a.workspace, "_ask", return_value=True):
            # Single-segment wildcard does not cross directory boundaries.
            result = self.a.tools.execute_tool("regex_replace", {
                "path": "glob",
                "pattern": "TOKEN",
                "replacement": "ONE",
                "file_glob": " src/*.py ",
            })
            self.assertEqual(result["files_changed"], 1)
            with open(paths[0], encoding="utf-8-sig") as fh:
                self.assertEqual(fh.read(), "ONE")
            with open(paths[1], encoding="utf-8-sig") as fh:
                self.assertEqual(fh.read(), "TOKEN")

            # Recursive ** glob matches nested directories too.
            rec = self.a.tools.execute_tool("regex_replace", {
                "path": "glob",
                "pattern": "TOKEN",
                "replacement": "NESTED",
                "file_glob": "src/**/*.py",
            })
            self.assertEqual(rec["files_changed"], 1)
            with open(paths[1], encoding="utf-8-sig") as fh:
                self.assertEqual(fh.read(), "NESTED")

            # Explicit file_glob also reaches plain-text extensions outside TEXT_EXTS (e.g. .swift).
            swift = self.a.tools.execute_tool("regex_replace", {
                "path": "glob",
                "pattern": "TOKEN",
                "replacement": "SWIFT_OK",
                "file_glob": "*.swift",
            })
            self.assertEqual(swift["files_changed"], 1)
            with open(paths[3], encoding="utf-8-sig") as fh:
                self.assertEqual(fh.read(), "SWIFT_OK")
            with open(paths[2], encoding="utf-8-sig") as fh:
                self.assertEqual(fh.read(), "TOKEN")

        direct = self.a.tools.execute_tool("regex_replace", {
            "path": "glob/src/one.py",
            "pattern": "ONE",
            "replacement": "DIRECT",
            "file_glob": "*.py",
            "dry_run": True,
        })
        self.assertEqual(direct["files_changed"], 1)
        direct_miss = self.a.tools.execute_tool("regex_replace", {
            "path": "glob/src/one.py",
            "pattern": "ONE",
            "replacement": "DIRECT",
            "file_glob": "*.txt",
            "dry_run": True,
        })
        self.assertEqual(direct_miss["files_changed"], 0)
        rejected = self.a.tools.execute_tool("regex_replace", {
            "path": "glob/src",
            "mode": "rename",
            "pattern": "one",
            "replacement": "two",
            "file_glob": "*.py",
        })
        self.assertIn("only in content mode", rejected["error"])

    def test_undo_move_delete_and_batch_rename(self):
        self.a.runtime.audit_log = os.path.join(self.tmpdir, "audit.log")
        self.a.runtime.trash_dir = os.path.join(self.tmpdir, "trash")
        src = os.path.join(self.tmpdir, "note.txt")
        dst = os.path.join(self.tmpdir, "moved.txt")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("hello")

        with patch.object(self.a.workspace, "_ask", return_value=True):
            self.assertTrue(self.a.tools.execute_tool("move_file", {"src": "note.txt", "dst": "moved.txt"})["ok"])
            self.assertTrue(self.a.tools.execute_tool("delete_file", {"path": "moved.txt"})["ok"])
            self.assertFalse(os.path.exists(dst))

            # First /undo restores deleted moved.txt from trash
            u1 = self.a.cli._handle_slash_command("/undo")
            self.assertIn("Undid", u1)
            self.assertTrue(os.path.isfile(dst))

            # Second /undo reverses move_file back to note.txt
            u2 = self.a.cli._handle_slash_command("/undo")
            self.assertIn("Undid", u2)
            self.assertTrue(os.path.isfile(src))
            self.assertFalse(os.path.exists(dst))

            # Batch rename + /undo
            rdir = os.path.join(self.tmpdir, "ren")
            os.makedirs(rdir)
            open(os.path.join(rdir, "a1.txt"), "w").close()
            open(os.path.join(rdir, "a2.txt"), "w").close()
            self.assertTrue(self.a.tools.execute_tool("regex_replace", {
                "path": "ren", "mode": "rename", "pattern": r"^a(\d+)\.txt$", "replacement": r"b\1.txt",
            })["ok"])
            self.assertTrue(os.path.isfile(os.path.join(rdir, "b1.txt")))
            u3 = self.a.cli._handle_slash_command("/undo")
            self.assertIn("Undid batch rename", u3)
            self.assertTrue(os.path.isfile(os.path.join(rdir, "a1.txt")))
            self.assertFalse(os.path.exists(os.path.join(rdir, "b1.txt")))
