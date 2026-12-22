"""Offline web tests."""

import base64
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from agent.tools.macos_native import _WEB_RENDER_SWIFT
from agent_case import AgentCase


class TestWeb(AgentCase):
    def test_normalize_url_preserves_paths_and_domains(self):
        self.assertEqual(self.a.http._normalize_url("github.com/openai/codex"), "https://github.com/openai/codex")
        self.assertEqual(self.a.http._normalize_url("bilibili.com/video/BV1p7411Y7BC"), "https://bilibili.com/video/BV1p7411Y7BC")
        self.assertEqual(self.a.http._normalize_url("x.org"), "https://x.org")
        self.assertEqual(self.a.http._normalize_url("zhihu.com/question/123"), "https://zhihu.com/question/123")
        self.assertEqual(self.a.http._normalize_url("YouTube"), "https://www.youtube.com")
        self.assertEqual(self.a.http._normalize_url("必应"), "https://www.bing.com")

    def test_url_from_user_text_no_false_positives(self):
        self.assertIsNone(self.a.http._url_from_user_text("please install yt-dlp"))
        self.assertIsNone(self.a.http._url_from_user_text("look inside the folder"))
        self.assertIsNone(self.a.http._url_from_user_text("check jdk version"))
        self.assertEqual(self.a.http._url_from_user_text("访问 https://example.com/a)。"), "https://example.com/a")
        self.assertEqual(self.a.http._url_from_user_text("打开 ins 看看"), "https://www.instagram.com")
        self.assertEqual(self.a.http._url_from_user_text("去 B站 逛逛"), "https://www.bilibili.com")

    def test_unwrap_bing_and_ddg_urls(self):
        target = "https://www.tsinghua.edu.cn/index.htm"
        b64 = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        bing_wrapped = f"https://www.bing.com/ck/a?!&&p=123&u=a1{b64}&ntb=1"
        self.assertEqual(self.a.tools.handlers._unwrap_bing_url(bing_wrapped), target)
        ddg_wrapped = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.python.org%2Fdoc%2F"
        self.assertEqual(self.a.tools.handlers._unwrap_ddg_url(ddg_wrapped), "https://www.python.org/doc/")

    def test_html_to_text_entities_and_noise_stripping(self):
        sample = """
        <html><head><title>测试 &amp; 示例 &#x4E2D;&#25991;</title>
        <meta name="description" content="网页简介 &mdash; 测试"></head>
        <body>
          <nav><a href="/">菜单忽略</a></nav>
          <main><p>正文第一段&nbsp;内容</p><script>alert(1)</script></main>
          <footer>版权页脚</footer>
        </body></html>
        """
        txt = self.a.http._html_to_text(sample)
        self.assertIn("Title: 测试 & 示例 中文", txt)
        self.assertIn("Description: 网页简介 — 测试", txt)
        self.assertIn("正文第一段 内容", txt)
        self.assertNotIn("菜单忽略", txt)
        self.assertNotIn("版权页脚", txt)
        self.assertNotIn("alert(1)", txt)

    def test_ytdlp_search_rejects_googlevideo_cdn_urls(self):
        fake_stdout = json.dumps({
            "id": "dQw4w9WgXcQ",
            "title": "Test Video",
            "url": "https://rr4---sn-test.googlevideo.com/videoplayback?expire=123",
            "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "view_count": 1000,
        })
        fake_proc = unittest.mock.MagicMock(returncode=0, stdout=fake_stdout, stderr="")
        with patch("shutil.which", return_value="/usr/local/bin/yt-dlp"), \
             patch("subprocess.run", return_value=fake_proc):
            entries, err = self.a.tools.handlers._ytdlp_search("ytsearch", 1, "test", full_only=True)
        self.assertEqual(err, "")
        self.assertEqual(len(entries), 1)
        self.assertNotIn("googlevideo.com", entries[0]["url"])
        self.assertIn("youtube.com/watch?v=dQw4w9WgXcQ", entries[0]["url"])

    def test_pick_best_site_prefers_official_over_baike_and_clone(self):
        results = [
            {"title": "洛谷_百度百科", "url": "https://baike.baidu.com/item/luogu", "snippet": ""},
            {"title": "题目列表 - 洛谷", "url": "https://www.luogu.com.cn/problem/list", "snippet": ""},
            {"title": "洛谷官网", "url": "https://luogu.aiproducthub.cn/", "snippet": ""},
            {"title": "登录 - 洛谷", "url": "https://www.luogu.com.cn/auth/login", "snippet": ""},
        ]
        best, _ = self.a.tools.handlers._pick_best_site_result(results, "洛谷")
        self.assertEqual(best["url"], "https://www.luogu.com.cn/")

    def test_web_regex_filter_extract_and_instant_url_fast_path(self):
        # 1) Bare URL & short embedded URL bypass LLM completely
        with patch.object(self.a.llm, "_chat", side_effect=AssertionError("LLM should not be called")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            r1 = self.a.run_turn("https://github.com/kadaberu/Mac_agent")
            r2 = self.a.run_turn("arxiv.org/abs/2303.08774")
            r3 = self.a.run_turn("帮我打开这个链接 https://docs.python.org/3/")
        self.assertEqual(r1, "Opened https://github.com/kadaberu/Mac_agent")
        self.assertEqual(r2, "Opened https://arxiv.org/abs/2303.08774")
        self.assertIn("https://docs.python.org/3/", r3)

        # Mixed open + summarize request must NOT be hijacked by fast path
        self.assertIsNone(self.a.fast_path._try_fast_path("帮我看看并打开 https://www.python.org 顺便介绍一下"))
        self.assertIsNone(self.a.fast_path._try_fast_path("open https://www.python.org and summarize"))

        # 2) search_web short-circuits full URL directly without hitting Bing/DDG
        with patch.object(self.a.tools.handlers, "_race_search", side_effect=AssertionError("Should not search web for direct URL")), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            dres = self.a.tools.execute_tool("search_web", {
                "query": "https://www.python.org/downloads/",
                "open_first": True,
            })
        self.assertEqual(dres["engine"], "direct_url")
        self.assertTrue(dres["opened_in_browser"])
        self.assertEqual(dres["opened_url"], "https://www.python.org/downloads/")

        # 3) search_web regex filters results and opens first regex hit
        fake_results = [
            {"title": "Blog post", "url": "https://blog.example.com/py", "snippet": "news"},
            {"title": "Python Releases", "url": "https://github.com/python/cpython/releases", "snippet": "v3.13"},
        ]
        with patch.object(self.a.tools.handlers, "_race_search", return_value=("bing_cn", fake_results)), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            fres = self.a.tools.execute_tool("search_web", {
                "query": "python releases",
                "regex": r"github\.com/.+/releases",
                "open_first": True,
            })
        self.assertEqual(fres["count"], 1)
        self.assertEqual(fres["opened_url"], "https://github.com/python/cpython/releases")

        # 4) fetch_web regex extracts exact matches from fetched page
        fake_html = "<html><body><p>Latest: Python 3.13.2 and Python 3.12.9</p></body></html>"
        with patch.object(self.a.http, "_fetch_html", return_value=fake_html):
            ext = self.a.tools.execute_tool("fetch_web", {
                "url": "https://www.python.org",
                "regex": r"Python 3\.\d+\.\d+",
            })
        self.assertTrue(ext["ok"])
        self.assertEqual(ext["matches"], ["Python 3.13.2", "Python 3.12.9"])

    def test_search_web_site_filter_freshness_and_fetch_top(self):
        captured = {}
        def fake_bing(q, use_cn=False, limit=8, freshness=""):
            captured["q"] = q
            captured["freshness"] = freshness
            return [
                {"title": "Doc A", "url": "https://docs.python.org/3/a.html", "snippet": "a"},
                {"title": "Doc B", "url": "https://docs.python.org/3/b.html", "snippet": "b"},
            ]
        def fake_fetch(url, **kwargs):
            return f"<html><body><main><p>Full body content for {url} " + ("detail " * 25) + "</p></main></body></html>"

        with patch.object(self.a.tools.handlers, "_search_bing", side_effect=fake_bing), \
             patch.object(self.a.tools.handlers, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a.http, "_fetch_html", side_effect=fake_fetch):
            res = self.a.tools.execute_tool("search_web", {
                "query": "asyncio",
                "site_filter": "https://docs.python.org/3/",
                "freshness": "一周",
                "fetch_top": 2,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["site_filter"], "docs.python.org")
        self.assertEqual(res["freshness"], "week")
        self.assertTrue(captured["q"].startswith("site:docs.python.org "))
        self.assertEqual(captured["freshness"], "week")
        self.assertEqual(len(res.get("page_excerpts", [])), 2)
        self.assertIn("Full body content", res["page_excerpts"][0]["content"])

    def test_fetch_web_js_fallback_and_link_extraction(self):
        spa_stub = "<html><body><noscript>You need to enable JavaScript to run this app.</noscript></body></html>"
        fake_wk = {
            "ok": True,
            "title": "Rendered SPA",
            "url": "https://spa.example.com/app",
            "text": "Hydrated content from WebKit JS execution.",
            "links": [{"text": "Download PDF", "url": "https://spa.example.com/guide.pdf"}],
        }
        with patch.object(self.a.http, "_fetch_html", return_value=spa_stub), \
             patch("agent.tools.web_search.native_render_webpage", return_value=fake_wk) as mock_wk:
            res = self.a.tools.execute_tool("fetch_web", {"url": "https://spa.example.com", "extract_links": True})
        self.assertEqual(res["render_engine"], "webkit")
        self.assertEqual(res["url"], fake_wk["url"])
        self.assertIn("Hydrated content", res["content"])
        self.assertEqual(res["links"][0]["url"], "https://spa.example.com/guide.pdf")
        mock_wk.assert_called_once()

        # Static HTML link extraction without triggering WebKit
        static_html = (
            "<html><body><main><p>" + ("Static content paragraph. " * 10) + "</p>"
            "<a href='/docs/start'>Get Started</a><a href='javascript:void(0)'>Ignore</a></main></body></html>"
        )
        with patch.object(self.a.http, "_fetch_html", return_value=static_html), \
             patch("agent.tools.web_search.native_render_webpage", side_effect=AssertionError("Should not run WebKit")):
            res2 = self.a.tools.execute_tool("fetch_web", {"url": "https://example.org", "extract_links": True})
        self.assertEqual(res2["render_engine"], "curl")
        self.assertEqual(res2["links"], [{"text": "Get Started", "url": "https://example.org/docs/start"}])

    def test_webkit_rechecks_destination_before_using_rendered_data(self):
        args = {"url": "https://public.example/", "extract_links": True}
        with patch.object(self.a.http, "_fetch_html", return_value="Please enable JavaScript"), \
             patch("agent.tools.web_search.native_render_webpage") as render:
            for url in ("http://127.0.0.1:11434/api/tags", "http://10.0.0.5/", "http://[::1]/",
                        "http://169.254.169.254/", "file:///etc/hosts", "shortcuts://run", ""):
                with self.subTest(url=url):
                    render.return_value = {"url": url, "text": "PRIVATE", "links": [{"text": "PRIVATE"}]}
                    result = self.a.tools.execute_tool("fetch_web", args)
                    self.assertEqual(set(result), {"error"})
                    self.assertIn("Blocked unsafe navigation", result["error"])
                    self.assertNotIn("PRIVATE", result["error"])
            with patch("socket.getaddrinfo", side_effect=[
                [(2, 1, 6, "", ("198.18.0.23", 0))], [(2, 1, 6, "", ("192.168.1.1", 0))],
            ]):
                render.return_value = {"url": args["url"], "text": "PRIVATE"}
                result = self.a.tools.execute_tool("fetch_web", args)
                self.assertIn("SSRF", result["error"])

    def test_webkit_navigation_policy_and_native_denial(self):
        self.assertIn("decidePolicyFor navigationAction", _WEB_RENDER_SWIFT)
        self.assertIn("decisionHandler(.cancel)", _WEB_RENDER_SWIFT)
        self.assertEqual(_WEB_RENDER_SWIFT.count("allowFileAccessFromFileURLs"), 1)
        self.assertRegex(_WEB_RENDER_SWIFT, r'if targetURL\.isFileURL \{\s+cfg\.preferences\.setValue\(true, forKey: "allowFileAccessFromFileURLs"\)')
        error = "Blocked unsafe navigation to localhost"
        with patch("agent.tools.macos_native.ensure_swift_helper", return_value="fake-renderer"), \
             patch("subprocess.run", return_value=MagicMock(
                 returncode=2, stdout=json.dumps({"ok": False, "error": error}),
             )):
            result = self.a.tools.execute_tool("fetch_web", {"url": "https://public.example/", "render_js": True})
        self.assertEqual(result, {"error": error})

    def test_download_file_confirmed_and_sandboxed(self):
        out_path = os.path.join(self.tmpdir, "sample.txt")

        def fake_curl(cmd, **kwargs):
            o_idx = cmd.index("-o") + 1
            with open(cmd[o_idx], "wb") as fh:
                fh.write(b"downloaded-ok")
            return unittest.mock.MagicMock(returncode=0, stdout="", stderr="")

        with patch.object(self.a.workspace, "_ask", return_value=True), \
             patch("subprocess.run", side_effect=fake_curl):
            res = self.a.tools.execute_tool("download_file", {
                "url": "https://example.com/files/sample.txt",
                "dst": self.tmpdir,
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["size_bytes"], 13)
        self.assertTrue(os.path.isfile(out_path))

        # Outside sandbox must be rejected
        bad = self.a.tools.execute_tool("download_file", {
            "url": "https://example.com/a.txt",
            "dst": "/etc/evil.txt",
        })
        self.assertIn("outside allowed write scope", bad["error"])

    def test_search_web_progressive_relaxation_recovers_from_over_filtering(self):
        attempts = []

        def fake_search_bing(q, limit=6, use_cn=True, freshness=""):
            if use_cn:
                attempts.append((q, freshness))
            if freshness or "site:" in q:
                return []
            return [{"title": "100 SGD to HKD", "url": "https://fx.example.com/sgd-hkd", "snippet": "100 SGD = 580 HKD"}]

        with patch.object(self.a.tools.handlers, "_search_brave", return_value=[]), \
             patch.object(self.a.tools.handlers, "_search_bing", side_effect=fake_search_bing), \
             patch.object(self.a.tools.handlers, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a.tools.handlers, "_try_instant_answer", return_value=None), \
             patch.object(self.a.http, "_open_url_in_browser", side_effect=AssertionError("Should not fall back to browser")):
            res = self.a.tools.execute_tool("search_web", {
                "query": "100新加坡元兑换港币",
                "site_filter": "bankofchina.com",
                "freshness": "day",
            })
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["relaxed"], ["dropped_freshness", "dropped_site_filter"])
        self.assertNotIn("site_filter", res)
        self.assertNotIn("freshness", res)
        self.assertEqual(
            attempts,
            [
                ("site:bankofchina.com 100新加坡元兑换港币", "day"),
                ("site:bankofchina.com 100新加坡元兑换港币", ""),
                ("100新加坡元兑换港币", ""),
            ],
        )

    def test_brave_parser_and_bing_poison_filter(self):
        brave_html = (
            '<div class="snippet" data-type="web">'
            '<cite class="snippet-url">https:// docs.python.org › 3 › library › asyncio.html</cite>'
            '<div class="title search-snippet-title">asyncio — Python Docs</div>'
            '<div class="generic-snippet"><div class="content">Write concurrent code using async/await.</div></div>'
            '</div>'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=brave_html):
            res = self.a.tools.handlers._search_brave("site:docs.python.org asyncio")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["url"], "https://docs.python.org/3/library/asyncio.html")
        self.assertIn("concurrent code", res[0]["snippet"])

        # Bing poison filter must drop unrelated results for currency queries
        poisoned = [
            {"title": "快递100-查快递", "url": "https://www.kuaidi100.com/", "snippet": "查快递寄快递"},
            {"title": "The 100 (TV Series)", "url": "https://www.imdb.com/title/tt2661044/", "snippet": "TV drama"},
        ]
        self.assertFalse(self.a.tools.handlers._bing_results_relevant(poisoned, "100新加坡元兑换港币"))
        good = [{"title": "东京天气预报", "url": "https://weatheo.com/tokyo", "snippet": "东京今日气温 15°C"}]
        self.assertTrue(self.a.tools.handlers._bing_results_relevant(good, "东京天气"))

    def test_instant_answers_weather_fx_stocks_gold_crypto_time(self):
        from agent.tools.instant_data import fetch_instant_answer

        def fake_fetch(url, **kwargs):
            if "open.er-api.com/v6/latest/SGD" in url:
                return json.dumps({"rates": {"HKD": 6.115}, "time_last_update_utc": "Sun, 06 Dec 2026 00:00:01 +0000"})
            if "open.er-api.com/v6/latest/USD" in url:
                return json.dumps({"rates": {"CNY": 7.25}})
            if "gold-api.com/price/XAU" in url:
                return json.dumps({"price": 3110.34768, "updatedAt": "2026-12-06T16:00:00Z"})
            if "coingecko.com" in url:
                return json.dumps({"bitcoin": {"usd": 95000, "cny": 688750, "usd_24h_change": 3.25}})
            if "smartbox.gtimg.cn" in url:
                return 'v_hint="sz~002352~\\u987a\\u4e30\\u63a7\\u80a1~sfkg~GP-A"'
            if "qt.gtimg.cn/q=usNVDA" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "英伟达", "NVDA.OQ", "138.81", "150.57", "140.05"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "2026-12-04 16:00:01", "-11.76", "-7.81", "141.18", "136.51"
                return 'v_usNVDA="' + "~".join(fields) + '";'
            if "qt.gtimg.cn/q=sz002352" in url:
                fields = [""] * 40
                fields[1], fields[2], fields[3], fields[4], fields[5] = "顺丰控股", "002352", "42.50", "41.00", "41.20"
                fields[30], fields[31], fields[32], fields[33], fields[34] = "20261204150000", "1.50", "3.66", "43.00", "41.10"
                return 'v_sz002352="' + "~".join(fields) + '";'
            if "wttr.in/" in url:
                return json.dumps({
                    "current_condition": [{"temp_C": "13", "FeelsLikeC": "12", "humidity": "85", "windspeedKmph": "14", "lang_zh": [{"value": "小雨"}]}],
                    "nearest_area": [{"areaName": [{"value": "Tokyo"}], "country": [{"value": "Japan"}]}],
                    "weather": [{"mintempC": "10", "maxtempC": "16"}, {"mintempC": "9", "maxtempC": "15"}],
                })
            return None

        t_ans = fetch_instant_answer("纽约现在几点", fake_fetch)
        self.assertIn("America/New_York", t_ans)

        fx_ans = fetch_instant_answer("100新加坡元现在可以兑换多少港币", fake_fetch)
        self.assertIn("611.50 HKD", fx_ans)

        g_ans = fetch_instant_answer("今天国际金价多少", fake_fetch)
        self.assertIn("$3,110.35", g_ans)
        self.assertIn("¥725.00 元/克", g_ans)

        c_ans = fetch_instant_answer("比特币现在价格是多少", fake_fetch)
        self.assertIn("$95,000.00", c_ans)
        self.assertIn("+3.25%", c_ans)

        s_ans = fetch_instant_answer("英伟达股价现在多少", fake_fetch)
        self.assertIn("英伟达", s_ans)
        self.assertIn("138.81 USD", s_ans)

        s2_ans = fetch_instant_answer("顺丰控股股价多少", fake_fetch)
        self.assertIn("顺丰控股", s2_ans)
        self.assertIn("42.50 CNY", s2_ans)

        w_ans = fetch_instant_answer("现在东京掉天气怎么样", fake_fetch)
        self.assertIn("13°C", w_ans)
        self.assertIn("小雨", w_ans)

    def test_youtube_search_works_without_ytdlp(self):
        fake_yt_html = (
            'var ytInitialData = {"contents":{"videoRenderer":{"videoId":"rfscVS0vtbw",'
            '"title":{"runs":[{"text":"Learn Python - Full Course"}]},'
            '"viewCountText":{"simpleText":"45,123,456 views"}}}};'
        )
        with patch("shutil.which", return_value=None), \
             patch.object(self.a.http, "_fetch_html", return_value=fake_yt_html), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")) as mock_open:
            res = self.a.tools.execute_tool("search_video", {"site": "youtube", "query": "python tutorial", "sort": "views"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["opened"]["title"], "Learn Python - Full Course")
        self.assertEqual(res["opened"]["view_count"], 45123456)
        self.assertIn("watch?v=rfscVS0vtbw", res["opened"]["url"])
        mock_open.assert_called_once()

    def test_http_cache_values_and_drift_notes_are_instance_local(self):
        from agent import HttpClient

        first = self.a.http
        second = HttpClient(self.a.session, self.a.workspace, self.a.runtime)
        for attr in ("_html_cache", "_search_cache", "_site_cache"):
            with self.subTest(cache=attr):
                first._cache_put(attr, "same", "first", max_size=2)
                self.assertIsNone(second._cache_get(attr, "same", 60))
                second._cache_put(attr, "same", "second", max_size=2)
                self.assertEqual(first._cache_get(attr, "same", 60), "first")
                self.assertEqual(second._cache_get(attr, "same", 60), "second")
                self.assertIsNone(first._cache_get(attr, "same", 0))
        first._note_structure_drift("Python", "bing", "empty")
        second._note_structure_drift("python", "brave", "missing")
        self.assertEqual(second._pop_structure_drift("Python"), ["brave: missing"])
        self.assertEqual(first._pop_structure_drift("python"), ["bing: empty"])
        self.assertFalse(first._pop_structure_drift("Python"))

    def test_p1_web_caches_thread_safe_under_concurrent_load(self):
        from concurrent.futures import ThreadPoolExecutor

        def fake_curl(url, timeout, max_bytes, headers, proxy):
            return f"<html><body>page:{url}</body></html>"

        def fake_bing(q, use_cn=False, limit=8, freshness=""):
            return [{"title": f"Result {q}", "url": f"https://example.org/{q}", "snippet": f"detail {q}"}]

        errors = []
        with patch.object(self.a.http, "_curl_once", side_effect=fake_curl), \
             patch.object(self.a.tools.handlers, "_search_brave", return_value=[]), \
             patch.object(self.a.tools.handlers, "_search_bing", side_effect=fake_bing), \
             patch.object(self.a.tools.handlers, "_search_duckduckgo", return_value=[]), \
             patch.object(self.a.tools.handlers, "_try_instant_answer", return_value=None):

            def worker(idx):
                try:
                    for step in range(15):
                        k = (idx * 15 + step) % 90  # intentionally exceeds 64-entry eviction cap
                        html_out = self.a.http._fetch_html(f"https://example.org/p/{k}")
                        self.assertEqual(html_out, f"<html><body>page:https://example.org/p/{k}</body></html>")
                        s_out = self.a.tools.execute_tool("search_web", {"query": f"topic{k}"})
                        self.assertTrue(s_out["ok"])
                        self.assertEqual(s_out["count"], 1)
                        url, _, _ = self.a.tools.handlers._resolve_site_url(f"Site{k}")
                        self.assertTrue(url.startswith("https://example.org/"))
                except Exception as exc:
                    errors.append(exc)

            with ThreadPoolExecutor(max_workers=10) as ex:
                list(ex.map(worker, range(10)))

        self.assertEqual(errors, [])
        self.assertLessEqual(len(self.a.http._html_cache), 64)
        self.assertLessEqual(len(self.a.http._search_cache), 64)
        self.assertLessEqual(len(self.a.http._site_cache), 128)

    def test_p1_offline_network_parsers_positive_and_negative(self):
        from agent.tools.instant_data import _format_gtimg_quote

        # 1) _search_bing HTML block parsing (positive with wrapped URL + negative poisoned & empty HTML)
        real_url = "https://www.python.org/downloads/"
        b64 = base64.urlsafe_b64encode(real_url.encode()).decode().rstrip("=")
        bing_good_html = (
            '<ol id="b_results">'
            f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{b64}">Download <b>Python</b></a></h2>'
            '<p>Official &amp; latest Python releases.</p></li>'
            f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{b64}">Duplicate Python</a></h2><p>dup</p></li>'
            '</ol>'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=bing_good_html):
            b_res = self.a.tools.handlers._search_bing("Python download", use_cn=True)
        self.assertEqual(len(b_res), 1)
        self.assertEqual(b_res[0]["url"], real_url)
        self.assertEqual(b_res[0]["title"], "Download Python")
        self.assertIn("Official & latest", b_res[0]["snippet"])

        # Negative: Bing query-truncation poison ("100" -> 快递100) must be rejected
        bing_poison_html = (
            '<li class="b_algo"><h2><a href="https://www.kuaidi100.com/">快递100-查快递</a></h2><p>查快递寄快递</p></li>'
            '<li class="b_algo"><h2><a href="https://www.imdb.com/title/tt2661044/">The 100</a></h2><p>TV series</p></li>'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=bing_poison_html):
            self.assertEqual(self.a.tools.handlers._search_bing("100新加坡元兑换港币", use_cn=True), [])
        with patch.object(self.a.http, "_fetch_html", return_value="<html><body>No results</body></html>"):
            self.assertEqual(self.a.tools.handlers._search_bing("Python", use_cn=True), [])

        # 2) _search_brave HTML parsing (cloaked cite breadcrumb + truncated ellipsis + direct href + negative)
        brave_html = (
            '<div class="snippet" data-type="web">'
            '<a href="/go/v1/abc"><cite class="snippet-url">https:// docs.python.org › 3 › library › ... › asyncio</cite>'
            '<div class="title search-snippet-title">Asyncio Guide</div></a>'
            '<div class="generic-snippet"><div class="content">Async I/O &amp; coroutines.</div></div></div>'
            '<div class="snippet" data-type="web">'
            '<a href="https://realpython.com/async-io-python/">'
            '<div class="title search-snippet-title">Real Python Async</div></a>'
            '<div class="snippet-description">Hands-on tutorial.</div></div>'
            '<div class="snippet" data-type="web"><div class="broken">missing title</div></div>'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=brave_html):
            br_res = self.a.tools.handlers._search_brave("asyncio")
        self.assertEqual(len(br_res), 2)
        self.assertEqual(br_res[0]["url"], "https://docs.python.org/3/library")
        self.assertEqual(br_res[0]["snippet"], "Async I/O & coroutines.")
        self.assertEqual(br_res[1]["url"], "https://realpython.com/async-io-python/")
        with patch.object(self.a.http, "_fetch_html", return_value="<html><body>Empty page</body></html>"):
            self.assertEqual(self.a.tools.handlers._search_brave("asyncio"), [])

        # 3) _search_duckduckgo HTML parsing (standard block, bare result__a fallback, negative)
        ddg_html = (
            '<div class="result results_links results_links_deep">'
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F">Python 3 Docs</a>'
            '<a class="result__snippet">Standard library &amp; reference.</a></div></div>'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=ddg_html):
            ddg_res = self.a.tools.handlers._search_duckduckgo("python")
        self.assertEqual(len(ddg_res), 1)
        self.assertEqual(ddg_res[0]["url"], "https://docs.python.org/3/")
        self.assertIn("Standard library & reference", ddg_res[0]["snippet"])

        ddg_bare = '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">Example A</a>'
        with patch.object(self.a.http, "_fetch_html", return_value=ddg_bare):
            ddg_res2 = self.a.tools.handlers._search_duckduckgo("example")
        self.assertEqual(len(ddg_res2), 1)
        self.assertEqual(ddg_res2[0]["url"], "https://example.com/a")
        with patch.object(self.a.http, "_fetch_html", return_value="<html><body>captcha</body></html>"):
            self.assertEqual(self.a.tools.handlers._search_duckduckgo("python"), [])

        # 4) _yt_web_search videoRenderer parsing (positive with unicode & dedup + negative)
        yt_html = (
            '"videoRenderer":{"videoId":"abcDEF12345","title":{"runs":[{"text":"\\u97f3\\u697d Mix"}]},'
            '"viewCountText":{"simpleText":"1,234,567 views"}},'
            '"videoRenderer":{"videoId":"abcDEF12345","title":{"runs":[{"text":"Dup"}]},'
            '"viewCountText":{"simpleText":"999 views"}},'
            '"videoRenderer":{"videoId":"xyz98765432","title":{"runs":[{"text":"Second Video"}]}}'
        )
        with patch.object(self.a.http, "_fetch_html", return_value=yt_html), \
             patch.object(self.a.tools.handlers, "_search_brave", return_value=[]):
            yt_res = self.a.tools.handlers._yt_web_search("music", count=5)
        self.assertEqual(len(yt_res), 2)
        self.assertEqual(yt_res[0]["title"], "音楽 Mix")
        self.assertEqual(yt_res[0]["view_count"], 1234567)
        self.assertIn("watch?v=abcDEF12345", yt_res[0]["url"])
        self.assertIsNone(yt_res[1]["view_count"])
        with patch.object(self.a.http, "_fetch_html", return_value="<html>no videos</html>"), \
             patch.object(self.a.tools.handlers, "_search_brave", return_value=[]):
            self.assertEqual(self.a.tools.handlers._yt_web_search("music"), [])

        # 5) instant_data._format_gtimg_quote (stocks, indices, malformed/zero negative cases)
        def make_gtimg(code, name, sym, cur, chg, pct):
            f = [""] * 40
            f[1], f[2], f[3], f[4], f[5] = name, sym, cur, "100.00", "101.00"
            f[30], f[31], f[32], f[33], f[34] = "2026-12-07 15:00:00", chg, pct, "110.00", "99.00"
            return f'v_{code}="' + "~".join(f) + '";'

        self.assertIn("1513.00 CNY", _format_gtimg_quote("sh600519", make_gtimg("sh600519", "贵州茅台", "600519", "1513.00", "28.00", "1.89")))
        self.assertIn("334.40 HKD", _format_gtimg_quote("hk00700", make_gtimg("hk00700", "腾讯控股", "00700", "334.40", "-7.40", "-2.17")))
        self.assertIn("24186.78点", _format_gtimg_quote("usIXIC", make_gtimg("usIXIC", "纳斯达克", ".IXIC", "24186.78", "-586.24", "-2.37")))
        self.assertIsNone(_format_gtimg_quote("sh600519", ""))
        self.assertIsNone(_format_gtimg_quote("sh600519", 'v_sh600519="short~only";'))
        self.assertIsNone(_format_gtimg_quote("sh600519", make_gtimg("sh600519", "停牌", "600519", "0.00", "0", "0")))

        # 6) Unwrap negative/edge inputs & _html_to_text noise stripping
        self.assertEqual(self.a.tools.handlers._unwrap_bing_url("https://www.bing.com/ck/a?u=a1!!!invalid"), "https://www.bing.com/ck/a?u=a1!!!invalid")
        self.assertEqual(self.a.tools.handlers._unwrap_ddg_url("https://plain.example.com"), "https://plain.example.com")
        self.assertEqual(self.a.http._html_to_text("<script>bad()</script><style>body{}</style><p>Clean</p>"), "Clean")

    def test_p2_fetch_policy_and_structure_drift_degradation(self):
        # 1) Unified _fetch_with_policy retries transient failures cleanly
        calls = {"n": 0}

        def flaky_curl(url, timeout, max_bytes, headers, proxy):
            calls["n"] += 1
            return None if calls["n"] == 1 else "<html><body>recovered</body></html>"

        with patch.object(self.a.http, "_curl_once", side_effect=flaky_curl):
            body = self.a.http._fetch_html("https://retry-demo.example.org/p", retries=2)
        self.assertEqual(body, "<html><body>recovered</body></html>")
        self.assertEqual(calls["n"], 2)

        # 2) Receiving HTML without expected engine markers attaches explicit degradation_notice
        redesigned_html = "<html><body><div class='totally-new-layout'>No old markers here</div></body></html>"
        with patch.object(self.a.http, "_fetch_html", return_value=redesigned_html), \
             patch.object(self.a.tools.handlers, "_try_instant_answer", return_value=None), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            res = self.a.tools.execute_tool("search_web", {"query": "redesign_drift_probe"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 0)
        self.assertTrue(res.get("degraded"))
        self.assertIn("markup may have changed", res.get("degradation_notice", ""))

        # 3) YouTube search without videoRenderer marker also surfaces degradation notice
        with patch("shutil.which", return_value=None), \
             patch.object(self.a.http, "_fetch_html", return_value=redesigned_html), \
             patch.object(self.a.http, "_open_url_in_browser", return_value=(True, "")):
            yt_res = self.a.tools.execute_tool("search_web", {"site": "youtube", "query": "yt_drift_probe"})
        self.assertTrue(yt_res.get("degraded"))
        self.assertIn("youtube_web", yt_res.get("degradation_notice", ""))
