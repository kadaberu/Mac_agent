"""Web search, fuzzy official-site resolution, HTML fetching, regex extraction, and browser control."""

import base64
import html as _html
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..config import (
    COMMON_SITES,
    DOMESTIC_DOMAINS,
    MAC_AGENT_PROXY,
    MAX_READ_CHARS,
    SEARCH_URLS,
    WEB_CACHE_TTL,
)
from .browser import is_current_page_ref
from .instant_data import fetch_instant_answer
from .macos_native import native_render_webpage

_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB
_JS_STUB_RE = re.compile(
    r"enable javascript|turn on javascript|javascript is required|javascript is disabled|"
    r"please enable cookies|请开启\s*javascript|请启用\s*javascript|浏览器不支持\s*javascript",
    re.I,
)

# 各检索引擎依赖的页面结构标记常量（便于集中维护与结构变化告警）
_BING_RESULT_MARKER = '<li class="b_algo"'       # Bing SERP 有机结果项容器 (cn.bing.com / www.bing.com)
_BRAVE_RESULT_MARKER = 'data-type="web"'         # Brave Search 网页结果块标记 (search.brave.com)
_DDG_RESULT_MARKER = 'class="result__a"'         # DuckDuckGo HTML 端结果标题链接标记 (html.duckduckgo.com/html/)


