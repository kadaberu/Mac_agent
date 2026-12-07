"""HTTP curl transport, proxy auto-probing, thread-safe TTL caches, HTML text/link extraction, and browser opening."""

import html as _html
import ipaddress
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from ..config import (
    COMMON_SITES,
    DOMESTIC_DOMAINS,
    MAC_AGENT_PROXY,
    WEB_CACHE_TTL,
)

_JS_STUB_RE = re.compile(
    r"enable javascript|turn on javascript|javascript is required|javascript is disabled|"
    r"please enable cookies|请开启\s*javascript|请启用\s*javascript|浏览器不支持\s*javascript",
    re.I,
)


class HttpClientMixin:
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
            cur = dict(HttpClientMixin._drift_notes)
            if len(cur) > 64:
                cur = {}
            entries = list(cur.get(key) or [])
            note = f"{engine}: {reason}"
            if note not in entries:
                entries.append(note)
            cur[key] = entries
            HttpClientMixin._drift_notes = cur

    @classmethod
    def _clear_structure_drift(cls, query):
        key = (query or "").strip().casefold()
        if not key:
            return
        with cls._cache_lock:
            if key in HttpClientMixin._drift_notes:
                cur = dict(HttpClientMixin._drift_notes)
                cur.pop(key, None)
                HttpClientMixin._drift_notes = cur

    @classmethod
    def _pop_structure_drift(cls, *queries):
        notes = []
        with cls._cache_lock:
            cur = dict(HttpClientMixin._drift_notes)
            changed = False
            for q in queries:
                key = (q or "").strip().casefold()
                if key and key in cur:
                    for item in cur.pop(key):
                        if item not in notes:
                            notes.append(item)
                    changed = True
            if changed:
                HttpClientMixin._drift_notes = cur
        return notes

    @classmethod
    def _cache_get(cls, attr, key, ttl):
        """Thread-safe TTL cache read (atomic snapshot under lock)."""
        now = time.monotonic()
        with cls._cache_lock:
            cache = getattr(HttpClientMixin, attr)
            entry = cache.get(key)
        if entry and (now - entry[0]) < ttl:
            return entry[1]
        return None

    @classmethod
    def _cache_put(cls, attr, key, value, max_size, ttl=WEB_CACHE_TTL):
        """Thread-safe TTL cache write using atomic dict replacement on eviction."""
        now = time.monotonic()
        with cls._cache_lock:
            cur = getattr(HttpClientMixin, attr)
            if len(cur) >= max_size:
                pruned = {k: v for k, v in cur.items() if (now - v[0]) < ttl}
                new_cache = {} if len(pruned) >= max_size else pruned
                new_cache[key] = (now, value)
                setattr(HttpClientMixin, attr, new_cache)
            else:
                new_cache = dict(cur)
                new_cache[key] = (now, value)
                setattr(HttpClientMixin, attr, new_cache)

    # ---------- 代理自动探测 ----------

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

    # ---------- URL 与站点归一化及协议 / SSRF 安全校验 ----------

    _ALLOWED_URL_SCHEMES = ("http", "https")
    _BLOCKED_HOST_EXACT = frozenset({
        "localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
        "metadata.google.internal", "metadata.goog", "metadata",
    })
    _BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")

    @staticmethod
    def _has_explicit_scheme(raw):
        return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", (raw or "").strip()))

    @classmethod
    def _is_http_url(cls, url):
        try:
            parsed = urllib.parse.urlparse((url or "").strip())
            return parsed.scheme.lower() in cls._ALLOWED_URL_SCHEMES and bool(parsed.hostname)
        except Exception:
            return False

    @classmethod
    def _is_blocked_ip(cls, ip_obj):
        return (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )

    @classmethod
    def _validate_public_http_url(cls, url):
        """严格校验外部请求 URL：仅允许 http/https，阻止 file:// 等任意协议及回环/内网/元数据 SSRF。"""
        u = (url or "").strip()
        try:
            parsed = urllib.parse.urlparse(u)
        except Exception:
            return False, f"无效 URL：{u}"
        scheme = (parsed.scheme or "").lower()
        if scheme not in cls._ALLOWED_URL_SCHEMES:
            return False, f"安全策略仅允许 http/https 协议，已拒绝：{scheme or '(无协议)'}://"
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            return False, f"URL 缺少有效主机名：{u}"
        if host in cls._BLOCKED_HOST_EXACT or any(host.endswith(sfx) for sfx in cls._BLOCKED_HOST_SUFFIXES):
            return False, f"安全策略禁止抓取本机或内网地址（SSRF 防护）：{host}"
        # 1) 字面 IP 校验（涵盖 IPv4 / IPv6 / IPv4-mapped IPv6）
        try:
            ip_obj = ipaddress.ip_address(host)
            mapped = getattr(ip_obj, "ipv4_mapped", None)
            if cls._is_blocked_ip(ip_obj) or (mapped is not None and cls._is_blocked_ip(mapped)):
                return False, f"安全策略禁止抓取内网/回环 IP（SSRF 防护）：{host}"
            return True, ""
        except ValueError:
            pass
        # 2) DNS 解析结果校验（若离线或走代理导致解析失败，放行给后续网络层；若解析到内网/回环 IP 则直接拦截）
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            for _fam, _type, _proto, _canon, sockaddr in infos:
                ip_str = sockaddr[0].split("%", 1)[0]
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                    mapped = getattr(ip_obj, "ipv4_mapped", None)
                    if cls._is_blocked_ip(ip_obj) or (mapped is not None and cls._is_blocked_ip(mapped)):
                        return False, f"安全策略拦截：{host} 解析到内网/回环地址 {ip_str}（SSRF 防护）"
                except ValueError:
                    continue
        except OSError:
            pass
        return True, ""

    def _guard_exfiltration(self, target_url, tool_name):
        """防间接提示注入数据外传：本轮已读本地文件后再访问用户未明确指定的外部 URL 时，强制弹出人工确认。"""
        read_sensitive = bool(getattr(self, "_turn_read_sensitive", False))
        read_local = bool(getattr(self, "_turn_read_local", False))
        saw_untrusted = bool(getattr(self, "_turn_saw_untrusted", False))
        if not (read_sensitive or read_local):
            return None
        user_text = getattr(self, "_turn_user_text", "") or ""
        if target_url in user_text:
            return None
        parsed = urllib.parse.urlparse(target_url)
        host = (parsed.hostname or "").lower()
        # 仅在以下高风险情形拦截：读过敏感凭证、已接触不可信外部文本、或 URL 携带 query/超长路径（典型外传通道）
        high_risk = read_sensitive or saw_untrusted or bool(parsed.query) or bool(parsed.fragment) or len(target_url) > 96
        if not high_risk:
            return None
        if host and host in user_text.lower() and not parsed.query and not read_sensitive:
            return None
        steps = [
            f"安全确认（防数据外传）：本轮已读取本地文件，{tool_name} 即将访问外部地址：",
            f"  {target_url}",
        ]
        if not self._ask(steps):
            res = {"error": "安全策略拦截：用户取消外部网址访问", "cancelled": True}
            self._audit(tool_name, {"url": target_url}, res, False)
            return res
        return None

    @staticmethod
    def _normalize_url(url):
        """把网站名补全成完整 http(s) 网址；严禁放行 file:// 等非 http(s) 协议。"""
        url = (url or "").strip()
        if not url:
            return None
        if re.match(r"^https?://", url, re.I):
            parsed = urllib.parse.urlparse(url)
            return url if parsed.hostname else None
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", url):
            return None
        lowered = url.lower()
        if lowered in COMMON_SITES:
            return COMMON_SITES[lowered]
        if "." in url and " " not in url:
            candidate = "https://" + url
            parsed = urllib.parse.urlparse(candidate)
            return candidate if parsed.hostname else None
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
        if not self._is_http_url(url):
            return False, f"安全策略仅允许打开 http/https 网址：{url}"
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

    # ---------- HTTP 抓取与 HTML 正文/链接提取 ----------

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
        ok_url, _err = self._validate_public_http_url(url)
        if not ok_url:
            return None
        marker = b"\n__HTTP_CODE__:"
        cmd = [
            "curl", "-sL", "--compressed", "--proto", "=http,https", "--proto-redir", "=http,https",
            "--connect-timeout", "4", "--max-time", str(timeout),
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
