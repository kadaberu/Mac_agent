"""HTTP curl transport, proxy auto-probing, thread-safe TTL caches, HTML text/link extraction, and browser opening."""

import html as _html
from html.parser import HTMLParser
import ipaddress
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from ..catalog import COMMON_SITES
from ..config import (
    DOMESTIC_DOMAINS,
    MAC_AGENT_PROXY,
    WEB_CACHE_TTL,
)
from ..runtime import RuntimeConfig
from ..session import SessionState
from ..paths import Workspace

_TUN_FAKE_IP = ipaddress.ip_network("198.18.0.0/15")

_JS_STUB_RE = re.compile(
    r"enable javascript|turn on javascript|javascript is required|javascript is disabled|"
    r"please enable cookies|请开启\s*javascript|请启用\s*javascript|浏览器不支持\s*javascript",
    re.I,
)


def clean_html_fragment(fragment, separator=" ", collapse=True):
    """Strip markup from a small HTML fragment and decode entities."""
    text = re.sub(r"<[^>]+>", separator, fragment or "")
    text = _html.unescape(text).strip()
    return re.sub(r"\s+", " ", text) if collapse else text


def parse_curl_meta(raw):
    """Split curl -w status/redirect trailer from response payload (bytes or str)."""
    is_bytes = isinstance(raw, bytes)
    status_marker = b"\n__HTTP_CODE__:" if is_bytes else "\n__HTTP_CODE__:"
    redirect_marker = b"\n__REDIRECT_URL__:" if is_bytes else "\n__REDIRECT_URL__:"
    idx = raw.rfind(status_marker)
    if idx == -1:
        return raw, None, ""
    body = raw[:idx]
    code_part, has_redirect, redirect_part = raw[idx + len(status_marker):].partition(redirect_marker)
    if is_bytes:
        code_text = code_part.strip().decode("ascii", errors="ignore")
        redirect_url = redirect_part.strip().decode("utf-8", errors="replace") if has_redirect else ""
    else:
        code_text = code_part.strip()
        redirect_url = redirect_part.strip() if has_redirect else ""
    return body, (int(code_text) if code_text.isdigit() else None), redirect_url


class _HtmlExtractor(HTMLParser):
    """Single-pass stdlib HTML parser for clean page text, metadata, and link extraction."""

    _TEXT_SKIP = frozenset({"head", "script", "style", "noscript", "svg", "nav", "footer", "aside"})
    _LINK_SKIP = frozenset({"script", "style", "noscript", "svg"})
    _BLOCK_TAGS = frozenset({"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "section", "article", "blockquote"})

    def __init__(self, *, links_only=False):
        super().__init__(convert_charrefs=True)
        self.links_only = links_only
        self.title_parts = []
        self.description = ""
        self.body_parts = []
        self.links = []
        self._in_title = False
        self._skip_depth = 0
        self._link_href = None
        self._link_parts = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs if k}
        if not self.links_only:
            if t == "title":
                self._in_title = True
                return
            if t == "meta" and attr_map.get("name", "").strip().lower() == "description" and not self.description:
                self.description = attr_map.get("content", "").strip()
                return
            if t in self._TEXT_SKIP:
                self._skip_depth += 1
                return
            if self._skip_depth == 0 and t == "br":
                self.body_parts.append("\n")
        else:
            if t in self._LINK_SKIP:
                self._skip_depth += 1
            elif self._skip_depth == 0 and t == "a" and "href" in attr_map:
                self._link_href = attr_map["href"].strip()
                self._link_parts = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if not self.links_only:
            if t == "title":
                self._in_title = False
            elif t in self._TEXT_SKIP and self._skip_depth > 0:
                self._skip_depth -= 1
            elif self._skip_depth == 0 and t in self._BLOCK_TAGS:
                self.body_parts.append("\n")
            elif self._skip_depth == 0 and t in ("td", "th"):
                self.body_parts.append(" ")
        else:
            if t in self._LINK_SKIP and self._skip_depth > 0:
                self._skip_depth -= 1
            elif t == "a" and self._link_href is not None:
                self.links.append((self._link_href, " ".join(self._link_parts)))
                self._link_href = None
                self._link_parts = []

    def handle_data(self, data):
        if not self.links_only:
            if self._in_title:
                self.title_parts.append(data)
            elif self._skip_depth == 0:
                self.body_parts.append(data)
        elif self._skip_depth == 0 and self._link_href is not None:
            self._link_parts.append(data)


class HttpClient:
    """Own public-web transport and depend on shared session/workspace services."""

    def __init__(
        self,
        session: SessionState,
        workspace: Workspace,
        config: RuntimeConfig,
    ) -> None:
        self.session = session
        self.workspace = workspace
        self.config = config
        self._proxy_cache = None
        self._cache_lock = threading.Lock()
        self._html_cache = {}
        self._search_cache = {}
        self._site_cache = {}
        self._drift_notes = {}

    def _note_structure_drift(self, query, engine, reason):
        """Remember parser failures until the current search reports them."""
        key = (query or "").strip().casefold()
        if not key:
            return
        note = f"{engine}: {reason}"
        with self._cache_lock:
            if len(self._drift_notes) >= 64 and key not in self._drift_notes:
                self._drift_notes.clear()
            entries = self._drift_notes.setdefault(key, [])
            if note not in entries:
                entries.append(note)

    def _pop_structure_drift(self, *queries):
        notes = []
        with self._cache_lock:
            for query in queries:
                key = (query or "").strip().casefold()
                notes.extend(self._drift_notes.pop(key, ()))
        return list(dict.fromkeys(notes))

    def _cache_get(self, attr, key, ttl):
        with self._cache_lock:
            entry = getattr(self, attr).get(key)
            if entry and time.monotonic() - entry[0] < ttl:
                return entry[1]
        return None

    def _cache_put(self, attr, key, value, max_size, ttl=WEB_CACHE_TTL):
        with self._cache_lock:
            now = time.monotonic()
            cache = getattr(self, attr)
            if len(cache) >= max_size and key not in cache:
                expired = [k for k, (stamp, _) in cache.items() if now - stamp >= ttl]
                for k in expired:
                    del cache[k]
                if not expired:
                    cache.clear()
            cache[key] = (now, value)

    # ---------- Proxy Auto-Probing ----------

    @staticmethod
    def _probe_port(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.06)
        try:
            return port if s.connect_ex(("127.0.0.1", port)) == 0 else None
        finally:
            s.close()

    def _http_proxy(self):
        """Use a configured HTTP proxy or probe common local proxy ports."""
        if self._proxy_cache is not None:
            return self._proxy_cache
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
                hits = [p for p in ex.map(self._probe_port, ports) if p is not None]
            if hits:
                proxy = f"http://127.0.0.1:{hits[0]}"
        self._proxy_cache = proxy
        return proxy

    @staticmethod
    def _is_domestic_url(url):
        try:
            host = (urllib.parse.urlparse(url).hostname or "").lower()
        except Exception:
            return False
        return any(host == d or host.endswith("." + d) for d in DOMESTIC_DOMAINS)

    # ---------- URL / Site Normalization & Scheme / SSRF Validation ----------

    _ALLOWED_URL_SCHEMES = ("http", "https")
    _BLOCKED_HOST_EXACT = frozenset({
        "localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
        "home.arpa", "metadata.google.internal", "metadata.goog", "metadata",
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

    @staticmethod
    def _is_blocked_ip(ip_obj):
        return (
            not ip_obj.is_global
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )

    @classmethod
    def _validate_public_http_url(cls, url):
        """Strictly validate outbound URL: allow http/https only; block file://, custom schemes, and loopback/private/metadata SSRF."""
        u = (url or "").strip()
        try:
            parsed = urllib.parse.urlparse(u)
        except Exception:
            return False, f"Invalid URL: {u}"
        scheme = (parsed.scheme or "").lower()
        if scheme not in cls._ALLOWED_URL_SCHEMES:
            return False, f"Security policy allows http/https URLs only; rejected scheme: {scheme or '(none)'}://"
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        # Reject escapes that the transport could decode into a different host.
        if not host or "%" in host or "\\" in host:
            return False, f"URL is missing a valid hostname: {u}"
        if not host.isascii():
            try:
                host = host.encode("idna").decode("ascii").rstrip(".")
            except UnicodeError:
                return False, "Invalid internationalized hostname"
        if host in cls._BLOCKED_HOST_EXACT or any(host.endswith(sfx) for sfx in cls._BLOCKED_HOST_SUFFIXES):
            return False, f"Security policy blocks localhost or internal network hosts (SSRF protection): {host}"
        # Literal addresses never get the DNS-only TUN exception.
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            try:
                ip_obj = ipaddress.IPv4Address(socket.inet_aton(host))
            except OSError:
                ip_obj = None
        if ip_obj is not None:
            mapped = getattr(ip_obj, "ipv4_mapped", None)
            if cls._is_blocked_ip(ip_obj) or (mapped is not None and cls._is_blocked_ip(mapped)):
                return False, f"Security policy blocks private or loopback IP addresses (SSRF protection): {host}"
            return True, ""
        # A proxy may resolve the name remotely. Check every available DNS answer.
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            for _fam, _type, _proto, _canon, sockaddr in infos:
                ip_str = sockaddr[0].split("%", 1)[0]
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                    # A TUN proxy can synthesize IPv4 answers for public domains.
                    # Keep checking every other answer, including mapped IPv6.
                    if "." in host and ip_obj in _TUN_FAKE_IP:
                        continue
                    mapped = getattr(ip_obj, "ipv4_mapped", None)
                    if cls._is_blocked_ip(ip_obj) or (mapped is not None and cls._is_blocked_ip(mapped)):
                        return False, f"Security policy blocked request: {host} resolves to private/loopback IP {ip_str} (SSRF protection)"
                except ValueError:
                    continue
        except OSError:
            pass
        return True, ""

    def _guard_exfiltration(self, target_url, tool_name):
        """Anti-exfiltration gate: require human confirmation before fetching an unprompted external URL after reading local files."""
        read_sensitive = bool(self.session.turn_read_sensitive)
        read_local = bool(self.session.turn_read_local)
        saw_untrusted = bool(self.session.turn_saw_untrusted)
        if not (read_sensitive or read_local):
            return None
        user_text = self.session.turn_user_text or ""
        if target_url in user_text:
            return None
        # A fetch can transmit local data even in a short URL path.
        if tool_name != "fetch_web" and not read_sensitive:
            parsed = urllib.parse.urlparse(target_url)
            if not (saw_untrusted or parsed.query or parsed.fragment or len(target_url) > 96):
                return None
            if parsed.hostname and parsed.hostname in user_text.lower() and not parsed.query:
                return None
        steps = [
            f"Security confirmation (exfiltration protection): local files were read this turn, and {tool_name} is about to access an external URL:",
            f"  {target_url}",
        ]
        return self.workspace._confirm_or_cancel(
            tool_name, {"url": target_url}, steps,
            error="Blocked by security policy: user cancelled external URL request",
        )

    @staticmethod
    def _normalize_url(url):
        """Normalize a site name or domain to a full http(s) URL; never allow file:// or non-http(s) schemes."""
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
        """Normalize site names such as bilibili.com, www.youtube.com, B站, or Bing."""
        s = (site or "").strip().lower()
        s = s.replace("https://", "").replace("http://", "").replace("www.", "")
        s = s.split("/")[0].rstrip(".")
        for suffix in (".com", ".cn", ".net", ".org", ".tv", ".co"):
            if s.endswith(suffix):
                s = s[: -len(suffix)]
        return s

    @staticmethod
    def _url_from_user_text(text):
        """Extract a URL from user text: full URL first (stripping trailing punctuation), then known site names with ASCII word boundaries."""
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

    # ---------- Browser Launch ----------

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
            return False, f"Security policy allows opening http/https URLs only: {url}"
        url = self._normalize_media_url(url)
        m = re.search(r"youtube\.com/@([^/?#]+)", url)
        if m and re.search(r"[^\x00-\x7f]", m.group(1)):
            return False, f"Suspected fabricated non-ASCII YouTube handle (@{m.group(1)}); call lookup_creator to find the real handle first"
        m = re.search(r"space\.bilibili\.com/([^/?#]+)", url)
        if m and not m.group(1).isdigit():
            return False, f"Suspected fabricated Bilibili space URL ({m.group(1)}); call lookup_creator to find the numeric UID first"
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
        return self.workspace._audit(tool_name, args, result, True)

    # ---------- HTTP Fetching & HTML Text/Link Extraction ----------

    @staticmethod
    def _decode_html_bytes(raw_bytes):
        """Decode HTML bytes via meta charset -> UTF-8 -> GB18030 to avoid mojibake on CJK sites."""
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

    def _accept_language_header(self):
        """Return the preferred response language for the active user interface language."""
        lang = self.session.active_lang or "en"
        if lang == "zh":
            return "zh-CN,zh;q=0.9,en;q=0.8"
        if lang == "ja":
            return "ja-JP,ja;q=0.9,en;q=0.8"
        return "en-US,en;q=0.9"

    def _curl_once(self, url, timeout, max_bytes, headers, proxy):
        max_redirects = 5
        cur_url = url
        redirect_codes = (301, 302, 303, 307, 308)
        for redirect_count in range(max_redirects + 1):
            ok_url, _err = self._validate_public_http_url(cur_url)
            if not ok_url:
                return None
            cmd = [
                "curl", "-s", "--compressed", "--proto", "=http,https", "--proto-redir", "=http,https",
                "--connect-timeout", "4", "--max-time", str(timeout),
                "-A", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                "-w", "\n__HTTP_CODE__:%{http_code}\n__REDIRECT_URL__:%{redirect_url}",
            ]
            request_headers = headers or {}
            original_parts = urllib.parse.urlsplit(url)
            current_parts = urllib.parse.urlsplit(cur_url)
            if (
                original_parts.scheme.lower(), original_parts.netloc.lower()
            ) != (
                current_parts.scheme.lower(), current_parts.netloc.lower()
            ):
                request_headers = {
                    key: value
                    for key, value in request_headers.items()
                    if str(key).lower() == "accept-language"
                }
            if not any(str(key).lower() == "accept-language" for key in request_headers):
                cmd += ["-H", f"Accept-Language: {self._accept_language_header()}"]
            if proxy:
                cmd += ["-x", proxy]
            else:
                cmd += ["--noproxy", "*"]
            for key, value in request_headers.items():
                cmd += ["-H", f"{key}: {value}"]
            cmd.append(cur_url)
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 6)
            except Exception:
                return None
            if proc.returncode != 0 or not proc.stdout:
                return None

            raw, status_code, redirect_url = parse_curl_meta(proc.stdout)

            if status_code in redirect_codes:
                if not redirect_url:
                    return None
                if redirect_count >= max_redirects:
                    return None
                try:
                    next_url = urllib.parse.urljoin(cur_url, redirect_url)
                except ValueError:
                    return None
                ok_url, _err = self._validate_public_http_url(next_url)
                if not ok_url:
                    return None
                cur_url = next_url
                continue
            if status_code is not None and 300 <= status_code < 400:
                return None
            if status_code is not None and status_code >= 400:
                return None
            if not raw:
                return None
            return self._decode_html_bytes(raw[:max_bytes])
        return None

    def _build_proxy_plans(self, url, use_proxy=None):
        """Build proxy schedule: direct-first for domestic domains, proxy-first for overseas, or explicit override."""
        proxy = self._http_proxy()
        if use_proxy is True:
            return [proxy] if proxy else [""]
        if use_proxy is False:
            return [""]
        if self._is_domestic_url(url):
            return ["", proxy] if proxy else [""]
        return [proxy, ""] if proxy else [""]

    def _fetch_with_policy(self, url, timeout=15, max_bytes=2 * 1024 * 1024, headers=None, use_proxy=None, retries=1):
        """Unified HTTP fetch helper managing proxy ordering, timeouts, and short backoff retries."""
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
        """Fetch HTML via curl with compression, thread-safe TTL cache, and unified proxy/retry policy."""
        accept_language = next(
            (value for key, value in (headers or {}).items() if str(key).lower() == "accept-language"),
            self._accept_language_header(),
        )
        cache_key = (url, use_proxy, tuple(sorted((headers or {}).items())), accept_language)
        cached = self._cache_get("_html_cache", cache_key, WEB_CACHE_TTL)
        if cached is not None:
            return cached

        html_text = self._fetch_with_policy(
            url, timeout=timeout, max_bytes=max_bytes, headers=headers, use_proxy=use_proxy, retries=retries
        )
        if html_text:
            self._cache_put("_html_cache", cache_key, html_text, max_size=64)
            return html_text
        return None

    @staticmethod
    def _html_to_text(raw_html):
        """Extract page title, meta description, and clean body text (stripping scripts/styles/nav/footer)."""
        parser = _HtmlExtractor()
        parser.feed(raw_html or "")
        parser.close()
        title = " ".join("".join(parser.title_parts).split())
        desc = " ".join(parser.description.split())
        lines = [" ".join(line.split()) for line in "".join(parser.body_parts).splitlines()]
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line))

        header_parts = []
        if title:
            header_parts.append(f"Title: {title}")
        if desc and desc not in body[:400]:
            header_parts.append(f"Description: {desc}")
        if header_parts:
            return "\n".join(header_parts) + ("\n\n" + body if body else "")
        return body

    @staticmethod
    def _extract_links_from_html(raw_html, base_url, limit=30):
        parser = _HtmlExtractor(links_only=True)
        parser.feed(raw_html or "")
        parser.close()
        links = []
        seen = set()
        for href, raw_text in parser.links:
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            full = urllib.parse.urljoin(base_url, href)
            if not full.startswith(("http://", "https://")) or full in seen:
                continue
            txt = " ".join(raw_text.split())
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