class WebSearchMixin:
    _proxy_cache = None
    _cache_lock = threading.Lock()
    _html_cache = {}
    _search_cache = {}
    _site_cache = {}
    _drift_notes = {}

    @classmethod
    def _note_structure_drift(cls, query, engine, reason):
        """线程安全地记录「收到 HTML 但解析出 0 条结果」的站点结构疑似变化信号。"""
        key = (query or "").strip().casefold()
        if not key:
            return
        with cls._cache_lock:
            cur = dict(WebSearchMixin._drift_notes)
            if len(cur) > 64:
                cur = {}
            entries = list(cur.get(key) or [])
            note = f"{engine}: {reason}"
            if note not in entries:
                entries.append(note)
            cur[key] = entries
            WebSearchMixin._drift_notes = cur

    @classmethod
    def _clear_structure_drift(cls, query):
        key = (query or "").strip().casefold()
        if not key:
            return
        with cls._cache_lock:
            if key in WebSearchMixin._drift_notes:
                cur = dict(WebSearchMixin._drift_notes)
                cur.pop(key, None)
                WebSearchMixin._drift_notes = cur

    @classmethod
    def _pop_structure_drift(cls, *queries):
        notes = []
        with cls._cache_lock:
            cur = dict(WebSearchMixin._drift_notes)
            changed = False
            for q in queries:
                key = (q or "").strip().casefold()
                if key and key in cur:
                    for item in cur.pop(key):
                        if item not in notes:
                            notes.append(item)
                    changed = True
            if changed:
                WebSearchMixin._drift_notes = cur
        return notes

    @classmethod
    def _cache_get(cls, attr, key, ttl):
        """Thread-safe TTL cache read (takes atomic snapshot under lock)."""
        now = time.monotonic()
        with cls._cache_lock:
            cache = getattr(WebSearchMixin, attr)
            entry = cache.get(key)
        if entry and (now - entry[0]) < ttl:
            return entry[1]
        return None

    @classmethod
    def _cache_put(cls, attr, key, value, max_size, ttl=WEB_CACHE_TTL):
        """Thread-safe TTL cache write using atomic dict replacement on eviction (never mutates/clears unsafely)."""
        now = time.monotonic()
        with cls._cache_lock:
            cur = getattr(WebSearchMixin, attr)
            if len(cur) >= max_size:
                pruned = {k: v for k, v in cur.items() if (now - v[0]) < ttl}
                new_cache = {} if len(pruned) >= max_size else pruned
                new_cache[key] = (now, value)
                setattr(WebSearchMixin, attr, new_cache)
            else:
                new_cache = dict(cur)
                new_cache[key] = (now, value)
                setattr(WebSearchMixin, attr, new_cache)

    # 检索官网时降权的百科/问答/视频/资讯聚合域名（除非用户要找的就是它们本身）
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

    @classmethod
    def _probe_port(cls, port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.06)
        try:
            return port if s.connect_ex(("127.0.0.1", port)) == 0 else None
        finally:
            s.close()

    @classmethod
    def _http_proxy(cls):
        """返回可用 HTTP 代理：env 指定优先，其次并发极速探测常见本地代理端口（<10ms）。"""
        if cls._proxy_cache is not None:
            return cls._proxy_cache
        proxy = (
            MAC_AGENT_PROXY
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("https_proxy")
            or os.environ.get("ALL_PROXY")
            or ""
        )
        if not proxy:
            ports = (7890, 7897, 7891, 1080, 8888, 10809)
            with ThreadPoolExecutor(max_workers=len(ports)) as ex:
                hits = [p for p in ex.map(cls._probe_port, ports) if p is not None]
            if hits:
                proxy = f"http://127.0.0.1:{hits[0]}"
        cls._proxy_cache = proxy
        return proxy

    @staticmethod
    def _is_domestic_url(url):
        try:
            host = (urllib.parse.urlparse(url).hostname or "").lower()
        except Exception:
            return False
        return any(host == d or host.endswith("." + d) for d in DOMESTIC_DOMAINS)

    # ---------- URL 与站点归一化 ----------

    @staticmethod
    def _normalize_url(url):
        """把网站名补全成完整网址；带路径或明确域名保留完整路径，不被 COMMON_SITES 截断。"""
        url = (url or "").strip()
        if not url:
            return None
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
            return url
        lowered = url.lower()
        if lowered in COMMON_SITES:
            return COMMON_SITES[lowered]
        if "." in url and " " not in url:
            return "https://" + url
        return None

    @staticmethod
    def _normalize_site(site):
        """容错处理站点参数：bilibili.com / www.youtube.com / B站 / 必应 都能归一化。"""
        s = (site or "").strip().lower()
        s = s.replace("https://", "").replace("http://", "").replace("www.", "")
        s = s.split("/")[0].rstrip(".")
        for suffix in (".com", ".cn", ".net", ".org", ".tv", ".co"):
            if s.endswith(suffix):
                s = s[: -len(suffix)]
        return s

    @staticmethod
    def _url_from_user_text(text):
        """从用户原话提取网址：完整 URL 优先（去尾标点），其次常见网站名（ASCII 词边界匹配）。"""
        m = re.search(r"https?://[^\s，。、；！？]+", text)
        if m:
            cleaned = m.group(0).rstrip(")>].,;:'\"!?】》」』")
            if cleaned:
                return cleaned
        lower = text.casefold()
        for key in sorted(COMMON_SITES, key=len, reverse=True):
            if len(key) < 2:
                continue
            k = key.casefold()
            if k.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", lower):
                    return COMMON_SITES[key]
            elif k[0].isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(k)}", lower):
                    return COMMON_SITES[key]
            else:
                if k in lower:
                    return COMMON_SITES[key]
        return None

    @staticmethod
    def _site_from_text(text):
        if re.search(r"B站|bilibili|哔哩哔哩", text, re.I):
            return "bilibili"
        if re.search(r"YouTube|youtube|油管", text, re.I):
            return "youtube"
        return None

    # ---------- 浏览器打开 ----------

    @staticmethod
    def _normalize_media_url(url):
        url = re.sub(
            r"(https?://www\.bilibili\.com/video/)(\d+)(?:[#/]*)$",
            r"\1av\2",
            url,
        )
        return url.replace("#/", "")

    def _open_url_in_browser(self, url, timeout=15):
        url = self._normalize_media_url(url)
        m = re.search(r"youtube\.com/@([^/?#]+)", url)
        if m and re.search(r"[^\x00-\x7f]", m.group(1)):
            return False, f"疑似拼出来的中文频道链接（@{m.group(1)}），请先用 lookup_creator 查真实句柄"
        m = re.search(r"space\.bilibili\.com/([^/?#]+)", url)
        if m and not m.group(1).isdigit():
            return False, f"疑似拼出来的B站空间链接（{m.group(1)}），请先用 lookup_creator 查真实 UID"
        attempts = [
            ["open", url],
            ["open", "-a", "Safari", url],
            ["open", "-a", "Google Chrome", url],
        ]
        last_err = ""
        for cmd in attempts:
            try:
                proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
                if proc.returncode == 0:
                    return True, ""
                last_err = (proc.stderr or proc.stdout or "").strip()[:200]
            except Exception as exc:
                last_err = str(exc)
        return False, last_err

    def _open_and_audit(self, url, tool_name, args, action):
        ok, err = self._open_url_in_browser(url)
        if not ok:
            return {"error": err}
        result = {"ok": True, "action": action}
        self._audit(tool_name, args, result, True)
        return result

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
        """对搜索候选智能打分：强尊重引擎首条权威度与域名频次共识，降权百科/问答/SEO 仿站。"""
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
        """三级模糊网站解析：直连/书签 → 内存缓存 → 联网检索并按官网权威共识排序。"""
        raw = (raw or "").strip()
        if not raw:
            return None, "", []

        direct = self._normalize_url(raw)
        if direct:
            return direct, raw, []

        clean = self._strip_site_suffix(raw)
        if clean != raw:
            direct2 = self._normalize_url(clean)
            if direct2:
                return direct2, clean, []

        if hasattr(self, "_load_bookmarks"):
            bms = self._load_bookmarks()
            for b in bms:
                bname = (b.get("name") or "").strip()
                if bname and bname.casefold() in (raw.casefold(), clean.casefold()):
                    return b["url"], bname, []

        cache_key = clean.casefold()
        cached = self._cache_get("_site_cache", cache_key, 600)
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

        results = self._search_bing(search_q, use_cn=True, limit=8)
        if not _is_relevant(results):
            alt_q = f"{search_q} 网站" if re.search(r"[\u4e00-\u9fff]", search_q) else f"{clean} official website"
            found_rel = None
            for cand_res in (
                self._search_bing(alt_q, use_cn=True, limit=8),
                self._search_duckduckgo(search_q, limit=8),
                self._search_bing(search_q, use_cn=False, limit=8),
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
        self._cache_put("_site_cache", cache_key, resolved, max_size=128, ttl=600)
        return resolved

    def _tool_open_url(self, args):
        url = (args.get("url") or "").strip()
        target, title, cands = self._resolve_site_url(url)
        if not target:
            return {"error": f"无法识别或搜到网站：{url}（请检查名称或提供完整网址）"}
        label = f"{title}（{target}）" if (title and title != url and title != target) else target
        res = self._open_and_audit(target, "open_url", args, f"已在浏览器打开 {label}")
        if res.get("ok"):
            res["url"] = target
            if cands:
                res["resolved_from"] = url
                res["candidates"] = [{"title": c["title"], "url": c["url"]} for c in cands[:3]]
        return res

    def _tool_open_tab(self, args):
        url = (args.get("url") or "").strip()
        target, title, cands = self._resolve_site_url(url)
        if not target:
            return {"error": f"无法识别或搜到网站：{url}（请检查名称或提供完整网址）"}
        label = f"{title}（{target}）" if (title and title != url and title != target) else target
        res = self._open_and_audit(target, "open_tab", args, f"已在新标签页打开 {label}")
        if res.get("ok"):
            res["url"] = target
            if cands:
                res["resolved_from"] = url
                res["candidates"] = [{"title": c["title"], "url": c["url"]} for c in cands[:3]]
        return res

    # ---------- HTTP 抓取与 HTML 正文提取 ----------

    @staticmethod
    def _decode_html_bytes(raw_bytes):
        """按 HTML meta charset → UTF-8 → GB18030 顺序解码，避免中文网站乱码。"""
        head = raw_bytes[:4096].decode("ascii", errors="ignore")
        m = re.search(r'charset\s*=\s*["\']?\s*([a-zA-Z0-9_\-]+)', head, re.I)
        candidates = []
        if m:
            cs = m.group(1).lower()
            candidates.append("gb18030" if cs in ("gb2312", "gbk") else cs)
        candidates.extend(["utf-8", "gb18030"])
        for enc in dict.fromkeys(candidates):
            try:
                return raw_bytes.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw_bytes.decode("utf-8", errors="replace")

    def _curl_once(self, url, timeout, max_bytes, headers, proxy):
        marker = b"\n__HTTP_CODE__:"
        cmd = [
            "curl", "-sL", "--compressed", "--connect-timeout", "4", "--max-time", str(timeout),
            "-A", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "-H", "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
            "-w", "\n__HTTP_CODE__:%{http_code}",
        ]
        if proxy:
            cmd += ["-x", proxy]
        else:
            cmd += ["--noproxy", "*"]
        if headers:
            for key, value in headers.items():
                cmd += ["-H", f"{key}: {value}"]
        cmd.append(url)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 6)
        except Exception:
            return None
        if proc.returncode != 0 or not proc.stdout:
            return None
        raw = proc.stdout
        idx = raw.rfind(marker)
        if idx != -1:
            code_str = raw[idx + len(marker):].strip().decode("ascii", errors="ignore")
            raw = raw[:idx]
            if code_str.isdigit() and int(code_str) >= 400:
                return None
        if not raw:
            return None
        return self._decode_html_bytes(raw[:max_bytes])

    def _build_proxy_plans(self, url, use_proxy=None):
        """统一代理调度计划：国内站点直连优先，海外站点代理优先，支持显式强制/禁用。"""
        proxy = self._http_proxy()
        if use_proxy is True:
            return [proxy] if proxy else [""]
        if use_proxy is False:
            return [""]
        if self._is_domestic_url(url):
            return ["", proxy] if proxy else [""]
        return [proxy, ""] if proxy else [""]

    def _fetch_with_policy(self, url, timeout=15, max_bytes=2 * 1024 * 1024, headers=None, use_proxy=None, retries=1):
        """统一抓取策略 helper：集中管理代理顺序、超时控制与短退避重试。"""
        plans = self._build_proxy_plans(url, use_proxy=use_proxy)
        attempts = max(1, int(retries))
        for p in plans:
            for attempt in range(attempts):
                html_text = self._curl_once(url, timeout, max_bytes, headers, p)
                if html_text:
                    return html_text
                if attempt + 1 < attempts:
                    time.sleep(0.15)
        return None

    def _fetch_html(self, url, timeout=15, max_bytes=2 * 1024 * 1024, headers=None, use_proxy=None, retries=1):
        """用 curl 抓取网页 HTML：支持 gzip/br 解压、线程安全 TTL 内存缓存与统一重试/代理策略。"""
        cache_key = (url, use_proxy, tuple(sorted((headers or {}).items())))
        cached = self._cache_get("_html_cache", cache_key, WEB_CACHE_TTL)
        if cached is not None:
            return cached

        html_text = self._fetch_with_policy(
            url, timeout=timeout, max_bytes=max_bytes, headers=headers, use_proxy=use_proxy, retries=retries
        )
        if html_text:
            self._cache_put("_html_cache", cache_key, html_text, max_size=64, ttl=WEB_CACHE_TTL)
            return html_text
        return None

    @staticmethod
    def _html_to_text(raw_html):
        """提取页面标题、摘要和干净正文（去注释/脚本/样式/导航/页脚，完整解码 HTML5 实体）。"""
        title_m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw_html)
        title = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", title_m.group(1)))).strip() if title_m else ""
        desc_m = re.search(
            r'(?is)<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
            raw_html,
        ) or re.search(
            r'(?is)<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']',
            raw_html,
        )
        desc = re.sub(r"\s+", " ", _html.unescape(desc_m.group(1))).strip() if desc_m else ""

        cleaned = re.sub(r"(?s)<!--.*?-->", " ", raw_html)
        cleaned = re.sub(r"(?is)<(head|script|style|noscript|svg|nav|footer|aside)[^>]*>.*?</\1>", " ", cleaned)
        cleaned = re.sub(r"(?is)<br\s*/?>", "\n", cleaned)
        cleaned = re.sub(r"(?is)</(p|div|h[1-6]|li|tr|section|article|blockquote)>", "\n", cleaned)
        cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
        cleaned = _html.unescape(cleaned)
        lines = [re.sub(r"[ \t\xa0\u2002\u2003]+", " ", line).strip() for line in cleaned.splitlines()]
        body = "\n".join(line for line in lines if line)
        body = re.sub(r"\n{3,}", "\n\n", body)

        header_parts = []
        if title:
            header_parts.append(f"标题：{title}")
        if desc and desc not in body[:400]:
            header_parts.append(f"简介：{desc}")
        if header_parts:
            return "\n".join(header_parts) + ("\n\n" + body if body else "")
        return body

    # ---------- 真实网页检索引擎（Bing + DuckDuckGo，解包真实 URL） ----------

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
    def _extract_links_from_html(raw_html, base_url, limit=30):
        cleaned = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html or "")
        links = []
        seen = set()
        for href, inner in re.findall(r'(?is)<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', cleaned):
            href = _html.unescape(href).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full = urllib.parse.urljoin(base_url, href)
            if not full.startswith(("http://", "https://")) or full in seen:
                continue
            txt = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
            if not txt:
                continue
            seen.add(full)
            links.append({"text": txt[:120], "url": full})
            if len(links) >= limit:
                break
        return links

    @staticmethod
    def _needs_js_render(content):
        stripped = (content or "").strip()
        if len(stripped) < 40:
            return True
        if len(stripped) < 500 and _JS_STUB_RE.search(stripped):
            return True
        return False

    @staticmethod
    def _bing_results_relevant(results, query):
        """校验 Bing 返回结果是否与查询词相关，过滤 Bing 对无 Cookie 请求的静默截词投毒结果。"""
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
        raw = self._fetch_html(url, timeout=15, use_proxy=(False if use_cn else None))
        if not raw:
            return []
        engine_label = "bing_cn" if use_cn else "bing_intl"
        if _BING_RESULT_MARKER not in raw:
            self._note_structure_drift(query, engine_label, f"missing {_BING_RESULT_MARKER}")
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
            self._note_structure_drift(query, engine_label, "parsed 0 items from non-empty HTML")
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
        raw = self._fetch_html(url, timeout=12)
        if not raw:
            return []
        if _BRAVE_RESULT_MARKER not in raw:
            self._note_structure_drift(query, "brave", f"missing {_BRAVE_RESULT_MARKER}")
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
            self._note_structure_drift(query, "brave", "parsed 0 items from non-empty HTML")
        return results

    def _search_duckduckgo(self, query, limit=8, freshness=""):
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        ddg_df = {"day": "d", "week": "w", "month": "m", "year": "y"}.get(freshness)
        if ddg_df:
            url += f"&df={ddg_df}"
        raw = self._fetch_html(url, timeout=15)
        if not raw:
            return []
        if _DDG_RESULT_MARKER not in raw:
            self._note_structure_drift(query, "duckduckgo", f"missing {_DDG_RESULT_MARKER}")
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
                self._note_structure_drift(query, "duckduckgo", "parsed 0 items from non-empty HTML")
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
            self._note_structure_drift(query, "duckduckgo", "parsed 0 items from non-empty HTML")
        return results

    def _race_search(self, engines):
        """并发竞速前两个检索引擎：先返回非空结果即采纳，均失败再顺序回退剩余引擎。"""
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
        return fetch_instant_answer(query, self._fetch_html)

    def _run_search_engines(self, site, effective_query, raw_query, freshness):
        """执行单次搜索引擎查询（带内存 TTL 缓存与双引擎并发竞速：Brave + Bing + DuckDuckGo）。"""
        cache_key = (site, effective_query.casefold(), freshness)
        cached = self._cache_get("_search_cache", cache_key, WEB_CACHE_TTL)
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
                        "snippet": f"播放量：{v.get('view_count') or '未知'}",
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
                        "snippet": f"播放量：{v.get('view_count') or '未知'}",
                    }
                    for v in videos
                ]
        else:
            if site == "duckduckgo":
                order = [
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                    ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                    ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                ]
            elif site == "brave":
                order = [
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                    ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                ]
            else:
                order = [
                    ("brave", lambda: self._search_brave(effective_query, freshness=freshness)),
                    ("bing_cn", lambda: self._search_bing(effective_query, use_cn=True, freshness=freshness)),
                    ("duckduckgo", lambda: self._search_duckduckgo(effective_query, freshness=freshness)),
                    ("bing_intl", lambda: self._search_bing(effective_query, use_cn=False, freshness=freshness)),
                ]
            engine_used, results = self._race_search(order)
        if results:
            self._cache_put("_search_cache", cache_key, (engine_used, results), max_size=64, ttl=WEB_CACHE_TTL)
        return engine_used, results

    def _tool_search_web(self, args):
        site_raw = (args.get("site") or "bing").strip()
        site = self._normalize_site(site_raw) or "bing"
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
            return {"error": "搜索关键词不能为空"}

        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"正则表达式语法错误：{exc}"}

        if not compiled_rx and not site_filter_raw and re.match(r"^(?:https?://|www\.)\S+$", query, re.I):
            direct_url = query if re.match(r"^https?://", query, re.I) else "https://" + query
            opened = False
            if open_first or open_browser:
                ok, err = self._open_url_in_browser(direct_url)
                if not ok:
                    return {"error": f"打开网址失败：{err}"}
                opened = True
            direct_res = {
                "ok": True,
                "site": "direct",
                "query": query,
                "engine": "direct_url",
                "results": [{"title": direct_url, "url": direct_url, "snippet": "完整网址直达"}],
                "count": 1,
                "opened_in_browser": opened,
                "opened_url": direct_url if opened else "",
                "action": f"已直达完整网址：{direct_url}" if opened else f"已识别完整网址：{direct_url}",
            }
            self._audit("search_web", args, {"ok": True, "count": 1, "opened": opened, "direct": True}, True)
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
        self._clear_structure_drift(query)
        self._clear_structure_drift(effective_query)

        # 实时直出数据（天气/汇率/股价/指数/黄金/加密货币/世界时间）与网页搜索并发执行，零额外延迟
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

        # 渐进式自动放宽：若过严的 freshness 或 site_filter 导致 0 结果，自动逐级放宽重试
        if not results and effective_freshness:
            relaxed.append("dropped_freshness")
            effective_freshness = ""
            engine_used, results = self._run_search_engines(site, effective_query, query, "")

        if not results and (effective_site_filter or re.search(r"\bsite:\S+", effective_query, re.I)):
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

        if instant_answer and len(results) > 4:
            results = results[:4]

        page_excerpts = []
        if fetch_top > 0 and results and not instant_answer:
            # 多候选尝试：若首条结果（如反爬页）抓不到有效正文，自动顺延取下一条
            probe_targets = results[: min(len(results), fetch_top + 2)]
            with ThreadPoolExecutor(max_workers=len(probe_targets)) as ex:
                for exc_item in ex.map(self._fetch_excerpt, probe_targets):
                    if exc_item:
                        page_excerpts.append(exc_item)
                        if len(page_excerpts) >= fetch_top:
                            break

        drift_notes = self._pop_structure_drift(query, effective_query)
        degradation_notice = ""
        if not results and drift_notes:
            degradation_notice = (
                "已收到搜索页面 HTML 但解析出 0 条结果，站点结构疑似变化或触发反爬校验"
                f"（{'; '.join(drift_notes[:4])}）"
            )

        opened_url = ""
        opened = False
        if open_first and results:
            first_url = results[0]["url"]
            ok, _ = self._open_url_in_browser(first_url)
            if ok:
                opened = True
                opened_url = first_url
        elif open_browser or (not results and not instant_answer and compiled_rx is None):
            ok, err = self._open_url_in_browser(search_url)
            opened = ok
            if ok:
                opened_url = search_url
            elif not results and not instant_answer:
                err_res = {"error": f"联网检索失败且无法打开浏览器：{err}"}
                if degradation_notice:
                    err_res["degraded"] = True
                    err_res["degradation_notice"] = degradation_notice
                return err_res

        if compiled_rx is not None and not results:
            action = f"已检索「{effective_query}」（共 {unfiltered_count} 条），但没有结果匹配正则 {regex_str!r}"
        elif instant_answer:
            action = f"已获取「{effective_query}」实时数据" + (f"及 {len(results)} 条参考结果" if results else "")
        else:
            action = (
                f"已检索「{effective_query}」，找到 {len(results)} 条结果"
                + ("（已自动放宽过滤条件重试）" if relaxed else "")
                + (f"（正则 {regex_str!r} 过滤自 {unfiltered_count} 条）" if compiled_rx is not None else "")
                + (f"，并已并发读取前 {len(page_excerpts)} 篇正文" if page_excerpts else "")
                + (f"，并已打开 {opened_url}" if opened else "")
                if results else f"已在浏览器打开 {site} 搜索页：{effective_query}"
            )
            if not results and degradation_notice:
                action += f"（{degradation_notice}）"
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
        self._audit("search_web", args, {"ok": True, "count": len(results), "opened": opened}, True)
        return result

    # ---------- 网页内容抓取（含 WebKit 无头 JS 兜底、链接提取与正则提取） ----------

    def _tool_fetch_web(self, args):
        raw = (args.get("url") or "").strip()
        if not raw:
            return {"error": "url 不能为空（可填 'current' 直接抓取当前浏览器标签页）"}
        if is_current_page_ref(raw) and hasattr(self, "_get_current_tab"):
            info, err = self._get_current_tab(args.get("browser") or "")
            if err:
                return {"error": err}
            raw = info["url"]
        regex_str = (args.get("regex") or "").strip()
        extract_links = bool(args.get("extract_links", False))
        render_js = args.get("render_js")  # True=强制, False=禁用, None=自动兜底
        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"正则表达式语法错误：{exc}"}
        normalized, _, _ = self._resolve_site_url(raw)
        if not normalized:
            return {"error": f"无法识别或搜到网站：{raw}（例如 https://www.python.org、少数派 或 github.com/openai/codex）"}
        target = self._normalize_media_url(normalized)
        yt = shutil.which("yt-dlp")
        raw_html_text = ""
        rendered_links = None
        render_engine = "curl"
        try:
            if yt and ("youtube.com" in target or "youtu.be" in target or "bilibili.com" in target):
                content = self._fetch_video_or_channel(target, yt)
                render_engine = "yt-dlp"
                if not content.strip():
                    return {"error": "没能从该页面提取到内容（站点反爬或页面结构变化）"}
            else:
                content = ""
                if render_js is not True:
                    raw_html_text = self._fetch_html(target) or ""
                    if raw_html_text:
                        content = self._html_to_text(raw_html_text)
                rx_already_matched = compiled_rx is not None and bool(compiled_rx.search(content))
                should_fallback_js = (
                    render_js is True
                    or (
                        render_js is not False
                        and not rx_already_matched
                        and (not raw_html_text or self._needs_js_render(content))
                    )
                )
                if should_fallback_js:
                    try:
                        wk = native_render_webpage(target)
                        wk_text = (wk.get("text") or "").strip()
                        wk_title = (wk.get("title") or "").strip()
                        if wk_text:
                            content = f"标题：{wk_title}\n\n{wk_text}" if wk_title else wk_text
                            rendered_links = wk.get("links") or []
                            render_engine = "webkit"
                            if wk.get("url"):
                                target = wk["url"]
                    except Exception:
                        if not content.strip():
                            if not raw_html_text:
                                return {"error": f"抓取失败：{target}（静态抓取与 WebKit 渲染均未拿到内容）"}
                            return {"error": "页面没有提取到文字（JS 渲染兜底也未成功）"}
                if not content.strip() and compiled_rx is None:
                    return {"error": f"抓取失败或页面无文字：{target}"}
        except subprocess.TimeoutExpired:
            return {"error": "抓取超时（页面过大或网络慢）"}
        except Exception as exc:
            return {"error": f"抓取失败：{exc}"}

        links = None
        if extract_links:
            if rendered_links is not None:
                links = rendered_links[:30]
            elif raw_html_text:
                links = self._extract_links_from_html(raw_html_text, target, limit=30)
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
        return out

    # ---------- 安全文件下载 ----------

    @staticmethod
    def _infer_download_name(url):
        parsed = urllib.parse.urlparse(url)
        base = urllib.parse.unquote(os.path.basename((parsed.path or "").rstrip("/")))
        base = re.sub(r"[/\\:\x00-\x1f]", "_", base).strip(" .")
        if not base or len(base) > 160:
            base = f"download-{int(time.time())}"
        return base

    def _tool_download_file(self, args):
        """安全下载网络文件到 root 或主目录（默认 ~/Downloads），带确认与 200MB 上限。"""
        raw_url = (args.get("url") or "").strip()
        if is_current_page_ref(raw_url) and hasattr(self, "_get_current_tab"):
            info, err = self._get_current_tab()
            if err:
                return {"error": err}
            raw_url = info["url"]
        if not raw_url:
            return {"error": "url 不能为空"}
        url = self._normalize_url(raw_url) or raw_url
        if not re.match(r"^https?://", url, re.I):
            return {"error": f"仅支持 http/https 下载链接：{raw_url}"}

        raw_dst = (args.get("dst") or args.get("output") or "").strip()
        inferred = self._infer_download_name(url)
        if not raw_dst:
            dst = self._resolve(os.path.join("~/Downloads", inferred), write=True)
        else:
            dst = self._resolve(raw_dst, write=True)
            if os.path.isdir(dst) or raw_dst.endswith(("/", os.sep)):
                dst = self._resolve(os.path.join(dst, inferred), write=True)

        rel_dst = self._display(dst)
        if not self._ask([f"下载文件 {url} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}

        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        tmp_dst = dst + f".part.{os.getpid()}"
        proxy = self._http_proxy()
        plans = (["", proxy] if self._is_domestic_url(url) else [proxy, ""]) if proxy else [""]
        last_err = ""
        ok = False
        try:
            for p in plans:
                cmd = [
                    "curl", "-fsSL", "--connect-timeout", "8", "--max-time", "180",
                    "--max-filesize", str(_MAX_DOWNLOAD_BYTES),
                    "-A", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                    "-o", tmp_dst,
                ]
                cmd += ["-x", p] if p else ["--noproxy", "*"]
                cmd.append(url)
                try:
                    proc = subprocess.run(cmd, timeout=190, capture_output=True, text=True)
                except subprocess.TimeoutExpired:
                    last_err = "下载超时（180 秒）"
                    continue
                if proc.returncode == 0 and os.path.isfile(tmp_dst) and os.path.getsize(tmp_dst) > 0:
                    ok = True
                    break
                last_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:240]
            if not ok:
                return {"error": f"下载失败：{last_err}"}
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
            "action": f"已下载 {rel_dst}（{size} 字节）",
        }
        self._audit("download_file", args, result, True)
        return result
