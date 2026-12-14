"""Offline browser tests."""

import datetime as _dt
import json
import os
import sqlite3
from unittest.mock import patch

from agent_case import AgentCase


class TestBrowser(AgentCase):
    def test_safari_tabs_current_list_switch_close_and_dedup(self):
        fake_tabs_out = (
            "1\t1\t0\tPython Docs\thttps://docs.python.org/3/\n"
            "1\t2\t1\tGitHub Repo\thttps://github.com/kadaberu/Mac_agent\n"
            "1\t3\t0\tGitHub Repo\thttps://github.com/kadaberu/Mac_agent/\n"
            "1\t4\t0\tNews Feed\thttps://news.ycombinator.com/\n"
        )
        with patch.object(self.a.tools.handlers, "_is_safari_running", return_value=True), \
             patch.object(self.a.tools.handlers, "_run_safari_applescript", return_value=("GitHub Repo\thttps://github.com/kadaberu/Mac_agent\n", "")):
            cur = self.a.tools.execute_tool("browser_tabs", {"action": "current"})
            self.assertTrue(cur["ok"])
            self.assertEqual(cur["url"], "https://github.com/kadaberu/Mac_agent")
            # Fast-path current tab (English & Chinese)
            with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")):
                fp_zh = self.a.run_turn("看看当前网页")
                fp_en = self.a.run_turn("current tab")
            self.assertIn("https://github.com/kadaberu/Mac_agent", fp_zh)
            self.assertIn("https://github.com/kadaberu/Mac_agent", fp_en)

        scripts = []
        def fake_as(script, timeout=10):
            scripts.append(script)
            if "repeat with w in windows" in script:
                return fake_tabs_out, ""
            return "", ""

        with patch.object(self.a.tools.handlers, "_is_safari_running", return_value=True), \
             patch.object(self.a.tools.handlers, "_run_safari_applescript", side_effect=fake_as), \
             patch.object(self.a.workspace, "_ask", return_value=True):
            lst = self.a.tools.execute_tool("browser_tabs", {"action": "list", "regex": r"github\.com"})
            self.assertEqual(lst["count"], 2)

            sw = self.a.tools.execute_tool("browser_tabs", {"action": "switch", "query": "Python"})
            self.assertTrue(sw["ok"])
            self.assertIn("tab 1 of window 1", scripts[-1])

            dedup = self.a.tools.execute_tool("browser_tabs", {"action": "close_duplicates"})
            self.assertEqual(dedup["closed"], 1)
            # Active tab #2 must be kept; duplicate #3 closed
            self.assertIn("close tab 3 of window 1", scripts[-1])
            self.assertNotIn("close tab 2 of window 1", scripts[-1])

            cl = self.a.tools.execute_tool("browser_tabs", {"action": "close", "query": "github"})
            self.assertEqual(cl["closed"], 2)
            # Reverse order: tab 3 closed before tab 2
            self.assertLess(scripts[-1].index("close tab 3"), scripts[-1].index("close tab 2"))

    def test_safari_history_sqlite_query_regex_and_open_first(self):
        db_path = os.path.join(self.tmpdir, "History.db")
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE history_items (id INTEGER PRIMARY KEY, url TEXT, visit_count INTEGER)")
        conn.execute("CREATE TABLE history_visits (id INTEGER PRIMARY KEY, history_item INTEGER, title TEXT, visit_time REAL)")
        now_cocoa = _dt.datetime.now().timestamp() - 978307200.0
        conn.execute("INSERT INTO history_items VALUES (1, 'https://docs.python.org/3/library/re.html', 5)")
        conn.execute("INSERT INTO history_items VALUES (2, 'https://arxiv.org/abs/2303.08774', 2)")
        conn.execute("INSERT INTO history_visits VALUES (1, 1, 're — Regular expression operations', ?)", (now_cocoa - 3600,))
        conn.execute("INSERT INTO history_visits VALUES (2, 2, 'GPT-4 Technical Report', ?)", (now_cocoa - 10 * 86400,))
        conn.commit()
        conn.close()

        self.a.tools.handlers.safari_history_db = db_path
        r1 = self.a.tools.execute_tool("browser_history", {"query": "regular expression", "days": 2})
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["count"], 1)
        self.assertIn("library/re.html", r1["results"][0]["url"])

        with patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")) as mock_open:
            r2 = self.a.tools.execute_tool("browser_history", {"regex": r"arxiv\.org/abs/\d+", "open_first": True})
        self.assertEqual(r2["count"], 1)
        self.assertEqual(r2["opened_url"], "https://arxiv.org/abs/2303.08774")
        mock_open.assert_called_once()

    def test_bookmarks_fuzzy_open_delete_and_current_page_fetch(self):
        bm_file = os.path.join(self.tmpdir, "bookmarks.json")
        with patch("agent.tools.browser.BOOKMARKS_FILE", bm_file), \
             patch.object(self.a.tools.handlers, "_get_current_tab", return_value=({"browser": "Safari", "title": "Python Docs", "url": "https://docs.python.org/3/"}, "")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")), \
             patch.object(self.a.workspace, "_ask", return_value=True):
            add = self.a.tools.execute_tool("bookmarks", {"action": "add", "url": "current"})
            self.assertTrue(add["ok"])
            self.assertEqual(add["name"], "Python Docs")

            # Fuzzy open by partial keyword
            op = self.a.tools.execute_tool("bookmarks", {"action": "open", "name": "python"})
            self.assertTrue(op["ok"])
            self.assertIn("https://docs.python.org/3/", op["action"])

            # Delete bookmark
            dl = self.a.tools.execute_tool("bookmarks", {"action": "delete", "name": "python"})
            self.assertTrue(dl["ok"])
            self.assertEqual(self.a.tools.execute_tool("bookmarks", {"action": "list"})["count"], 0)

            # fetch_web(url="current") automatically reads Safari current tab
            public_dns = [(2, 1, 6, "", ("93.184.216.34", 0))]
            with patch("socket.getaddrinfo", return_value=public_dns), \
                 patch.object(self.a.http, "_fetch_html", return_value="<html><body><p>Hello Safari Page — static documentation content loaded cleanly.</p></body></html>"):
                fw = self.a.tools.execute_tool("fetch_web", {"url": "current"})
            self.assertEqual(fw["url"], "https://docs.python.org/3/")
            self.assertIn("Hello Safari Page", fw["content"])
