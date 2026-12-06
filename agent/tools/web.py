"""Web search, webpage fetching, video search, creator lookup, and browser opening."""

import base64
import html as _html
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..config import (
    COMMON_SITES,
    CREATOR_SEARCH_URLS,
    DOMESTIC_DOMAINS,
    MAX_READ_CHARS,
    QWEN_AGENT_PROXY,
    SEARCH_URLS,
    SITE_NAMES,
    WEB_CACHE_TTL,
)


class WebToolsMixin:
    _proxy_cache = None
    _html_cache = {}
    _search_cache = {}
    _site_cache = {}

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
            QWEN_AGENT_PROXY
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
        # 包含点号且无空格视为明确域名或域名+路径（如 github.com/openai/codex、x.org）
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

    @staticmethod
    def _video_params(user_text, last_calls):
        site = WebToolsMixin._site_from_text(user_text)
        for name, args in reversed(last_calls):
            if name in ("search_video", "search_web", "search_creator", "lookup_creator"):
                q = args.get("query") or args.get("name") or ""
                if q:
                    return q, site or args.get("site") or None
        m = re.search(r"(?:播放|看|打开|搜)\s*(.{1,20}?)\s*(?:的)?\s*(?:视频|B站|bilibili|YouTube|油管)", user_text)
        if m and m.group(1).strip():
            return m.group(1).strip(), site
        cleaned = re.sub(
            r"(?:请|帮我|一下|打开|播放|看|搜|搜索|查找|B站|bilibili|哔哩哔哩|YouTube|youtube|油管|的|视频)",
            "",
            user_text,
        ).strip()
        if cleaned and re.search(r"播放|看|视频|搜|查找", user_text):
            return cleaned[:20], site
        return None, site

    @staticmethod
    def _creator_params(user_text, last_calls):
        site = WebToolsMixin._site_from_text(user_text)
        for name, args in reversed(last_calls):
            if name in ("lookup_creator", "search_creator"):
                n = args.get("name") or args.get("query") or ""
                if n:
                    return n, site or args.get("site") or None
            if name in ("open_url", "open_tab"):
                u = args.get("url") or ""
                m = re.search(r"(?:youtube\.com/@|space\.bilibili\.com/)([^/?#]+)", u)
                if m and not m.group(1).isdigit():
                    return m.group(1), site
        m = re.search(
            r"(?:打开|去|进入|访问)\s*(.{1,20}?)\s*(?:的)?\s*"
            r"(?:B站|bilibili|YouTube|油管)?\s*(?:主页|首页|空间|频道)",
            user_text,
        )
        if m:
            return m.group(1).strip(), site
        return None, site

    def _play_params(self, user_text, last_calls):
        query, site = self._video_params(user_text, last_calls)
        if query and re.match(r"^(他|她|它|他们|她们|其)", query.strip()):
            cname, _ = self._creator_params(user_text, last_calls)
            if cname and cname.casefold() not in SITE_NAMES:
                query = cname
        sort = ""
        if re.search(r"最近|最新|newest", user_text):
            sort = "最新"
        elif re.search(r"播放量|最高|热门", user_text):
            sort = "播放量"
        return query, site, sort

    def _auto_play(self, query, site, content, evidence_tools, sort=""):
        site = site or "bilibili"
        args = {"site": site, "query": query}
        if sort:
            args["sort"] = sort
        result = self.execute_tool("search_video", args)
        if not result.get("ok"):
            return False
        self.messages.append({
            "role": "assistant",
            "content": content,
            "tool_calls": [{"function": {"name": "search_video", "arguments": args}}],
        })
        self.messages.append({
            "role": "tool",
            "content": json.dumps(result, ensure_ascii=False),
        })
        evidence_tools.append("search_video")
        self.messages.append({
            "role": "system",
            "content": "search_video 已执行并打开视频页，请基于工具结果如实总结。",
        })
        return True

    def _auto_home(self, name, site, content, evidence_tools):
        site = site or "bilibili"
        key = (site, name)
        if key in self._failed_lookups:
            return False
        lr = self.execute_tool("lookup_creator", {"site": site, "name": name})
        if not (lr.get("ok") and lr.get("url")):
            self._failed_lookups.add(key)
            return False
        ok2, err2 = self._open_url_in_browser(lr["url"])
        result = (
            {"ok": True, "action": f"已打开 {name} 的主页 {lr['url']}"}
            if ok2 else {"error": err2}
        )
        self.messages.append({
            "role": "assistant",
            "content": content,
            "tool_calls": [{"function": {"name": "lookup_creator", "arguments": {"site": site, "name": name}}}],
        })
        self.messages.append({
            "role": "tool",
            "content": json.dumps({"ok": True, "site": site, "name": name, "url": lr["url"]}, ensure_ascii=False),
        })
        self.messages.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "open_url", "arguments": {"url": lr["url"]}}}],
        })
        self.messages.append({
            "role": "tool",
            "content": json.dumps(result, ensure_ascii=False),
        })
        evidence_tools.append("lookup_creator")
        evidence_tools.append("open_url")
        self.messages.append({
            "role": "system",
            "content": "已代为查询并打开真实主页，请基于工具结果如实总结。",
        })
        return True

    # ---------- 浏览器打开 ----------

    @staticmethod
    def _normalize_media_url(url):
        url = re.sub(
            r"(https?://www\.bilibili\.com/video/)(\d+)(?:[#/]*)$",
            r"\1av\2",
            url,
        )
        return url.replace("#/", "")

    @staticmethod
    def _add_youtube_autoplay(url):
        if ("youtube.com/watch" in url or "youtu.be/" in url) and "autoplay=" not in url:
            sep = "&" if "?" in url else "?"
            url += f"{sep}autoplay=1"
        return url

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

        # 1. 搜索引擎原始排名权重（头部权威度最高）
        rank_bonus = [34, 20, 12, 6, 2]
        score = rank_bonus[rank] if rank < len(rank_bonus) else 0

        # 2. 同域名在结果中多次出现 = 极强的官网权威共识（如 luogu.com.cn、huggingface.co）
        freq = host_counts.get(host_core, 1)
        if freq >= 2:
            score += min(30, (freq - 1) * 20)

        # 3. 百科/问答/自媒体聚合页强降权（除非用户要找的就是该站本身）
        is_agg = any(host == d or host.endswith("." + d) for d in cls._AGGREGATOR_HOSTS)
        if is_agg and not (q_ascii and len(q_ascii) >= 3 and q_ascii in host):
            score -= 60

        # 4. 明显非官网的第三方托管/导航/仿站降权
        if host.endswith(".github.io") or host.endswith(".gitee.io") or "producthub" in host:
            score -= 26

        # 5. 根路径适度加分（不让仿站仅靠根目录盖过权威域名）
        if path == "" or path.lower() in ("index.html", "index.htm", "home", "cn", "zh-cn", "en"):
            score += 14
        elif path.count("/") == 0 and len(path) <= 16:
            score += 6

        # 6. 英文/拼音域名核心匹配（精确主域名加分更高，防 xxxzh.com 仿站）
        domain_label = host_core.split(".")[0].replace("-", "")
        if q_ascii and len(q_ascii) >= 2:
            if domain_label == q_ascii:
                score += 42
            elif q_ascii in domain_label:
                score += 18

        # 7. 标题相关性（弱化“官网”字眼权重，避免 SEO 仿站刷分）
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
        # 若最佳结果是官网的登录页/列表页等二级子页，自动归一到官网首页（排除 github/zhihu 等多用户平台）
        parsed = urllib.parse.urlparse(best["url"])
        host_core = re.sub(r"^www\.", "", (parsed.hostname or "").lower())
        if (
            parsed.path.strip("/")
            and host_core not in ("github.com", "gitlab.com", "zhihu.com", "space.bilibili.com")
            and re.search(r"^(?:auth|login|signin|problem|list|portal|index|home|zh-cn|en)(?:/|$)", parsed.path.strip("/"), re.I)
        ):
            best["url"] = f"{parsed.scheme}://{parsed.netloc}/"
        return best, ordered[:4]

    def _resolve_site_url(self, raw):
        """三级模糊网站解析：
        0) 完整 URL / 域名 / COMMON_SITES（含去“官网/网站”后缀）/ 本地书签；
        1) 内存缓存（10 分钟 TTL）；
        2) 并发联网检索真实官网并按权威共识智能排序（过滤百科/问答/SEO 仿站）。
        返回 (url, title, candidates) 或 (None, "", [])。
        """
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
        now = time.monotonic()
        cached = self._site_cache.get(cache_key)
        if cached and now - cached[0] < 600:
            return cached[1]

        # 驼峰英文名自动分词（前缀 ≥3 字母才拆：HuggingFace → Hugging Face，同时保留 arXiv/iPhone/eBay）
        # 优先使用直连 cn.bing.com，并对结果做相关性校验（过滤偶发无 Cookie 限流脏页）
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
        if len(self._site_cache) > 128:
            self._site_cache.clear()
        self._site_cache[cache_key] = (now, resolved)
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

    def _fetch_html(self, url, timeout=15, max_bytes=2 * 1024 * 1024, headers=None, use_proxy=None):
        """用 curl 抓取网页 HTML：支持 gzip/br 解压、连接超时快速失败、TTL 内存缓存与国内外智能代理回退。"""
        cache_key = (url, use_proxy, tuple(sorted((headers or {}).items())))
        now = time.monotonic()
        cached = self._html_cache.get(cache_key)
        if cached and now - cached[0] < WEB_CACHE_TTL:
            return cached[1]

        proxy = self._http_proxy()
        if use_proxy is True:
            plans = [proxy] if proxy else [""]
        elif use_proxy is False:
            plans = [""]
        elif self._is_domestic_url(url):
            plans = ["", proxy] if proxy else [""]
        else:
            plans = [proxy, ""] if proxy else [""]

        for p in plans:
            html_text = self._curl_once(url, timeout, max_bytes, headers, p)
            if html_text:
                if len(self._html_cache) > 64:
                    self._html_cache.clear()
                self._html_cache[cache_key] = (now, html_text)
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

    def _search_bing(self, query, use_cn=False, limit=8):
        if use_cn:
            url = "https://cn.bing.com/search?q=" + urllib.parse.quote(query)
        else:
            mkt = "zh-CN" if re.search(r"[\u4e00-\u9fff]", query) else "en-US"
            url = f"https://www.bing.com/search?q={urllib.parse.quote(query)}&mkt={mkt}&setlang={mkt}"
        raw = self._fetch_html(url, timeout=15, use_proxy=(False if use_cn else None))
        if not raw:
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
        return results

    def _search_duckduckgo(self, query, limit=8):
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        raw = self._fetch_html(url, timeout=15)
        if not raw:
            return []
        results = []
        seen = set()
        blocks = re.findall(r'<div class="result results_links[^>]*>.*?</div>\s*</div>', raw, re.S)
        if not blocks:
            # 简化回退解析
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

    def _tool_search_web(self, args):
        site_raw = (args.get("site") or "bing").strip()
        site = self._normalize_site(site_raw) or "bing"
        query = (args.get("query") or "").strip()
        open_first = bool(args.get("open_first", False))
        open_browser = bool(args.get("open_browser", False))
        regex_str = (args.get("regex") or "").strip()
        if not query:
            return {"error": "搜索关键词不能为空"}

        compiled_rx = None
        if regex_str:
            try:
                compiled_rx = re.compile(regex_str, re.I)
            except re.error as exc:
                return {"error": f"正则表达式语法错误：{exc}"}

        # 若 query 本身已是完整 URL（http(s):// 或 www.），无需走搜索引擎，毫秒级直达
        if not compiled_rx and re.match(r"^(?:https?://|www\.)\S+$", query, re.I):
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

        template = SEARCH_URLS.get(site) or SEARCH_URLS["bing"]
        search_url = template.format(urllib.parse.quote(query))

        cache_key = (site, query.casefold())
        now = time.monotonic()
        cached = self._search_cache.get(cache_key)
        if cached and now - cached[0] < WEB_CACHE_TTL:
            engine_used, results = cached[1]
        else:
            results = []
            engine_used = ""
            if site in ("bilibili", "b站", "哔哩哔哩"):
                videos = self._bili_search_videos(query, 6)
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
                videos, _ = self._ytdlp_search("ytsearch", 6, query)
                if videos:
                    engine_used = "yt-dlp"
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
                        ("duckduckgo", lambda: self._search_duckduckgo(query)),
                        ("bing_cn", lambda: self._search_bing(query, use_cn=True)),
                        ("bing_intl", lambda: self._search_bing(query, use_cn=False)),
                    ]
                else:
                    # 直连 cn.bing.com + DuckDuckGo 竞速，避开共享代理 IP 在 bing_intl 上触发的反爬脏结果
                    order = [
                        ("bing_cn", lambda: self._search_bing(query, use_cn=True)),
                        ("duckduckgo", lambda: self._search_duckduckgo(query)),
                        ("bing_intl", lambda: self._search_bing(query, use_cn=False)),
                    ]
                engine_used, results = self._race_search(order)
            if results:
                if len(self._search_cache) > 64:
                    self._search_cache.clear()
                self._search_cache[cache_key] = (now, (engine_used, results))

        unfiltered_count = len(results)
        if compiled_rx is not None and results:
            results = [
                it for it in results
                if compiled_rx.search(f"{it.get('title', '')} {it.get('url', '')} {it.get('snippet', '')}")
            ]

        opened_url = ""
        opened = False
        if open_first and results:
            first_url = results[0]["url"]
            ok, _ = self._open_url_in_browser(first_url)
            if ok:
                opened = True
                opened_url = first_url
        elif open_browser or (not results and compiled_rx is None):
            ok, err = self._open_url_in_browser(search_url)
            opened = ok
            if ok:
                opened_url = search_url
            elif not results:
                return {"error": f"联网检索失败且无法打开浏览器：{err}"}

        if compiled_rx is not None and not results:
            action = f"已检索「{query}」（共 {unfiltered_count} 条），但没有结果匹配正则 {regex_str!r}"
        else:
            action = (
                f"已检索「{query}」，找到 {len(results)} 条结果"
                + (f"（正则 {regex_str!r} 过滤自 {unfiltered_count} 条）" if compiled_rx is not None else "")
                + (f"，并已打开 {opened_url}" if opened else "")
                if results else f"已在浏览器打开 {site} 搜索页：{query}"
            )
        result = {
            "ok": True,
            "site": site,
            "query": query,
            "search_url": search_url,
            "engine": engine_used or "browser_only",
            "results": results,
            "count": len(results),
            "opened_in_browser": opened,
            "opened_url": opened_url,
            "action": action,
        }
        if regex_str:
            result["regex"] = regex_str
        self._audit("search_web", args, {"ok": True, "count": len(results), "opened": opened}, True)
        return result

    # ---------- 视频搜索（yt-dlp + B站官方 API） ----------

    def _ytdlp_search(self, prefix, count, query, full_only=False):
        """用 yt-dlp 搜索视频，始终返回真实网页链接（绝不返回 googlevideo.com CDN 流地址）。"""
        yt = shutil.which("yt-dlp")
        if not yt:
            return None, "缺少 yt-dlp，请先安装：pip3 install --user yt-dlp （或 brew install yt-dlp），装完重试"
        modes = [(False, 90)] if full_only else [(True, 45), (False, 90)]
        for flat, timeout in modes:
            cmd = [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
            proxy = self._http_proxy()
            if proxy and "bilisearch" not in prefix:
                cmd += ["--proxy", proxy]
            if flat:
                cmd.append("--flat-playlist")
            cmd.append(f"{prefix}{count}:{query}")
            try:
                proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
            except subprocess.TimeoutExpired:
                continue
            entries = []
            for line in proc.stdout.splitlines():
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                vid = data.get("id") or ""
                # 修复：完整模式下的 data["url"] 是临时 CDN 流链接（googlevideo.com/videoplayback），必须优先取 webpage_url
                raw_url = data.get("webpage_url") or data.get("original_url") or ""
                if not raw_url:
                    cand = data.get("url") or ""
                    if cand.startswith("http") and "googlevideo.com" not in cand and "videoplayback" not in cand:
                        raw_url = cand
                if not raw_url and vid:
                    if "ytsearch" in prefix:
                        raw_url = f"https://www.youtube.com/watch?v={vid}"
                    elif "bilisearch" in prefix:
                        raw_url = f"https://www.bilibili.com/video/{vid}"
                if not raw_url or "http" not in raw_url:
                    continue
                url = self._normalize_media_url(raw_url)
                if "ytsearch" in prefix:
                    url = self._add_youtube_autoplay(url)
                entries.append({
                    "title": data.get("title") or "无标题",
                    "url": url,
                    "view_count": data.get("view_count"),
                })
                if len(entries) >= count:
                    break
            if entries and "bilisearch" in prefix:
                nums = []
                for e in entries:
                    m = re.search(r"/video/(?:av)?(\d+)", e["url"])
                    nums.append(m.group(1) if m else None)
                unique = list(dict.fromkeys(n for n in nums if n))
                if unique:
                    with ThreadPoolExecutor(max_workers=4) as ex:
                        bvids = list(ex.map(self._resolve_bili_bvid, unique))
                    bv_by_num = dict(zip(unique, bvids))
                    for e, n in zip(entries, nums):
                        if n and bv_by_num.get(n):
                            e["url"] = f"https://www.bilibili.com/video/{bv_by_num[n]}"
            if entries:
                return entries, ""
            if not flat and proc.returncode != 0:
                return None, (proc.stderr or proc.stdout or "")[-300:]
        return None, "没有搜到结果（站点可能反爬，稍后重试，或改用 search_web 检索）"

    def _tool_search_video(self, args):
        site = self._normalize_site(args.get("site") or "")
        query = (args.get("query") or "").strip()
        try:
            index = max(1, int(args.get("index") or 1))
        except (TypeError, ValueError):
            index = 1
        sort_raw = (args.get("sort") or "").strip()
        if sort_raw in ("播放量", "播放量最高", "最高播放量", "views", "view", "click"):
            sort = "views"
        elif sort_raw in ("最新", "最新发布", "newest", "new", "pubdate"):
            sort = "newest"
        else:
            sort = ""
        if not query:
            return {"error": "搜索关键词不能为空"}
        if site in ("youtube", "油管"):
            count = max(index, 5)
            if sort == "views":
                results, err = self._ytdlp_search("ytsearch", max(index, 10), query, full_only=True)
                if results:
                    results = sorted(results, key=lambda e: e.get("view_count") or 0, reverse=True)
            elif sort == "newest":
                results, err = self._ytdlp_search("ytsearchdate", count, query)
            else:
                results, err = self._ytdlp_search("ytsearch", count, query)
        elif site in ("bilibili", "b站", "哔哩哔哩"):
            count = max(index, 5)
            order = {"views": "click", "newest": "pubdate"}.get(sort, "")
            results = self._bili_search_videos(query, count, order)
            err = ""
            if not results:
                results, err = self._ytdlp_search("bilisearch", count, query)
            if sort == "views" and results:
                results = sorted(results, key=lambda e: e.get("view_count") or 0, reverse=True)
        else:
            return {"error": f"site 只支持 youtube / bilibili，收到：{site}"}
        if not results:
            return {"error": err}
        if index > len(results):
            return {"error": f"只找到 {len(results)} 条结果，没有第 {index} 条"}
        target = results[index - 1]
        ok, open_err = self._open_url_in_browser(target["url"])
        if not ok:
            return {"error": f"打开视频失败：{open_err}"}
        result = {
            "ok": True,
            "action": f"已打开第 {index} 个视频：{target['title'][:60]}",
            "top": results[:5],
            "opened": target,
        }
        self._audit("search_video", args, result, True)
        return result

    def _tool_search_creator(self, args):
        site = self._normalize_site(args.get("site") or "")
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "创作者名称不能为空"}
        template = CREATOR_SEARCH_URLS.get(site)
        if not template:
            return {"error": f"不支持的站点：{site}（支持 youtube / bilibili）"}
        url = template.format(urllib.parse.quote(name))
        return self._open_and_audit(url, "search_creator", args, f"已打开 {site} 创作者搜索：{name}")

    # ---------- 创作者真实频道/UID 查找 ----------

    def _tool_lookup_creator(self, args):
        site = self._normalize_site(args.get("site") or "")
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "创作者名称不能为空"}
        if site in ("youtube", "油管"):
            search_url = "https://www.youtube.com/results?search_query={}&sp=EgIQAg%3D%3D".format(
                urllib.parse.quote(name)
            )
            html_text = self._fetch_html(search_url)
            handles = re.findall(r'"canonicalBaseUrl":"(/@[^"]+)"', html_text) if html_text else []
            if not handles:
                handles = re.findall(r'"url":"(/@[\w.\-]+)"', html_text) if html_text else []
            seen = list(dict.fromkeys(handles))
            if seen:
                handle = seen[0]
                return {
                    "ok": True,
                    "site": "youtube",
                    "name": name,
                    "handle": handle,
                    "url": "https://www.youtube.com" + handle,
                    "candidates": seen[:5],
                }
            channels = self._yt_search_channels(name)
            if not channels:
                channels = self._yt_bing_channels(name)
            if channels:
                first = channels[0]
                return {
                    "ok": True,
                    "site": "youtube",
                    "name": name,
                    "handle": first["url"].split("/")[-1],
                    "url": first["url"],
                    "candidates": [f"{c['name'] or name}（{c['url']}）" for c in channels],
                }
            return {
                "error": f"在 YouTube 没找到创作者：{name}（可打开搜索页人工确认：{search_url}）。"
                "若终端连不上 YouTube，请设置 QWEN_AGENT_PROXY（如 http://127.0.0.1:7890）后重试",
            }
        if site in ("bilibili", "b站", "哔哩哔哩"):
            search_url = "https://search.bilibili.com/upuser?keyword={}".format(urllib.parse.quote(name))
            users = self._bili_search_users(name)
            if not users:
                html_text = self._fetch_html(search_url, headers={"Referer": "https://search.bilibili.com/"})
                mids = []
                if html_text:
                    mids = re.findall(r'"mid"\s*:\s*"?(\d{3,})"?', html_text)
                    if not mids:
                        mids = re.findall(r'data-mid="(\d+)"', html_text)
                    if not mids:
                        mids = re.findall(r'space\.bilibili\.com/(\d+)', html_text)
                seen = list(dict.fromkeys(mids))
                users = [{"uid": uid, "uname": name} for uid in seen[:5]]
            if not users:
                # 兜底：通过 Bing 解包真实 space.bilibili.com/<uid>
                bing_res = self._search_bing(f'site:space.bilibili.com "{name}"', use_cn=True, limit=6)
                seen = []
                for item in bing_res:
                    m = re.search(r"space\.bilibili\.com/(\d+)", item["url"])
                    if m and m.group(1) not in seen:
                        seen.append(m.group(1))
                users = [{"uid": uid, "uname": name} for uid in seen[:5]]
            if users:
                first = users[0]
                return {
                    "ok": True,
                    "site": "bilibili",
                    "name": name,
                    "uid": first["uid"],
                    "url": f"https://space.bilibili.com/{first['uid']}",
                    "candidates": [f"{u['uname']}（UID {u['uid']}）" for u in users],
                }
            return {
                "error": f"暂时无法解析B站UP主：{name}（API 和页面都没拿到结果，可能是反爬；"
                f"可打开搜索页人工确认：{search_url}）",
            }
        return {"error": f"不支持的站点：{site}（支持 youtube / bilibili）"}

    def _bili_search_users(self, name):
        api_url = (
            "https://api.bilibili.com/x/web-interface/search/type"
            "?search_type=bili_user&keyword=" + urllib.parse.quote(name)
        )
        raw = self._fetch_html(
            api_url, timeout=15, max_bytes=500000,
            headers={"Referer": "https://search.bilibili.com/"},
        )
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if data.get("code") != 0:
            return []
        result = data.get("data", {}).get("result") or []
        users = []
        for item in result[:5]:
            mid = item.get("mid")
            if mid:
                users.append({"uid": str(mid), "uname": item.get("uname") or name})
        return users

    def _bili_search_videos(self, query, count, order=""):
        params = f"search_type=video&keyword={urllib.parse.quote(query)}"
        if order:
            params += f"&order={order}"
        url = f"https://api.bilibili.com/x/web-interface/search/type?{params}"
        raw = self._fetch_html(
            url, timeout=15, max_bytes=1000000,
            headers={"Referer": "https://search.bilibili.com/"},
        )
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if data.get("code") != 0:
            return []
        entries = []
        for item in (data.get("data", {}).get("result") or [])[:count]:
            bvid = item.get("bvid")
            if not bvid:
                continue
            title = _html.unescape(re.sub(r"<[^>]+>", "", item.get("title") or ""))
            entries.append({
                "title": title,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "view_count": item.get("play"),
                "pubdate": item.get("pubdate"),
            })
        return entries

    def _yt_search_channels(self, name):
        yt = shutil.which("yt-dlp")
        if not yt:
            return []
        try:
            proxy = self._http_proxy()
            proc = subprocess.run(
                [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
                + (["--proxy", proxy] if proxy else [])
                + [f"ytsearch5:{name}"],
                timeout=60, capture_output=True, text=True,
            )
        except subprocess.TimeoutExpired:
            return []
        channels = []
        seen_urls = set()
        for line in proc.stdout.splitlines():
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            channel_url = data.get("channel_url") or data.get("uploader_url") or ""
            channel_name = data.get("channel") or data.get("uploader") or name
            if channel_url and "youtube.com" in channel_url and channel_url not in seen_urls:
                seen_urls.add(channel_url)
                channels.append({"name": channel_name, "url": channel_url})
            if len(channels) >= 5:
                break
        return channels

    def _yt_bing_channels(self, name):
        results = self._search_bing(f'youtube channel "{name}"', use_cn=not bool(self._http_proxy()), limit=8)
        channels = []
        seen = set()
        for item in results:
            u = item["url"]
            m = re.search(r"(https://www\.youtube\.com/(?:@[\w.\-]+|channel/UC[\w\-]+))", u)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                channels.append({"name": item["title"] or name, "url": m.group(1)})
        return channels[:5]

    def _resolve_bili_bvid(self, vid):
        """B站数字视频 id → 通过官方 API 查真实 BV id；失败返回 None。"""
        try:
            raw = self._fetch_html(
                f"https://api.bilibili.com/x/web-interface/view?aid={vid}",
                timeout=8, max_bytes=300000,
            )
            if not raw:
                return None
            data = json.loads(raw)
            if data.get("code") == 0 and data.get("data", {}).get("bvid"):
                return data["data"]["bvid"]
        except Exception:
            pass
        return None

    def _resolve_bili_view(self, bvid):
        """根据 BV 号查 B站视频真实标题与播放量（用于补全 yt-dlp 扁平列表缺失的标题）。"""
        try:
            raw = self._fetch_html(
                f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
                timeout=8, max_bytes=300000,
            )
            if not raw:
                return None
            data = json.loads(raw)
            if data.get("code") == 0 and data.get("data"):
                info = data["data"]
                return {
                    "title": info.get("title") or "",
                    "views": (info.get("stat") or {}).get("view"),
                }
        except Exception:
            pass
        return None

    # ---------- 网页内容抓取 ----------

    def _tool_fetch_web(self, args):
        raw = (args.get("url") or "").strip()
        if not raw:
            return {"error": "url 不能为空"}
        regex_str = (args.get("regex") or "").strip()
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
        try:
            if yt and ("youtube.com" in target or "youtu.be" in target or "bilibili.com" in target):
                is_channel = (
                    "youtube.com/@" in target or "/channel/" in target
                    or "space.bilibili.com" in target
                )
                if is_channel:
                    page = target.rstrip("/")
                    if "youtube.com" in page and not page.endswith("/videos"):
                        page += "/videos"
                    proxy = self._http_proxy()
                    cmd = [
                        yt, "--ignore-errors", "--no-warnings", "--flat-playlist",
                        "--playlist-items", "1-10", "--dump-json",
                    ]
                    if proxy and "bilibili.com" not in page:
                        cmd += ["--proxy", proxy]
                    cmd.append(page)
                    proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
                    items = []
                    for line in proc.stdout.splitlines():
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        item_url = data.get("webpage_url") or data.get("url") or data.get("id") or ""
                        items.append({
                            "title": (data.get("title") or "").strip(),
                            "url": item_url,
                        })
                        if len(items) >= 10:
                            break
                    # B站空间 flat-playlist 常缺失标题，通过官方 view API 并发补全真实标题与播放量
                    if "space.bilibili.com" in target and items:
                        missing_bv = []
                        for it in items:
                            if not it["title"]:
                                m = re.search(r"(BV[0-9A-Za-z]+)", it["url"])
                                if m:
                                    missing_bv.append((it, m.group(1)))
                        if missing_bv:
                            with ThreadPoolExecutor(max_workers=4) as ex:
                                metas = list(ex.map(lambda p: self._resolve_bili_view(p[1]), missing_bv))
                            for (it, _), meta in zip(missing_bv, metas):
                                if meta and meta.get("title"):
                                    v_str = f"（播放 {meta['views']}）" if meta.get("views") is not None else ""
                                    it["title"] = f"{meta['title']}{v_str}"
                    lines = [f"- {it['title'] or '无标题'}  {it['url']}" for it in items]
                    content = "频道/空间最近内容：\n" + "\n".join(lines) if lines else ""
                else:
                    proxy = self._http_proxy()
                    proc = subprocess.run(
                        [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
                        + (["--proxy", proxy] if (proxy and "bilibili.com" not in target) else [])
                        + [target],
                        timeout=60, capture_output=True, text=True,
                    )
                    content = ""
                    for line in proc.stdout.splitlines():
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        parts = [
                            f"标题：{data.get('title') or '无标题'}",
                            f"作者：{data.get('uploader') or data.get('channel') or '未知'}",
                            f"播放量：{data.get('view_count') or '未知'}",
                        ]
                        desc = (data.get("description") or "").strip()
                        if desc:
                            parts.append(f"简介：{desc[:1000]}")
                        content = "\n".join(parts)
                        break
                if not content.strip():
                    return {"error": "没能从该页面提取到内容（站点反爬或页面结构变化）"}
            else:
                raw_html_text = self._fetch_html(target) or ""
                if not raw_html_text:
                    return {"error": f"抓取失败：{target}（网络不通、HTTP 错误或站点拦截）"}
                content = self._html_to_text(raw_html_text)
                if not content.strip() and compiled_rx is None:
                    return {"error": "页面没有提取到文字（可能是纯 JS 渲染）"}
        except subprocess.TimeoutExpired:
            return {"error": "抓取超时（页面过大或网络慢）"}
        except Exception as exc:
            return {"error": f"抓取失败：{exc}"}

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
            # 若正文无命中（如提取 href 中的链接），自动在原始 HTML 属性中也匹配一次
            if not matched_values and raw_html_text:
                for m in compiled_rx.finditer(raw_html_text):
                    val = _html.unescape(m.group(0)).strip()
                    if val and val not in seen_vals:
                        seen_vals.add(val)
                        matched_values.append(val)
                        if len(matched_values) >= 50:
                            break
            return {
                "ok": True,
                "url": target,
                "regex": regex_str,
                "match_count": len(matched_values),
                "matches": matched_values[:50],
                "matched_lines": matched_lines[:50],
                "content": "\n".join(matched_lines[:50])[:MAX_READ_CHARS] if matched_lines else content[:4000],
            }

        truncated = len(content) > MAX_READ_CHARS
        return {
            "url": target,
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }
