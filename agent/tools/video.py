"""YouTube and Bilibili video search, creator lookup, and media metadata fetching."""

import html as _html
import json
import re
import shutil
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from ..config import CREATOR_SEARCH_URLS, SITE_NAMES

# YouTube search page ytInitialData embedded video card marker (https://www.youtube.com/results)
_YT_VIDEO_RENDERER_MARKER = '"videoRenderer":{'


class VideoToolsMixin:
    @classmethod
    def _video_params(cls, user_text, last_calls):
        site = cls._site_from_text(user_text)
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

    @classmethod
    def _creator_params(cls, user_text, last_calls):
        site = cls._site_from_text(user_text)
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
            sort = "newest"
        elif re.search(r"播放量|最高|热门|views|popular", user_text, re.I):
            sort = "views"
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
            "content": "search_video has been executed and opened the video page; summarize factually based on the tool result.",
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
            {"ok": True, "action": f"Opened homepage for {name}: {lr['url']}"}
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
            "content": "Resolved and opened the verified creator homepage; summarize factually based on the tool result.",
        })
        return True

    @staticmethod
    def _add_youtube_autoplay(url):
        if ("youtube.com/watch" in url or "youtu.be/" in url) and "autoplay=" not in url:
            sep = "&" if "?" in url else "?"
            url += f"{sep}autoplay=1"
        return url

    # ---------- Video Search (yt-dlp + Bilibili official API) ----------

    def _ytdlp_search(self, prefix, count, query, full_only=False):
        """Search videos via yt-dlp, always returning webpage URLs (never googlevideo.com CDN streams)."""
        yt = shutil.which("yt-dlp")
        if not yt:
            return None, "yt-dlp is not installed; install via `brew install yt-dlp` (or `pip3 install --user yt-dlp`) and retry"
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
                    "title": data.get("title") or "Untitled",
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
        return None, "No video results found (the site may be rate-limiting; retry later or use search_web)"

    def _yt_web_search(self, query, count=6, sort=""):
        """Zero-dependency native YouTube search (without yt-dlp): parse YouTube results HTML, falling back to Brave."""
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
        if sort == "views":
            url += "&sp=CAMSAhAB"
        elif sort == "newest":
            url += "&sp=CAISAhAB"
        raw = self._fetch_html(url, timeout=12)
        entries = []
        seen = set()
        if raw:
            if _YT_VIDEO_RENDERER_MARKER not in raw:
                if hasattr(self, "_note_structure_drift"):
                    self._note_structure_drift(query, "youtube_web", f"missing {_YT_VIDEO_RENDERER_MARKER}")
            else:
                for chunk in raw.split(_YT_VIDEO_RENDERER_MARKER)[1:]:
                    vid_m = re.match(r'"videoId":"([A-Za-z0-9_-]{11})"', chunk)
                    if not vid_m:
                        continue
                    vid = vid_m.group(1)
                    if vid in seen:
                        continue
                    head = chunk[:2400]
                    t_m = re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', head)
                    if not t_m:
                        continue
                    try:
                        title = json.loads('"' + t_m.group(1) + '"')
                    except json.JSONDecodeError:
                        title = t_m.group(1)
                    vc_m = re.search(r'"viewCountText":\{"simpleText":"([^"]+)"', head)
                    view_count = None
                    if vc_m:
                        digits = re.sub(r"[^\d]", "", vc_m.group(1))
                        if digits.isdigit():
                            view_count = int(digits)
                    seen.add(vid)
                    entries.append({
                        "title": title or "Untitled",
                        "url": self._add_youtube_autoplay(f"https://www.youtube.com/watch?v={vid}"),
                        "view_count": view_count,
                    })
                    if len(entries) >= count:
                        break
                if not entries and hasattr(self, "_note_structure_drift"):
                    self._note_structure_drift(query, "youtube_web", "parsed 0 videos from non-empty HTML")
        if not entries and hasattr(self, "_search_brave"):
            for it in self._search_brave(f"site:youtube.com/watch {query}", limit=count * 2):
                u = it.get("url") or ""
                if "youtube.com/watch" in u and u not in seen:
                    seen.add(u)
                    entries.append({
                        "title": it.get("title") or "Untitled",
                        "url": self._add_youtube_autoplay(u),
                        "view_count": None,
                    })
                    if len(entries) >= count:
                        break
        return entries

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
            return {"error": "Search query cannot be empty"}
        if site in ("youtube", "油管"):
            count = max(index, 5)
            results, err = None, ""
            if shutil.which("yt-dlp"):
                if sort == "views":
                    results, err = self._ytdlp_search("ytsearch", max(index, 10), query, full_only=True)
                    if results:
                        results = sorted(results, key=lambda e: e.get("view_count") or 0, reverse=True)
                elif sort == "newest":
                    results, err = self._ytdlp_search("ytsearchdate", count, query)
                else:
                    results, err = self._ytdlp_search("ytsearch", count, query)
            if not results:
                results = self._yt_web_search(query, count, sort=sort)
                if results:
                    err = ""
                elif not err:
                    err = "No matching YouTube videos found; retry later or try different keywords"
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
            return {"error": f"site only supports youtube / bilibili, got: {site}"}
        if not results:
            return {"error": err}
        if index > len(results):
            return {"error": f"Only found {len(results)} result(s); result #{index} does not exist"}
        target = results[index - 1]
        ok, open_err = self._open_url_in_browser(target["url"])
        if not ok:
            return {"error": f"Failed to open video: {open_err}"}
        result = {
            "ok": True,
            "action": f"Opened video #{index}: {target['title'][:60]}",
            "top": results[:5],
            "opened": target,
        }
        self._audit("search_video", args, result, True)
        return result

    def _tool_search_creator(self, args):
        site = self._normalize_site(args.get("site") or "")
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "Creator name cannot be empty"}
        template = CREATOR_SEARCH_URLS.get(site)
        if not template:
            return {"error": f"Unsupported site: {site} (supported: youtube / bilibili)"}
        url = template.format(urllib.parse.quote(name))
        return self._open_and_audit(url, "search_creator", args, f"Opened {site} creator search for: {name}")

    # ---------- Verified Creator Channel / UID Lookup ----------

    def _tool_lookup_creator(self, args):
        site = self._normalize_site(args.get("site") or "")
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "Creator name cannot be empty"}
        if args.get("open_search_page"):
            return self._tool_search_creator(args)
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
                    "candidates": [f"{c['name'] or name} ({c['url']})" for c in channels],
                }
            return {
                "error": f"Creator not found on YouTube: {name} (open search page manually: {search_url}). "
                "If your terminal cannot reach YouTube, set MAC_AGENT_PROXY (e.g. http://127.0.0.1:7890) and retry",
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
                    "candidates": [f"{u['uname']} (UID {u['uid']})" for u in users],
                }
            return {
                "error": f"Could not resolve Bilibili creator: {name} (API and page scrape returned no match; "
                f"open search page manually: {search_url})",
            }
        return {"error": f"Unsupported site: {site} (supported: youtube / bilibili)"}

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
        """Resolve numeric Bilibili aid -> real BV id via official API; returns None on failure."""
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
        """Fetch Bilibili title and view count by BV id (fills titles missing from yt-dlp flat listings)."""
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

    def _fetch_video_or_channel(self, target, yt):
        """Extract YouTube / Bilibili video metadata or recent videos from a channel/space."""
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
                            v_str = f" ({meta['views']} views)" if meta.get("views") is not None else ""
                            it["title"] = f"{meta['title']}{v_str}"
            lines = [f"- {it['title'] or 'Untitled'}  {it['url']}" for it in items]
            return "Recent channel/space videos:\n" + "\n".join(lines) if lines else ""

        proxy = self._http_proxy()
        proc = subprocess.run(
            [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
            + (["--proxy", proxy] if (proxy and "bilibili.com" not in target) else [])
            + [target],
            timeout=60, capture_output=True, text=True,
        )
        for line in proc.stdout.splitlines():
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            parts = [
                f"Title: {data.get('title') or 'Untitled'}",
                f"Creator: {data.get('uploader') or data.get('channel') or 'Unknown'}",
                f"Views: {data.get('view_count') or 'Unknown'}",
            ]
            desc = (data.get("description") or "").strip()
            if desc:
                parts.append(f"Description: {desc[:1000]}")
            return "\n".join(parts)
        return ""
