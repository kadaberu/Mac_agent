"""Web search engines (Brave/Bing/DDG), fuzzy official-site resolution, fetch_web, download_file, and open_url."""

import base64
import html as _html
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..catalog import SEARCH_URLS
from ..config import MAX_READ_CHARS, MAX_TOOL_RESULT_CHARS, TOOL_PACKS, WEB_CACHE_TTL
from .browser import is_current_page_ref
from .instant_data import fetch_instant_answer
from .macos_native import native_render_webpage

_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB

# Page-structure markers per search engine (centralized for maintenance & drift detection)
_BING_RESULT_MARKER = '<li class="b_algo"'       # Bing organic result container (cn.bing.com / www.bing.com)
_BRAVE_RESULT_MARKER = 'data-type="web"'         # Brave Search web result block (search.brave.com)
_DDG_RESULT_MARKER = 'class="result__a"'         # DuckDuckGo HTML result link marker (html.duckduckgo.com/html/)


class WebSearchMixin:
    # Aggregator / encyclopedia / Q&A / media domains down-ranked when resolving official sites
    _AGGREGATOR_HOSTS = (
        "baike.baidu.com",
        "zhidao.baidu.com",
        "jingyan.baidu.com",
        "zh.wikipedia.org",
        "en.wikipedia.org",
        "wikipedia.org",
        "zhihu.com",
        "baijiahao.baidu.com",
        "csdn.net",
        "blog.csdn.net",
        "jianshu.com",
        "sohu.com",
        "163.com",
        "music.163.com",
        "sina.com.cn",
        "qq.com",
        "v.qq.com",
        "iqiyi.com",
        "youku.com",
        "toutiao.com",
        "360doc.com",
        "bilibili.com",
        "youtube.com",
        "douyin.com",
        "kuaishou.com",
        "xiaohongshu.com",
        "weibo.com",
        "tieba.baidu.com",
    )

    @staticmethod
    def _is_chinese_query(text):
        return bool(re.search(r"[\u4e00-\u9fff]", text or "")) and not bool(
            re.search(r"[\u3040-\u30ff]", text or "")
        )

    @staticmethod
    def _strip_site_suffix(name):
        s = (name or "").strip()
        s = re.sub(r"(?:官方)?(?:网站|官网|首页|主页|网址|网页|入口)$", "", s).strip()
        return s or (name or "").strip()

    @staticmethod
    def _root_host(url):
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return re.sub(r"^www\.", "", host)

    @classmethod
    def _score_site_candidate(cls, item, query_clean, rank, host_counts):
        """Score official-site candidates using top-rank authority and host consensus while demoting aggregators."""
        url = item.get("url") or ""
        title = (item.get("title") or "").strip()
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        host_core = re.sub(r"^www\.", "", host)
        path = (parsed.path or "").strip("/")
        q_low = query_clean.lower()
        q_ascii = re.sub(r"[^a-z0-9]", "", q_low)

        rank_bonus = [34, 20, 12, 6, 2]
        score = rank_bonus[rank] if rank < len(rank_bonus) else 0

        freq = host_counts.get(host_core, 1)
        if freq >= 2:
            score += min(30, (freq - 1) * 20)

        is_agg = any(host == d or host.endswith("." + d) for d in cls._AGGREGATOR_HOSTS)
        if is_agg and not (q_ascii and len(q_ascii) >= 3 and q_ascii in host):
            score -= 60

        if host.endswith(".github.io") or host.endswith(".gitee.io") or "producthub" in host:
            score -= 26

        if path == "" or path.lower() in ("index.html", "index.htm", "home", "cn", "zh-cn", "en"):
            score += 14
        elif path.count("/") == 0 and len(path) <= 16:
            score += 6

        domain_label = host_core.split(".")[0].replace("-", "")
        if q_ascii and len(q_ascii) >= 2:
            if domain_label == q_ascii:
                score += 42
            elif q_ascii in domain_label:
                score += 18

        title_low = title.lower()
        if q_low and q_low in title_low:
            score += 14
            if title_low.startswith(q_low):
                score += 8
        if re.search(r"百科|是什么意思|怎么样|教程|评测|下载安装|问答", title):
            score -= 24

        return score

    @classmethod
    def _pick_best_site_result(cls, results, query_clean):
        if not results:
            return None, []
        host_counts = {}
        for item in results[:8]:
            hc = cls._root_host(item.get("url") or "")
            if hc:
                host_counts[hc] = host_counts.get(hc, 0) + 1
        scored = [
            (cls._score_site_candidate(item, query_clean, idx, host_counts), idx, item)
            for idx, item in enumerate(results)
        ]
        scored.sort(key=lambda x: (-x[0], x[1]))
        ordered = [item for _, _, item in scored]
        best = dict(ordered[0])
        parsed = urllib.parse.urlparse(best["url"])
        host_core = re.sub(r"^www\.", "", (parsed.hostname or "").lower())
        if (
            parsed.path.strip("/")
            and host_core not in ("github.com", "gitlab.com", "zhihu.com", "space.bilibili.com")
            and re.search(
                r"^(?:auth|login|signin|problem|list|portal|index|home|zh-cn|en)(?:/|$)",
                parsed.path.strip("/"),
                re.I,
            )
        ):
            best["url"] = f"{parsed.scheme}://{parsed.netloc}/"
        return best, ordered[:4]

    def _resolve_site_url(self, raw):
        """Three-tier site resolver: direct URL/bookmarks -> TTL cache -> web search ranked by official-site consensus."""
        raw = (raw or "").strip()
        if not raw:
            return None, "", []
        if self.context.http._has_explicit_scheme(raw) and not re.match(r"^https?://", raw, re.I):
            return None, "", []

        direct = self.context.http._normalize_url(raw)
        if direct:
            return direct, raw, []

        clean = self._strip_site_suffix(raw)
        if clean != raw:
            direct2 = self.context.http._normalize_url(clean)
            if direct2:
                return direct2, clean, []

        if hasattr(self, "_load_bookmarks"):
            bms = self._load_bookmarks()
            for b in bms:
                bname = (b.get("name") or "").strip()
                if bname and bname.casefold() in (raw.casefold(), clean.casefold()):
                    return b["url"], bname, []

        cache_key = clean.casefold()
        cached = self.context.http._cache_get("_site_cache", cache_key, 600)
        if cached is not None:
            return cached

        search_q = re.sub(r"([a-z]{3,})([A-Z][a-z])", r"\1 \2", clean)

        def _is_relevant(items):
            if not items:
                return False
            tokens = [t for t in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", search_q.lower())]
            if not tokens:
                return True
            for it in items[:5]:
                blob = f"{it.get('title', '')} {it.get('url', '')} {it.get('snippet', '')}".lower()
                if all(tok in blob for tok in tokens):
                    return True
            return False

        use_cn = self._is_chinese_query(search_q)
        results = self._search_bing(search_q, use_cn=use_cn, limit=8)
        if not _is_relevant(results):
            alt_q = f"{search_q} 网站" if self._is_chinese_query(search_q) else f"{clean} official website"
            found_rel = None
            for cand_res in (
                self._search_bing(alt_q, use_cn=use_cn, limit=8),
                self._search_duckduckgo(search_q, limit=8),
                self._search_bing(search_q, use_cn=not use_cn, limit=8),
            ):
                if _is_relevant(cand_res):
                    found_rel = cand_res
                    break
            results = found_rel or []
        if not results:
            return None, "", []

        best, top_cands = self._pick_best_site_result(results, clean)
        if not best:
            return None, "", []

        resolved = (best["url"], best["title"], top_cands)
        self.context.http._cache_put("_site_cache", cache_key, resolved, max_size=128, ttl=600)
        return resolved

    def _tool_open_url(self, args):
        url = (args.get("url") or "").strip()
        if self.context.http._has_explicit_scheme(url) and not re.match(r"^https?://", url, re.I):
            return {"error": f"Security policy allows http/https URLs only; rejected: {url}"}
        target, title, cands = self._resolve_site_url(url)
        if not target:
            return {"error": f"Could not recognize or find website: {url} (check the name or provide a full URL)"}
        if not self.context.http._is_http_url(target):
            return {"error": f"Security policy allows opening http/https URLs only: {target}"}
        blocked = self.context.http._guard_exfiltration(target, "open_url")
        if blocked:
            return blocked
        label = f"{title} ({target})" if (title and title != url and title != target) else target
        res = self.context.http._open_and_audit(target, "open_url", args, f"Opened in browser: {label}")
        if res.get("ok"):
            res["url"] = target
            if cands:
                res["resolved_from"] = url
                res["candidates"] = [{"title": c["title"], "url": c["url"]} for c in cands[:3]]
        return res

    # ---------- Web Search Engines (Brave / Bing / DuckDuckGo with real-URL unwrapping) ----------

    @staticmethod
    def _unwrap_bing_url(url):
        url = _html.unescape(url or "")
        if "bing.com/ck/a" in url:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            val = (qs.get("u") or [""])[0]
            if val.startswith("a1"):
                b64 = val[2:]
                b64 += "=" * (-len(b64) % 4)
                try:
                    decoded = base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore")
                    if decoded.startswith("http"):
                        return decoded
                except Exception:
                    pass
        return url

    @staticmethod
    def _unwrap_ddg_url(url):
        url = _html.unescape(url or "")
        if url.startswith("//"):
            url = "https:" + url
        if "uddg=" in url:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            target = (qs.get("uddg") or [""])[0]
            if target.startswith("http"):
                return target
        return url

    @staticmethod
    def _normalize_freshness(raw):
        s = (raw or "").strip().lower()
        mapping = {
            "day": "day", "today": "day", "d": "day", "1d": "day", "24h": "day", "一天": "day", "今天": "day", "最近一天": "day",
            "week": "week", "w": "week", "7d": "week", "一周": "week", "本周": "week", "最近一周": "week",
            "month": "month", "m": "month", "30d": "month", "一月": "month", "本月": "month", "最近一月": "month", "一个月": "month",
            "year": "year", "y": "year", "365d": "year", "一年": "year", "最近一年": "year",
        }
        return mapping.get(s, "")

    @staticmethod
    def _bing_results_relevant(results, query):
        """Verify Bing results relate to the query, filtering silent cookie-less query-truncation junk."""
        if not results:
            return False
        q_clean = re.sub(r"\bsite:\S+", " ", query or "", flags=re.I)
        stop_en = {"to", "in", "of", "on", "at", "for", "the", "and", "or", "is", "are", "vs", "by", "from", "how", "what"}
        tokens = [w.lower() for w in re.findall(r"[a-zA-Z]{2,}", q_clean) if w.lower() not in stop_en]
        stop_ja = {"教えて", "調べて", "いくら", "ですか", "ますか", "について", "ください"}
        for kw in re.findall(r"[\u3040-\u30ff]{2,}", q_clean):
            if kw not in stop_ja:
                tokens.append(kw)
        cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", q_clean)
        stop_zh = {"现在", "今天", "今日", "可以", "多少", "怎么", "什么", "一下", "查询", "请问", "帮我", "当前", "目前", "現在"}
        for chunk in cjk_chunks:
            for i in range(len(chunk) - 1):
                bg = chunk[i:i + 2]
                if bg not in stop_zh:
                    tokens.append(bg)
        if not tokens:
            return True
        hay = " ".join(
            f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}"
            for r in results[:5]
        ).lower()
        return any(tok in hay for tok in tokens)

    def _search_bing(self, query, use_cn=False, limit=8, freshness=""):
        if use_cn:
            url = "https://cn.bing.com/search?q=" + urllib.parse.quote(query)
        else:
            if re.search(r"[\u3040-\u30ff]", query):
                mkt = "ja-JP"
            elif re.search(r"[\u4e00-\u9fff]", query):
                mkt = "zh-CN"
            else:
                mkt = "en-US"
            url = f"https://www.bing.com/search?q={urllib.parse.quote(query)}&mkt={mkt}&setlang={mkt}"
        bing_ez = {"day": "ez1", "week": "ez2", "month": "ez3"}.get(freshness)
        if bing_ez:
            url += f"&filters=ex1%3a%22{bing_ez}%22"
        raw = self.context.http._fetch_html(url, timeout=15, use_proxy=(False if use_cn else None))
        if not raw:
            return []
        engine_label = "bing_cn" if use_cn else "bing_intl"
        if _BING_RESULT_MARKER not in raw:
            self.context.http._note_structure_drift(query, engine_label, f"missing {_BING_RESULT_MARKER}")
            return []
        results = []
        seen = set()
        for block in re.findall(r'<li class="b_algo"[^>]*>.*?</li>', raw, re.S):
            m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            target_url = self._unwrap_bing_url(m.group(1))
            if not target_url.startswith("http") or target_url in seen:
                continue
            title = re.sub(r"<[^>]+>", "", _html.unescape(m.group(2))).strip()
            sn = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
            snippet = re.sub(r"<[^>]+>", "", _html.unescape(sn.group(1))).strip() if sn else ""
            snippet = re.sub(r"[\s\u2002\u2003]+", " ", snippet)
            if title:
                seen.add(target_url)
                results.append({"title": title, "url": target_url, "snippet": snippet[:220]})
                if len(results) >= limit:
                    break
        if not results:
            self.context.http._note_structure_drift(query, engine_label, "parsed 0 items from non-empty HTML")
            return []
        if not self._bing_results_relevant(results, query):
            return []
        return results

    @staticmethod
    def _brave_cite_to_url(cite_html):
        txt = re.sub(r"<[^>]+>", " ", cite_html or "")
        txt = _html.unescape(txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            return ""
        txt = re.sub(r"^(https?://)\s+", r"\1", txt, flags=re.I)
        if not re.match(r"^https?://", txt, re.I):
            txt = "https://" + txt
        parts = [p.strip() for p in re.split(r"\s*[›»]\s*", txt) if p.strip()]
        if not parts:
            return ""
        base = parts[0].replace(" ", "")
        rest = []
        for seg in parts[1:]:
            if "..." in seg or "…" in seg:
                break
            rest.append(seg.replace(" ", ""))
        url = base + ("/" + "/".join(rest) if rest else "")
        return url if re.match(r"^https?://[^\s]+$", url) else ""

    def _search_brave(self, query, limit=8, freshness=""):
        url = "https://search.brave.com/search?q=" + urllib.parse.quote_plus(query)
        tf = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}.get(freshness)
        if tf:
            url += f"&tf={tf}"
        raw = self.context.http._fetch_html(url, timeout=12)
        if not raw:
            return []
        if _BRAVE_RESULT_MARKER not in raw:
            self.context.http._note_structure_drift(query, "brave", f"missing {_BRAVE_RESULT_MARKER}")
            return []
        results = []
        seen = set()
        for block in raw.split(_BRAVE_RESULT_MARKER)[1:]:
            t_m = re.search(r'search-snippet-title[^>]*>(.*?)</div>', block, re.S)
            if not t_m:
                continue
            title = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", t_m.group(1)))).strip()
            if not title:
                continue
            u_m = re.search(r'<a[^>]+href="(https?://[^"]+)"', block)
            target_url = _html.unescape(u_m.group(1)) if u_m else ""
            if not target_url:
                c_m = re.search(r"<cite[^>]*>(.*?)</cite>", block, re.S)
                target_url = self._brave_cite_to_url(c_m.group(1)) if c_m else ""
            if not target_url.startswith("http") or target_url in seen:
                continue
            s_m = (
                re.search(r'generic-snippet.*?<div class="content[^>]*>(.*?)</div>', block, re.S)
                or re.search(r'class="[^"]*snippet-description[^"]*"[^>]*>(.*?)</(?:div|p)>', block, re.S)
            )
            snippet = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s_m.group(1)))).strip() if s_m else ""
            seen.add(target_url)
            results.append({"title": title, "url": target_url, "snippet": snippet[:260]})
            if len(results) >= limit:
                break
        if not results:
            self.context.http._note_structure_drift(query, "brave", "parsed 0 items from non-empty HTML")
        return results

    def _search_duckduckgo(self, query, limit=8, freshness=""):
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        ddg_df = {"day": "d", "week": "w", "month": "m", "year": "y"}.get(freshness)
        if ddg_df:
            url += f"&df={ddg_df}"
        raw = self.context.http._fetch_html(url, timeout=15)
        if not raw:
            return []
        if _DDG_RESULT_MARKER not in raw:
            self.context.http._note_structure_drift(query, "duckduckgo", f"missing {_DDG_RESULT_MARKER}")
            return []
        results = []
        seen = set()
        blocks = re.findall(r'<div class="result results_links[^>]*>.*?</div>\s*</div>', raw, re.S)
        if not blocks:
            for href, title_html in re.findall(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S
            ):
                target_url = self._unwrap_ddg_url(href)
                title = re.sub(r"<[^>]+>", "", _html.unescape(title_html)).strip()
                if target_url.startswith("http") and title and target_url not in seen:
                    seen.add(target_url)
                    results.append({"title": title, "url": target_url, "snippet": ""})
                    if len(results) >= limit:
                        break
            if not results:
                self.context.http._note_structure_drift(query, "duckduckgo", "parsed 0 items from non-empty HTML")
            return results
        for block in blocks:
            m = re.search(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            target_url = self._unwrap_ddg_url(m.group(1))
            if not target_url.startswith("http") or target_url in seen:
                continue
            title = re.sub(r"<[^>]+>", "", _html.unescape(m.group(2))).strip()
            sn = re.search(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', block, re.S)
            snippet = re.sub(r"<[^>]+>", "", _html.unescape(sn.group(1))).strip() if sn else ""
            snippet = re.sub(r"\s+", " ", snippet)
            if title:
                seen.add(target_url)
                results.append({"title": title, "url": target_url, "snippet": snippet[:220]})
                if len(results) >= limit:
                    break
        if not results:
            self.context.http._note_structure_drift(query, "duckduckgo", "parsed 0 items from non-empty HTML")
        return results

    def _race_search(self, engines):
        """Race the top two search engines concurrently; take first non-empty result, then fall back sequentially."""
        if not engines:
            return "", []
        primary = engines[:2]
        rest = engines[2:]
        ex = ThreadPoolExecutor(max_workers=len(primary))
        futs = {ex.submit(fn): name for name, fn in primary}
        try:
            for fut in as_completed(futs, timeout=16):
                name = futs[fut]
                try:
                    res = fut.result()
                except Exception:
                    res = []
                if res:
                    ex.shutdown(wait=False, cancel_futures=True)
                    return name, res
        except Exception:
            pass
        ex.shutdown(wait=False, cancel_futures=True)
        for name, fn in rest:
            try:
                res = fn()
            except Exception:
                res = []
            if res:
                return name, res
        return "", []

    def _fetch_excerpt(self, item, max_chars=2500):
        url = item.get("url") or ""
        if not url:
            return None
        res = self._tool_fetch_web({"url": url, "render_js": False})
        text = (res.get("content") or "").strip()
        if len(text) < 80:
            return None
        return {
            "title": item.get("title") or url,
            "url": url,
            "content": text[:max_chars],
        }

    def _try_instant_answer(self, query):
        return fetch_instant_answer(query, self.context.http._fetch_html)

    def _run_search_engines(self, site, effective_query, raw_query, freshness):
        """Run a web search query with TTL caching and concurrent multi-engine racing (Brave + Bing + DDG)."""
        cache_key = (site, effective_query.casefold(), freshness)
        cached = self.context.http._cache_get("_search_cache", cache_key, WEB_CACHE_TTL)
        if cached is not None:
            return cached
        results = []
        engine_used = ""
        if site in ("bilibili", "b站", "哔哩哔哩"):
            videos = self._bili_search_videos(raw_query, 6)
            if videos:
                engine_used = "bilibili_api"
                results = [
                    {
                        "title": v["title"],
                        "url": v["url"],
                        "snippet": f"Views: {v.get('view_count') or 'unknown'}",
                    }
                    for v in videos
                ]
        elif site in ("youtube", "油管"):
            videos = None
            if shutil.which("yt-dlp"):
                videos, _ = self._ytdlp_search("ytsearch", 6, raw_query)
            if videos:
                engine_used = "yt-dlp"
            else:
                videos = self._yt_web_search(raw_query, 6)
                if videos:
                    engine_used = "youtube_web"
            if videos:
                results = [
                    {
                        "title": v["title"],
                        "url": v["url"],
                        "snippet": f"Views: {v.get('view_count') or 'unknown'}",
                    }
                    for v in videos
                ]
        else:
            is_chinese = self._is_chinese_query(effective_query)
            if site == "duckduckgo":
                bing_order = (
                    [
                        ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                        ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                    ]
                    if is_chinese
                    else [
                        ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                        ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                    ]
                )
                order = [
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                ] + bing_order
            elif is_chinese:
                order = [
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                    ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                ]
            else:
                order = [
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                    ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                ]
            engine_used, results = self._race_search(order)
        if results:
            self.context.http._cache_put("_search_cache", cache_key, (engine_used, results), max_size=64, ttl=WEB_CACHE_TTL)
        return engine_used, results

    def _tool_search_web(self, args):
        site_raw = (args.get("site") or "bing").strip()
        site = self.context.http._normalize_site(site_raw) or "bing"
        query = (args.get("query") or "").strip()
        open_first = bool(args.get("open_first", False))
        open_browser = bool(args.get("open_browser", False))
        regex_str = (args.get("regex") or "").strip()
        site_filter_raw = (args.get("site_filter") or "").strip()
        freshness = self._normalize_freshness(args.get("freshness") or "")
        try:
            fetch_top = max(0, min(3, int(args.get("fetch_top") or 0)))
        except (TypeError, ValueError):
            fetch_top = 0
        if not query:
            return {"error": "Search query cannot be empty"}

        user_text = self.context.session.turn_user_text or ""
        query_needs_confirmation = query not in user_text
        site_filter_needs_confirmation = bool(site_filter_raw and site_filter_raw not in user_text)
        if self.context.session.turn_read_sensitive and (
            query_needs_confirmation or site_filter_needs_confirmation
        ):
            confirmation_text = (
                "Security confirmation (exfiltration protection): sensitive local files were read this turn, "
                f"and search_web is about to send query: {query}"
            )
            if site_filter_raw:
                confirmation_text += f"\nsite_filter: {site_filter_raw}"
            if cancelled := self.context.workspace._confirm_or_cancel(
                "search_web", args, confirmation_text,
                error="Blocked by security policy: user cancelled external search query",
            ):
                return cancelled

        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"Invalid regular expression: {exc}"}

        if not compiled_rx and not site_filter_raw and re.match(r"^(?:https?://|www\.)\S+$", query, re.I):
            direct_url = query if re.match(r"^https?://", query, re.I) else "https://" + query
            opened = False
            if open_first or open_browser:
                ok, err = self.context.http._open_url_in_browser(direct_url)
                if not ok:
                    return {"error": f"Failed to open URL: {err}"}
                opened = True
            direct_res = {
                "ok": True,
                "site": "direct",
                "query": query,
                "engine": "direct_url",
                "results": [{"title": direct_url, "url": direct_url, "snippet": "Direct URL"}],
                "count": 1,
                "opened_in_browser": opened,
                "opened_url": direct_url if opened else "",
                "action": f"Opened direct URL: {direct_url}" if opened else f"Recognized direct URL: {direct_url}",
            }
            self.context.workspace._audit("search_web", args, {"ok": True, "count": 1, "opened": opened, "direct": True}, True)
            return direct_res

        site_filter = ""
        effective_query = query
        if site_filter_raw:
            sf = re.sub(r"^https?://", "", site_filter_raw, flags=re.I).split("/")[0].strip()
            if sf and f"site:{sf}".lower() not in query.lower():
                site_filter = sf
                effective_query = f"site:{sf} {query}"

        effective_freshness = freshness
        effective_site_filter = site_filter
        relaxed = []
        instant_answer = None
        is_media_site = site in ("bilibili", "b站", "哔哩哔哩", "youtube", "油管")
        self.context.http._pop_structure_drift(query, effective_query)

        # Fetch structured instant data (weather/FX/stocks/indices/gold/crypto/world time) in parallel with web search.
        if not is_media_site and not effective_site_filter and compiled_rx is None:
            with ThreadPoolExecutor(max_workers=2) as ex:
                ia_fut = ex.submit(self._try_instant_answer, query)
                web_fut = ex.submit(self._run_search_engines, site, effective_query, query, effective_freshness)
                engine_used, results = web_fut.result()
                try:
                    instant_answer = ia_fut.result()
                except Exception:
                    instant_answer = None
        else:
            engine_used, results = self._run_search_engines(site, effective_query, query, effective_freshness)

        is_clarification_hint = bool(
            instant_answer and instant_answer.startswith(("Weather clarification:", "实时天气提示：", "天気確認："))
        )
        if is_clarification_hint:
            # Do not distract the model with generic weather site homepages when city is missing; ask concisely for the city.
            results = []
            engine_used = "instant_data"

        # Progressive relaxation: if strict freshness or site_filter yielded 0 results, relax and retry.
        if not is_clarification_hint and not results and effective_freshness:
            relaxed.append("dropped_freshness")
            effective_freshness = ""
            engine_used, results = self._run_search_engines(site, effective_query, query, "")

        if not is_clarification_hint and not results and (effective_site_filter or re.search(r"\bsite:\S+", effective_query, re.I)):
            stripped_q = re.sub(r"\bsite:\S+\s*", "", query, flags=re.I).strip() or query
            if stripped_q != effective_query:
                relaxed.append("dropped_site_filter")
                effective_site_filter = ""
                effective_query = stripped_q
                engine_used, results = self._run_search_engines(site, effective_query, stripped_q, "")
                if not instant_answer and not is_media_site and compiled_rx is None:
                    instant_answer = self._try_instant_answer(stripped_q)

        template = SEARCH_URLS.get(site) or SEARCH_URLS["bing"]
        search_url = template.format(urllib.parse.quote(effective_query))

        unfiltered_count = len(results)
        if compiled_rx is not None and results:
            results = [
                it for it in results
                if compiled_rx.search(f"{it.get('title', '')} {it.get('url', '')} {it.get('snippet', '')}")
            ]

        if not is_clarification_hint and instant_answer and len(results) > 4:
            results = results[:4]

        page_excerpts = []
        if fetch_top > 0 and results and not instant_answer:
            # Probe extra candidates so if the top page blocks scraping, we smoothly use the next readable result.
            probe_targets = results[: min(len(results), fetch_top + 2)]
            with ThreadPoolExecutor(max_workers=len(probe_targets)) as ex:
                for exc_item in ex.map(self._fetch_excerpt, probe_targets):
                    if exc_item:
                        page_excerpts.append(exc_item)
                        if len(page_excerpts) >= fetch_top:
                            break

        drift_notes = self.context.http._pop_structure_drift(query, effective_query)
        degradation_notice = ""
        if not results and drift_notes and not is_clarification_hint:
            degradation_notice = (
                "Received search HTML but parsed 0 results; search engine markup may have changed or triggered anti-bot checks "
                f"({'; '.join(drift_notes[:4])})"
            )

        opened_url = ""
        opened = False
        if open_first and results:
            first_url = results[0]["url"]
            ok, _ = self.context.http._open_url_in_browser(first_url)
            if ok:
                opened = True
                opened_url = first_url
        elif open_browser or (not results and not instant_answer and compiled_rx is None):
            ok, err = self.context.http._open_url_in_browser(search_url)
            opened = ok
            if ok:
                opened_url = search_url
            elif not results and not instant_answer:
                err_res = {"error": f"Web search failed and browser fallback failed: {err}"}
                if degradation_notice:
                    err_res["degraded"] = True
                    err_res["degradation_notice"] = degradation_notice
                return err_res

        if compiled_rx is not None and not results:
            action = f"Searched '{effective_query}' ({unfiltered_count} raw result(s)), but none matched regex {regex_str!r}"
        elif is_clarification_hint:
            action = "Missing city name; no weather data fetched. Ask the user which city they want to check; do not fabricate weather."
        elif instant_answer:
            action = f"Fetched live data for '{effective_query}'" + (f" plus {len(results)} web reference(s)" if results else "")
        else:
            action = (
                f"Searched '{effective_query}': found {len(results)} result(s)"
                + (" (automatically relaxed filters)" if relaxed else "")
                + (f" (filtered from {unfiltered_count} via regex {regex_str!r})" if compiled_rx is not None else "")
                + (f", read top {len(page_excerpts)} excerpt(s)" if page_excerpts else "")
                + (f", opened {opened_url}" if opened else "")
                if results else f"Opened {site} search page in browser: {effective_query}"
            )
            if not results and degradation_notice:
                action += f" ({degradation_notice})"
        result = {"ok": True}
        if instant_answer:
            result["instant_answer"] = instant_answer
        if degradation_notice:
            result["degraded"] = True
            result["degradation_notice"] = degradation_notice
        result.update({
            "site": site,
            "query": query,
            "search_url": search_url,
            "engine": engine_used or ("instant_data" if instant_answer else "browser_only"),
            "results": results,
            "count": len(results),
            "opened_in_browser": opened,
            "opened_url": opened_url,
            "action": action,
        })
        if effective_site_filter:
            result["site_filter"] = effective_site_filter
        if effective_freshness:
            result["freshness"] = effective_freshness
        if relaxed:
            result["relaxed"] = relaxed
        if regex_str:
            result["regex"] = regex_str
        if page_excerpts:
            result["page_excerpts"] = page_excerpts
        if results or page_excerpts:
            self.context.session.turn_saw_untrusted = True
        self.context.workspace._audit("search_web", args, {"ok": True, "count": len(results), "opened": opened}, True)
        return result

    # ---------- Web Page Fetching (with WebKit Headless JS Fallback, Link & Regex Extraction) ----------

    def _tool_fetch_web(self, args):
        raw = (args.get("url") or "").strip()
        if not raw:
            return {"error": "url cannot be empty (or pass 'current' to read the active browser tab)"}
        if is_current_page_ref(raw) and hasattr(self, "_get_current_tab"):
            info, err = self._get_current_tab(args.get("browser") or "")
            if err:
                return {"error": err}
            raw = info["url"]
        if self.context.http._has_explicit_scheme(raw) and not re.match(r"^https?://", raw, re.I):
            return {"error": f"Security policy allows http/https URLs only; rejected: {raw}"}
        regex_str = (args.get("regex") or "").strip()
        extract_links = bool(args.get("extract_links", False))
        render_js = args.get("render_js")  # True=force, False=disable, None=auto fallback
        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"Invalid regular expression: {exc}"}
        normalized, _, _ = self._resolve_site_url(raw)
        if not normalized:
            return {"error": f"Could not recognize or find website: {raw} (e.g. https://www.python.org or github.com/openai/codex)"}
        target = self.context.http._normalize_media_url(normalized)
        # Even a DNS lookup can disclose data embedded in a hostname.
        blocked = self.context.http._guard_exfiltration(target, "fetch_web")
        if blocked:
            return blocked
        ok_url, url_err = self.context.http._validate_public_http_url(target)
        if not ok_url:
            return {"error": url_err}
        yt = shutil.which("yt-dlp")
        raw_html_text = ""
        rendered_links = None
        render_engine = "curl"
        try:
            if yt and ("youtube.com" in target or "youtu.be" in target or "bilibili.com" in target):
                content = self._fetch_video_or_channel(target, yt)
                render_engine = "yt-dlp"
                if not content.strip():
                    return {"error": "Could not extract content from this media page (rate-limited or markup changed)"}
            else:
                content = ""
                if render_js is not True:
                    raw_html_text = self.context.http._fetch_html(target) or ""
                    if raw_html_text:
                        content = self.context.http._html_to_text(raw_html_text)
                rx_already_matched = compiled_rx is not None and bool(compiled_rx.search(content))
                should_fallback_js = (
                    render_js is True
                    or (
                        render_js is not False
                        and not rx_already_matched
                        and (not raw_html_text or self.context.http._needs_js_render(content))
                    )
                )
                if should_fallback_js:
                    try:
                        wk = native_render_webpage(target, accept_lang=self.context.http._accept_language_header())
                    except PermissionError as exc:
                        return {"error": str(exc)}
                    except Exception:
                        if not content.strip():
                            if not raw_html_text:
                                return {"error": f"Failed to fetch webpage: {target} (both static curl and WebKit rendering returned no content)"}
                            return {"error": "No readable text extracted from page (JS fallback also failed)"}
                    else:
                        final_url = wk.get("url") or ""
                        ok_url, url_err = self.context.http._validate_public_http_url(final_url)
                        if not ok_url:
                            return {"error": f"Blocked unsafe navigation in WebKit: {url_err}"}
                        wk_text = (wk.get("text") or "").strip()
                        wk_title = (wk.get("title") or "").strip()
                        if wk_text:
                            content = f"Title: {wk_title}\n\n{wk_text}" if wk_title else wk_text
                            rendered_links = wk.get("links") or []
                            render_engine = "webkit"
                            target = final_url
                if not content.strip() and compiled_rx is None:
                    return {"error": f"Failed to fetch webpage or page has no readable text: {target}"}
        except subprocess.TimeoutExpired:
            return {"error": "Web fetch timed out (page too large or slow network)"}
        except Exception as exc:
            return {"error": f"Web fetch failed: {exc}"}

        links = None
        if extract_links:
            if rendered_links is not None:
                links = rendered_links[:30]
            elif raw_html_text:
                links = self.context.http._extract_links_from_html(raw_html_text, target, limit=30)
            else:
                links = []

        if compiled_rx is not None:
            matched_values = []
            seen_vals = set()
            matched_lines = []
            for ln in content.splitlines():
                found = False
                for m in compiled_rx.finditer(ln):
                    found = True
                    val = m.group(0).strip()
                    if val and val not in seen_vals:
                        seen_vals.add(val)
                        matched_values.append(val)
                if found and len(matched_lines) < 50:
                    matched_lines.append(ln.strip()[:220])
            if not matched_values and raw_html_text:
                for m in compiled_rx.finditer(raw_html_text):
                    val = _html.unescape(m.group(0)).strip()
                    if val and val not in seen_vals:
                        seen_vals.add(val)
                        matched_values.append(val)
                        if len(matched_values) >= 50:
                            break
            out = {
                "ok": True,
                "url": target,
                "render_engine": render_engine,
                "regex": regex_str,
                "match_count": len(matched_values),
                "matches": matched_values[:50],
                "matched_lines": matched_lines[:50],
                "content": "\n".join(matched_lines[:50])[:MAX_READ_CHARS] if matched_lines else content[:4000],
            }
            if links is not None:
                out["links"] = links
            self.context.session.turn_saw_untrusted = True
            return out

        truncated = len(content) > MAX_READ_CHARS
        out = {
            "url": target,
            "render_engine": render_engine,
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }
        if links is not None:
            out["links"] = links
        self.context.session.turn_saw_untrusted = True
        return out

    # ---------- Safe File Download ----------

    @staticmethod
    def _infer_download_name(url):
        parsed = urllib.parse.urlparse(url)
        base = urllib.parse.unquote(os.path.basename((parsed.path or "").rstrip("/")))
        base = re.sub(r"[/\\:\x00-\x1f]", "_", base).strip(" .")
        if not base or len(base) > 160:
            base = f"download-{int(time.time())}"
        return base

    def _tool_download_file(self, args):
        """Safely download a remote file into root or home (default ~/Downloads) with confirmation and 200 MB cap."""
        raw_url = (args.get("url") or "").strip()
        if is_current_page_ref(raw_url) and hasattr(self, "_get_current_tab"):
            info, err = self._get_current_tab()
            if err:
                return {"error": err}
            raw_url = info["url"]
        if not raw_url:
            return {"error": "url cannot be empty"}
        if self.context.http._has_explicit_scheme(raw_url) and not re.match(r"^https?://", raw_url, re.I):
            return {"error": f"Only http/https download URLs are allowed: {raw_url}"}
        url = self.context.http._normalize_url(raw_url) or raw_url
        if not re.match(r"^https?://", url, re.I):
            return {"error": f"Only http/https download URLs are allowed: {raw_url}"}
        ok_url, url_err = self.context.http._validate_public_http_url(url)
        if not ok_url:
            return {"error": url_err}

        raw_dst = (args.get("dst") or args.get("output") or "").strip()
        inferred = self._infer_download_name(url)
        if not raw_dst:
            dst = self.context.workspace._resolve(os.path.join("~/Downloads", inferred), write=True)
        else:
            dst = self.context.workspace._resolve(raw_dst, write=True)
            if os.path.isdir(dst) or raw_dst.endswith(("/", os.sep)):
                dst = self.context.workspace._resolve(os.path.join(dst, inferred), write=True)

        rel_dst = self.context.workspace._display(dst)
        if cancelled := self.context.workspace._confirm_or_cancel("download_file", {"dst": rel_dst}, f"Download {url} → {rel_dst}"):
            return cancelled

        os.makedirs(os.path.dirname(dst) or self.context.runtime.root, exist_ok=True)
        tmp_dst = dst + f".part.{os.getpid()}"
        plans = self.context.http._build_proxy_plans(url)
        last_err = ""
        ok = False
        max_redirects = 5
        redirect_codes = (301, 302, 303, 307, 308)
        try:
            for p in plans:
                cur_url = url
                for redirect_count in range(max_redirects + 1):
                    ok_url, url_err = self.context.http._validate_public_http_url(cur_url)
                    if not ok_url:
                        return {"error": url_err}
                    if os.path.exists(tmp_dst):
                        os.remove(tmp_dst)
                    cmd = [
                        "curl", "-fsS", "--proto", "=http,https", "--proto-redir", "=http,https",
                        "--connect-timeout", "8", "--max-time", "180",
                        "--max-filesize", str(_MAX_DOWNLOAD_BYTES),
                        "-A", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                        "-o", tmp_dst,
                        "-w", "\n__HTTP_CODE__:%{http_code}\n__REDIRECT_URL__:%{redirect_url}",
                    ]
                    cmd += ["-x", p] if p else ["--noproxy", "*"]
                    cmd.append(cur_url)
                    try:
                        proc = subprocess.run(cmd, timeout=190, capture_output=True, text=True)
                    except subprocess.TimeoutExpired:
                        last_err = "Download timed out (180s)"
                        break

                    stdout = proc.stdout or ""
                    if isinstance(stdout, bytes):
                        stdout = stdout.decode("utf-8", errors="replace")
                    status_code = None
                    redirect_url = ""
                    marker = "\n__HTTP_CODE__:"
                    marker_idx = stdout.rfind(marker)
                    if marker_idx != -1:
                        metadata = stdout[marker_idx + len(marker):]
                        code_text, has_redirect, redirect_text = metadata.partition("\n__REDIRECT_URL__:")
                        if code_text.strip().isdigit():
                            status_code = int(code_text.strip())
                        if has_redirect:
                            redirect_url = redirect_text.strip()

                    if status_code is not None and 300 <= status_code < 400:
                        if status_code not in redirect_codes or not redirect_url:
                            if os.path.exists(tmp_dst):
                                os.remove(tmp_dst)
                            last_err = "HTTP redirect response did not include a valid redirect URL"
                            break
                        if os.path.exists(tmp_dst):
                            os.remove(tmp_dst)
                        if redirect_count >= max_redirects:
                            last_err = "Download exceeded maximum redirect count (5)"
                            break
                        try:
                            next_url = urllib.parse.urljoin(cur_url, redirect_url)
                        except ValueError:
                            last_err = "HTTP redirect response included an invalid redirect URL"
                            break
                        ok_url, url_err = self.context.http._validate_public_http_url(next_url)
                        if not ok_url:
                            return {"error": url_err}
                        cur_url = next_url
                        continue

                    if proc.returncode == 0 and os.path.isfile(tmp_dst) and os.path.getsize(tmp_dst) > 0:
                        ok = True
                        break
                    last_err = (proc.stderr or stdout or f"exit {proc.returncode}").strip()[:240]
                    break
                if ok:
                    break
            if not ok:
                return {"error": f"Download failed: {last_err}"}
            os.replace(tmp_dst, dst)
        finally:
            if os.path.exists(tmp_dst):
                try:
                    os.remove(tmp_dst)
                except OSError:
                    pass

        size = os.path.getsize(dst)
        result = {
            "ok": True,
            "url": url,
            "path": rel_dst,
            "size_bytes": size,
            "action": f"Downloaded {rel_dst} ({size} bytes)",
        }
        return self.context.workspace._audit("download_file", args, result, True)

    # ---------- Search and URL recovery ----------

    def _recover_open_url_claim(self, user_text, content, evidence_tools):
        """If the model claimed to open an explicit URL from user_text without calling open_url, execute open_url safely."""
        url = self.context.http._url_from_user_text(user_text)
        if not url:
            return False
        result = self.context.registry.execute_tool("open_url", {"url": url})
        append_message = self.context.session.append_message
        append_message({
            "role": "assistant",
            "content": content,
            "tool_calls": [{"function": {"name": "open_url", "arguments": {"url": url}}}],
        })
        append_message({
            "role": "tool",
            "content": json.dumps(result, ensure_ascii=False),
        })
        if result.get("ok"):
            evidence_tools.append("open_url")
            append_message({
                "role": "system",
                "content": "open_url has been executed. Confirm concisely in one sentence in the user's language.",
            })
        else:
            append_message({
                "role": "system",
                "content": f"open_url failed ({result.get('error', 'unknown error')}). Report the real error honestly.",
            })
        return True

    def _auto_web_fallback(self, query, open_first, evidence_tools):
        """Auto-search the web when a requested local script/file does not exist."""
        args = {"query": query, "open_first": open_first}
        result = self.context.registry.execute_tool("search_web", args)
        if not (result.get("ok") and result.get("results")):
            return False
        append_message = self.context.session.append_message
        append_message({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "search_web", "arguments": args}}],
        })
        append_message({
            "role": "tool",
            "content": json.dumps(result, ensure_ascii=False)[:MAX_TOOL_RESULT_CHARS],
        })
        evidence_tools.append("search_web")
        if result.get("opened_in_browser"):
            evidence_tools.append("open_url")
        append_message({
            "role": "system",
            "content": "The requested file was not found locally, so search_web ran automatically. Summarize the real results concisely with links in the user's language.",
        })
        return True

    def _maybe_missing_file_web_fallback(self, user_text, executions, tools, evidence_tools):
        """When read_file misses a requested local script, mount web tools and run search_web fallback."""
        missing_target = None
        for canon, args, result in executions:
            if canon == "read_file" and "does not exist" in (result.get("error") or "").lower():
                missing_target = os.path.basename((args.get("path") or "").strip())
                if tools is not None:
                    tools = self.context.registry._merge_tool_names(tools, TOOL_PACKS["web"])
        if (
            missing_target
            and "search_web" not in evidence_tools
            and re.search(r"脚本|script|工具|代码|找|搜|查|打开|find|search|open", user_text, re.I)
        ):
            want_open = bool(re.search(r"打开|跳转|访问|開いて|開く|open", user_text, re.I))
            query = f"{missing_target} script" if "." in missing_target else missing_target
            if self._auto_web_fallback(query, want_open, evidence_tools):
                return tools, True
        return tools, False
