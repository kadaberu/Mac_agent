"""Core Agent class, compact prompt builder, fast-path dispatch, streaming loop, REPL, and CLI."""

import argparse
import datetime as _dt
import json
import os
import re
import sys

try:
    import readline  # 让 input() 支持方向键、行编辑与历史记录持久化
except ImportError:
    readline = None

from .config import (
    APP_ALIASES,
    COMMON_SITES,
    CORE_TOOL_NAMES,
    DEFAULT_MODEL,
    EVIDENCE_TOOLS,
    HISTORY_FILE,
    MAX_TOOL_RESULT_CHARS,
    MAX_TOOL_ROUNDS,
    SITE_NAMES,
    TOOL_GROUPS,
    TRASH_DEFAULT,
    USER_FOLDER_NAMES,
)
from .guards import GuardMixin
from .ollama_client import OllamaMixin
from .paths import PathMixin
from .schemas import TOOLS
from .tools import ToolDispatcherMixin


class Agent(PathMixin, OllamaMixin, GuardMixin, ToolDispatcherMixin):
    # 单步确定性指令快车道正则（中英文均不走大模型，~20ms 直达，绝不误拦截复合句）
    _FAST_OPEN_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:打开|访问|进入)\s*([^\s，。！？,]+)\s*[。！!]?"
        r"|(?:please\s+)?(?:open|visit|go\s+to|launch)\s+([^\s,.;!?]+(?:\s+[a-zA-Z0-9.\-+]+){0,2})\s*[.!]?)$",
        re.I,
    )
    _FAST_CLOSE_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:关闭|退出)\s*([^\s，。！？,]+)\s*[。！!]?"
        r"|(?:please\s+)?(?:close|quit)\s+([a-zA-Z0-9\u4e00-\u9fff][a-zA-Z0-9\u4e00-\u9fff .\-+]{0,36}?)\s*[.!]?)$",
        re.I,
    )
    _FAST_BOOKMARKS_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:列出|查看|看看)(?:我的)?(?:全部|所有)?(?:书签|收藏)\s*[。！!]?"
        r"|(?:please\s+)?(?:list|show|view)\s+(?:all\s+)?(?:my\s+)?bookmarks?\s*[.!]?)$",
        re.I,
    )
    _FAST_CLIPBOARD_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:读取|查看|看看)剪贴板\s*[。！!]?"
        r"|(?:please\s+)?(?:read|show|get|view|check)\s+(?:my\s+|the\s+)?clipboard\s*[.!]?)$",
        re.I,
    )
    _FAST_CURRENT_TAB_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:查看|看看)?(?:Safari)?(?:当前|现在(?:正在看)?的?)(?:网页|页面|标签页?)\s*[。！!？?]?"
        r"|(?:please\s+)?(?:show|get|what'?s?)?\s*(?:my\s+|the\s+)?(?:current|active)\s+(?:safari\s+)?(?:tab|page)\s*[.!?]?)$",
        re.I,
    )
    _FAST_LIST_TABS_RE = re.compile(
        r"^(?:(?:请|帮我)?(?:列出|查看|看看)(?:Safari)?(?:所有|全部)?标签页\s*[。！!]?"
        r"|(?:please\s+)?(?:list|show|view)\s+(?:all\s+)?(?:safari\s+)?tabs\s*[.!]?)$",
        re.I,
    )
    _FAST_BOOKMARK_CUR_RE = re.compile(
        r"^(?:(?:请|帮我)?收藏(?:Safari)?(?:当前|这个)(?:网页|页面|标签页?)\s*[。！!]?"
        r"|(?:please\s+)?bookmark\s+(?:the\s+)?(?:current|this|active)\s+(?:tab|page)\s*[.!]?)$",
        re.I,
    )
    _FAST_BARE_URL_RE = re.compile(
        r"^(?:https?://\S+"
        r"|www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)+(?:/\S*)?"
        r"|[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.(?:com|cn|org|net|io|edu|gov|dev|ai|co|app|me|tv|jp|uk|de|fr|gg|xyz|cc|info)(?:/\S*)?)$",
        re.I,
    )
    _FAST_EMBEDDED_URL_RE = re.compile(
        r"(https?://[^\s，。、；！？]+|www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)+(?:/[^\s，。、；！？]*)?)",
        re.I,
    )
    _FAST_URL_NO_FAST_RE = re.compile(
        r"看看|介绍|总结|概括|抓取|读取|分析|提取|查|搜|正则|顺便|并|一下里面|内容|什么|"
        r"\b(?:and|summarize|summary|fetch|read|extract|regex|analyze|check|about|what|scrape)\b",
        re.I,
    )
    _EN_COMPLEX_WORDS = frozenset({
        "and", "then", "to", "for", "with", "from", "in", "on", "of", "the", "my",
        "a", "an", "this", "that", "summarize", "summary", "read", "search", "find",
        "check", "show", "convert", "merge", "split", "ocr", "extract", "file", "folder",
        "document", "pdf", "slide", "slides", "page", "pages", "video", "videos", "channel",
    })

    def __init__(self, root, model=DEFAULT_MODEL, trash_dir=None):
        self.root = os.path.realpath(os.path.expanduser(root))
        if not os.path.isdir(self.root):
            raise SystemExit(f"Invalid root directory: {root}")
        self.model = model
        self.trash_dir = os.path.realpath(os.path.expanduser(trash_dir or TRASH_DEFAULT))
        home = os.path.expanduser("~")
        self.user_bases = [os.path.realpath(os.path.join(home, folder)) for folder in USER_FOLDER_NAMES.values()]
        self.allowed_roots = [self.root, os.path.realpath(home)]
        self.memory = self._load_memory()
        self.messages = [{"role": "system", "content": self._system_prompt()}]
        self._failed_lookups = set()

    def _system_prompt(self):
        """精简高密度 System Prompt（压缩 ~60% token，加速 7B 模型首字推理并降低幻觉）。"""
        now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M（%A）")
        prompt = (
            "你是运行在用户 Mac 上的本地 AI 助手（基于本地 qwen 模型），具备文件管理、文档处理、应用控制和联网检索能力。\n"
            f"工作目录：{self.root} | 当前时间：{now}\n"
            "核心规则：\n"
            "1. 闲聊/写作/翻译直接回复，不调工具；涉及文件/脚本/网站/应用操作必须真实调用工具，严禁编造 JSON、图片链接或未执行的“已完成/已打开”。\n"
            "2. 路径：桌面/下载/文档/图片/影片自动对应 ~/Desktop 等；全盘可读（含 /etc 等系统目录，不可拒读）；修改/删除仅限 root 和主目录（删除进废纸篓，写操作会自动弹窗确认）。\n"
            "3. 本地检索与联网回退：目录内检索用 search_text（支持 regex=true 正则匹配文件名与正文、show_lines=true 返回命中行；非正则且本地未找到会自动联网回退）；跨目录/按最近修改天数秒搜本机文件用 spotlight_search（支持 regex 二次过滤）；批量正则替换文本或批量正则重命名文件用 regex_replace。\n"
            "4. 文档与 PDF：PDF/Word/RTF/PPT/Excel 分别用 read_pdf（扫描件自动离线 Vision OCR）/ read_word / read_rtf / read_slides / read_excel；图片文字识别用 ocr_image；格式转换（含 PPT/Word/HTML 转 PDF）用 convert_file（零 LibreOffice 依赖）；PDF 合并/拆分/图片合 PDF 用 pdf_tools。\n"
            "5. 网页与 Safari：search_web 返回真实结果（含 instant_answer 实时直出数据如天气/汇率/股价/指数/金价/加密货币/世界时间；除非用户明确指定网站或时间，否则不填 site_filter/freshness）。回答搜索问题时必须直接从 instant_answer、snippet 和 page_excerpts 中给出明确数值与结论，严禁只列一堆“查看详情”网址让用户自己点；fetch_web 抓正文（JS 页自动 WebKit 兜底，支持 url='current'、extract_links、regex）；download_file 安全下载；browser_tabs / browser_history 控制 Safari 与历史；书签支持增查开删。\n"
            "6. 视频与创作者：播视频用 search_video（支持 sort='播放量'/'最新'）；查中文博主主页先用 lookup_creator 拿真实句柄/UID，禁止硬拼 youtube.com/@中文 或 space.bilibili.com/中文。\n"
            "7. 按需加载：若所需工具尚未挂载，先调用 load_tools(pack)（files/documents/safari/web/video/system）动态加载后再执行；多步任务连续调工具直到全部完成；回复简洁，严格跟随用户输入语言（中文→中文，English→English）。\n"
        )
        if self.memory:
            prompt += f"长期记忆：\n{self.memory}\n"
        return prompt

    def _chat_system_prompt(self):
        now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M（%A）")
        prompt = (
            f"你是运行在用户 Mac 上的本地 AI 助手。当前时间：{now}。\n"
            "仅对纯闲聊、写作、翻译或确定不变的通用常识直接简洁回复（语言跟随用户）。\n"
            "凡涉及实时/变动信息（天气、汇率/货币兑换、价格、股价、新闻、比分、最新动态、当前时间相关事实）、不确定需查证的问题，或任何文件/文档/网页/Safari/视频/应用/剪贴板操作，严禁猜测，必须仅输出一行 TOOL_NEEDED。\n"
        )
        if self.memory:
            prompt += f"长期记忆：\n{self.memory}\n"
        return prompt

    def _try_fast_path(self, user_text):
        """对极简、零歧义的中英文只读/开关命令与完整网址走零模型直连快车道（~15~20ms 响应）。"""
        text = user_text.strip()
        if not text:
            return None
        is_en = not bool(re.search(r"[\u4e00-\u9fff]", text))

        # 0) 纯完整网址 / 域名直达（允许较长 URL，不走大模型也不走搜索引擎）
        stripped_url = text.rstrip(")>].,;:'\"!?。！；】》」』")
        if (
            len(stripped_url) <= 2048
            and " " not in stripped_url
            and self._FAST_BARE_URL_RE.match(stripped_url)
            and not os.path.exists(os.path.join(self.root, stripped_url))
        ):
            norm_url = self._normalize_url(stripped_url)
            if norm_url:
                res = self.execute_tool("open_url", {"url": norm_url})
                if res.get("ok") and is_en:
                    return f"Opened {norm_url}"
                return res.get("action") or res.get("error")

        # 0.5) 含完整 http(s):// 或 www. 网址的简短纯打开句（如“帮我打开这个链接 https://...”）
        if len(text) <= 300 and not self._FAST_URL_NO_FAST_RE.search(text):
            emb = self._FAST_EMBEDDED_URL_RE.search(text)
            if emb and re.search(r"打开|访问|进入|直达|跳转|\b(?:open|visit|go\s+to|launch)\b", text, re.I):
                raw_u = emb.group(1).rstrip(")>].,;:'\"!?。！；】》」』")
                norm_url = self._normalize_url(raw_u)
                if norm_url:
                    res = self.execute_tool("open_url", {"url": norm_url})
                    if res.get("ok") and is_en:
                        return f"Opened {norm_url}"
                    return res.get("action") or res.get("error")

        if len(text) > 80:
            return None

        m = self._FAST_OPEN_RE.match(text)
        if m:
            target = (m.group(1) or m.group(2) or "").strip()
            words_low = target.lower().split()
            # 英文多词短语若包含连接词/复合动词/文件词，则不走快车道，交由大模型处理
            if len(words_low) > 1 and any(w in self._EN_COMPLEX_WORDS for w in words_low):
                return None
            # 去掉英文尾部 website/site/app 修饰词
            explicit_web = bool(re.search(r"(?:官网|网站|网页|网址)$", target))
            if re.search(r"\s+(?:website|site)$", target, re.I):
                explicit_web = True
                target = re.sub(r"\s+(?:website|site)$", "", target, flags=re.I).strip()
            elif re.search(r"\s+app$", target, re.I):
                target = re.sub(r"\s+app$", "", target, flags=re.I).strip()

            alias_key = target.lower().replace(" ", "")
            # 排除明显是本地文件/文件夹、或带“的”的创作者主页/路径表达（交由正常流程处理）
            looks_local_or_complex = (
                not target
                or "的" in target
                or "/" in target
                or target.startswith("~")
                or target in USER_FOLDER_NAMES
                or target.lower() in {"desktop", "downloads", "documents", "pictures", "movies"}
                or os.path.exists(os.path.join(self.root, target))
                or bool(re.search(
                    r"\.(?:txt|md|py|sh|js|ts|pdf|docx|doc|rtf|ppt|pptx|xlsx|html|zip|png|jpg|jpeg|heic|mp4|csv|json|c|cpp)$",
                    target,
                    re.I,
                ))
            )
            if not looks_local_or_complex:
                # 1) 已知网站 / 完整 URL / 显式域名（且不是 .app）
                if not target.lower().endswith(".app"):
                    clean_target = self._strip_site_suffix(target)
                    norm_url = self._normalize_url(target) or self._normalize_url(clean_target)
                    if norm_url and (
                        target.lower() in COMMON_SITES
                        or clean_target.lower() in COMMON_SITES
                        or target.startswith(("http://", "https://"))
                        or "." in target
                    ):
                        res = self.execute_tool("open_url", {"url": norm_url})
                        if res.get("ok") and is_en:
                            return f"Opened {norm_url}"
                        return res.get("action") or res.get("error")
                # 2) 本地已安装应用 / 应用别名（未明确说“官网/网站”时优先开本地 App）
                if not explicit_web and (alias_key in APP_ALIASES or self._find_app(target)):
                    res = self.execute_tool("open_app", {"name": target})
                    if res.get("ok") and is_en:
                        return f"Opened {self._resolve_app_alias(target)}"
                    return res.get("action") or res.get("error")
                # 3) 名单外网站：自动联网模糊检索真实官网并直接打开！
                if not target.lower().endswith(".app") and len(target) >= 2:
                    res = self.execute_tool("open_url", {"url": target})
                    if res.get("ok"):
                        url = res.get("url", target)
                        msg = (f"Opened {url}" if is_en else (res.get("action") or f"已打开 {url}"))
                        cands = res.get("candidates") or []
                        others = [c for c in cands if c.get("url") != url][:2]
                        if others:
                            hdr = "\nOther candidates:\n" if is_en else "\n其他候选：\n"
                            sep = ": " if is_en else "："
                            msg += hdr + "\n".join(f"- {c['title']}{sep}{c['url']}" for c in others)
                        return msg

        m = self._FAST_CLOSE_RE.match(text)
        if m:
            target = (m.group(1) or m.group(2) or "").strip()
            target = re.sub(r"\s+app$", "", target, flags=re.I).strip()
            alias_key = target.lower().replace(" ", "")
            if alias_key in APP_ALIASES or self._find_app(target):
                res = self.execute_tool("close_app", {"name": target})
                if res.get("ok") and is_en:
                    return f"Closed {self._resolve_app_alias(target)}"
                return res.get("action") or res.get("error")

        if self._FAST_BOOKMARKS_RE.match(text):
            res = self.execute_tool("list_bookmarks", {})
            bms = res.get("bookmarks") or []
            if not bms:
                return "No local bookmarks yet." if is_en else "当前还没有本地书签。"
            sep = ": " if is_en else "："
            lines = [f"- {b['name']}{sep}{b['url']}" for b in bms]
            if is_en:
                return f"{len(bms)} bookmark(s):\n" + "\n".join(lines)
            return f"共有 {len(bms)} 个书签：\n" + "\n".join(lines)

        if self._FAST_CLIPBOARD_RE.match(text):
            res = self.execute_tool("read_clipboard", {})
            if "error" in res:
                return res["error"]
            if res["content"]:
                return res["content"]
            return "Clipboard is empty." if is_en else "剪贴板当前为空。"

        if self._FAST_CURRENT_TAB_RE.match(text):
            res = self.execute_tool("browser_tabs", {"action": "current"})
            if "error" in res:
                return res["error"]
            if is_en:
                return f"{res.get('title') or '(untitled)'}\n{res['url']}"
            return f"Safari 当前网页：{res.get('title') or '(无标题)'}\n{res['url']}"

        if self._FAST_LIST_TABS_RE.match(text):
            res = self.execute_tool("browser_tabs", {"action": "list"})
            if "error" in res:
                return res["error"]
            tabs = res.get("tabs") or []
            if not tabs:
                return "No open Safari tabs." if is_en else "Safari 当前没有打开的标签页。"
            lines = [
                f"{'*' if t['active'] else ' '} #{t['index']} {t['title'] or '(untitled)'} — {t['url']}"
                for t in tabs[:30]
            ]
            hdr = f"{len(tabs)} Safari tab(s):\n" if is_en else f"Safari 当前共 {len(tabs)} 个标签页：\n"
            return hdr + "\n".join(lines)

        if self._FAST_BOOKMARK_CUR_RE.match(text):
            res = self.execute_tool("add_bookmark", {"url": "current"})
            if "error" in res:
                return res["error"]
            if is_en:
                return f"Bookmarked {res.get('name', '')}: {res.get('url', '')}"
            return res.get("action") or "已收藏当前网页。"

        return None

    @staticmethod
    def _fallback_core_tools():
        """兜底精简核心工具集（6 个高频工具含 load_tools），绝不把 40+ 工具一次性塞给 7B 模型。"""
        core_names = set(CORE_TOOL_NAMES)
        return [t for t in TOOLS if t["function"]["name"] in core_names]

    def _ensure_web_tools(self, tools):
        """确保 search_web / fetch_web / open_url 在当前工具集中（用于本地未找到时的联网回退）。"""
        if tools is None:
            return self._fallback_core_tools()
        return self._merge_tool_names(tools, TOOL_GROUPS["web_search"])

    def _auto_web_fallback(self, query, open_first, evidence_tools):
        """当本地脚本/文件读不到时，自动联网检索并（可选）打开首条结果，注入对话上下文。"""
        args = {"query": query, "open_first": open_first}
        result = self.execute_tool("search_web", args)
        if not (result.get("ok") and result.get("results")):
            return False
        self.messages.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "search_web", "arguments": args}}],
        })
        self.messages.append({
            "role": "tool",
            "content": json.dumps(result, ensure_ascii=False)[:MAX_TOOL_RESULT_CHARS],
        })
        evidence_tools.append("search_web")
        if result.get("opened_in_browser"):
            evidence_tools.append("open_url")
        self.messages.append({
            "role": "system",
            "content": "本地未找到相关脚本/文件，已自动联网检索并拿到真实结果，请简洁整理并附上链接回复用户。",
        })
        return True

    def run_turn(self, user_text, stream=False):
        """执行一轮对话；stream=True 时在纯文本回复阶段实时流式打印，降低首字延迟。"""
        self._last_streamed = False
        fast_reply = self._try_fast_path(user_text)
        if fast_reply is not None:
            self.messages.append({"role": "user", "content": user_text})
            self.messages.append({"role": "assistant", "content": fast_reply})
            self._trim()
            return fast_reply

        self.messages.append({"role": "user", "content": user_text})
        chat_turn = self._is_chat_turn(user_text)
        lang_hint = (
            {"role": "system", "content": "用户本条消息是中文，请全程用中文回复。"}
            if re.search(r"[\u4e00-\u9fff]", user_text)
            else {"role": "system", "content": "The user's message is in English. Reply in English only; never switch to Chinese."}
        )
        evidence_tools = []
        guard_hits = 0
        last_calls = []
        self._failed_lookups = set()
        want_open = bool(re.search(r"打开|跳转|访问|open", user_text, re.I))
        tools = None if chat_turn else self._with_load_tools(self._select_tools(user_text) or self._fallback_core_tools())

        for _round in range(MAX_TOOL_ROUNDS):
            msgs = self.messages
            if chat_turn:
                msgs = [{"role": "system", "content": self._chat_system_prompt()}] + self.messages[1:]
            tool_note = f" (tools {len(tools)}/{len(TOOLS)})" if tools else ""
            print(f"[Round {_round + 1}/{MAX_TOOL_ROUNDS}] thinking...{tool_note}", file=sys.stderr)

            # 纯聊天模式启用缓冲前 16 字符的流式输出（避免 TOOL_NEEDED 泄露到终端）
            stream_buf = []
            streamed_any = [False]

            def _chat_stream_cb(piece):
                if streamed_any[0]:
                    sys.stdout.write(piece)
                    sys.stdout.flush()
                    return
                stream_buf.append(piece)
                joined = "".join(stream_buf)
                if "TOOL_NEEDED" in joined:
                    return
                if len(joined) >= 16 or "\n" in joined:
                    streamed_any[0] = True
                    sys.stdout.write("Agent> " + joined)
                    sys.stdout.flush()

            cb = _chat_stream_cb if (stream and chat_turn) else None
            resp = self._chat(msgs + [lang_hint], tools=tools, stream_cb=cb)
            if "error" in resp:
                return resp["error"]
            msg = resp.get("message", {})
            content = msg.get("content") or ""
            tool_calls = msg.get("tool_calls") or []
            available = {t["function"]["name"] for t in tools} if tools else set()

            if tool_calls and not all(
                c.get("function", {}).get("name") in available
                for c in tool_calls
            ):
                missing_names = [
                    c.get("function", {}).get("name", "")
                    for c in tool_calls
                    if c.get("function", {}).get("name") not in available
                ]
                tools, recovery_hint = self._recover_unloaded_tools(tools, missing_names)
                self.messages.append({"role": "system", "content": recovery_hint})
                continue

            if not tool_calls:
                if chat_turn:
                    if "TOOL_NEEDED" in content:
                        chat_turn = False
                        tools = self._with_load_tools(self._select_tools(user_text) or self._fallback_core_tools())
                        # 不向历史追加空的 assistant 消息，避免打乱 user/assistant 轮次
                        continue
                    if streamed_any[0]:
                        sys.stdout.write("\n")
                        sys.stdout.flush()
                        self._last_streamed = True
                    self.messages.append({"role": "assistant", "content": content})
                    self._trim()
                    return content

                if (
                    re.search(r"播放|看.{0,6}视频", user_text)
                    and "search_video" not in evidence_tools
                ):
                    query, site, sort = self._play_params(user_text, last_calls)
                    if query and self._auto_play(query, site, content, evidence_tools, sort):
                        continue

                if (
                    re.search(r"主页|首页|空间|频道", user_text)
                    and "lookup_creator" not in evidence_tools
                    and "open_url" not in evidence_tools
                ):
                    name, site = self._creator_params(user_text, last_calls)
                    if (
                        name
                        and name.casefold() not in SITE_NAMES
                        and self._auto_home(name, site, content, evidence_tools)
                    ):
                        continue

                guards = [
                    ("fabricated_json", self._looks_fabricated, (
                        "警告：你刚才没有调用工具，却在回复中给出了类似工具结果的 JSON，"
                        "这是不允许的。请重新调用真实工具获取结果，再继续任务。"
                    )),
                    ("fabricated_media", self._looks_fabricated_media, (
                        "警告：你编造了图片/截图链接（![]() 或 imgur），这是不允许的，本工具没有截图能力。"
                        "请删除图片相关内容，并基于真实工具结果如实汇报。"
                    )),
                    ("claim_without_evidence", lambda c: self._looks_claim_without_evidence(c, evidence_tools), (
                        "警告：本回合你声称已打开/已找到/已跳转/已播放，但缺少对应的真实工具调用。"
                        "声称“已打开”必须先调用 open_url 或 open_tab；声称“已找到”必须先调用 "
                        "search_web / lookup_creator / fetch_web / search_video 获取结果；声称“已播放”必须先调用 "
                        "search_video 打开真实视频页。然后基于工具返回如实汇报，不要只靠描述。"
                    )),
                    ("refusal", self._looks_refusal, (
                        "提示：本地任意位置都允许读取（包括系统目录），不需要权限；"
                        "请直接调用 read_file / read_pdf / read_word 读取用户指定的文件，然后汇报内容。"
                    )),
                    ("incomplete", self._looks_incomplete, (
                        "警告：你刚才只描述了接下来要做什么，但没有调用工具就结束了。"
                        "请继续调用真实工具完成剩余操作，全部完成后再总结。"
                    )),
                    ("link_dump", lambda c: self._looks_link_dump(c, evidence_tools, user_text), (
                        "警告：你刚才只给用户列了一堆网址链接，没有直接回答核心问题！"
                        "请立即根据工具返回的 instant_answer、snippet 或 page_excerpts 直接写出具体数值、温度、汇率、股价或事实结论（最多附 1~2 个参考链接）；"
                        "若现有摘要仍缺少具体数据，请先调用 fetch_web 抓取具体页面正文后再回答。"
                    )),
                ]

                guard_triggered = False
                for label, check, message in guards:
                    if check(content):
                        guard_hits += 1
                        print(f"[guard] {label} ({guard_hits}/3), retrying...", file=sys.stderr)
                        if guard_hits >= 3:
                            return "(Model kept claiming completion without calling a tool; nothing was executed. Please try again.)"
                        if guard_hits >= 2:
                            tools = self._merge_tool_names(tools, CORE_TOOL_NAMES)
                        if label == "claim_without_evidence":
                            cname, csite = self._creator_params(user_text, last_calls)
                            if cname and cname.casefold() in SITE_NAMES:
                                cname = None
                            url = None if cname else self._url_from_user_text(user_text)
                            if url:
                                ok, err = self._open_url_in_browser(url)
                                result = (
                                    {"ok": True, "action": f"已在浏览器打开 {url}"}
                                    if ok else {"error": err}
                                )
                                self._audit("open_url", {"url": url}, result, True)
                                self.messages.append({
                                    "role": "assistant",
                                    "content": content,
                                    "tool_calls": [{"function": {"name": "open_url", "arguments": {"url": url}}}],
                                })
                                self.messages.append({
                                    "role": "tool",
                                    "content": json.dumps(result, ensure_ascii=False),
                                })
                                evidence_tools.append("open_url")
                                self.messages.append({
                                    "role": "system",
                                    "content": "open_url 已代为执行，请基于工具结果用一句话确认并结束。",
                                })
                                guard_triggered = True
                                break
                            if self._PLAY_CLAIM_RE.search(content) and "search_video" not in evidence_tools:
                                query, site, sort = self._play_params(user_text, last_calls)
                                if query and self._auto_play(query, site, content, evidence_tools, sort):
                                    guard_triggered = True
                                    break
                            if cname and re.search(r"主页|首页|空间|频道|UP主|博主", content + user_text):
                                if self._auto_home(cname, csite, content, evidence_tools):
                                    guard_triggered = True
                                    break
                        self.messages.append({"role": "assistant", "content": content})
                        self.messages.append({"role": "system", "content": message})
                        guard_triggered = True
                        break
                if guard_triggered:
                    continue
                self.messages.append({"role": "assistant", "content": content})
                self._trim()
                return content

            self.messages.append({"role": "assistant", "content": content, "tool_calls": tool_calls})
            parsed = []
            for call in tool_calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                # 若用户明确要求打开，且模型调用 search_text 未显式传 open_first，则自动透传
                if name == "search_text" and want_open and "open_first" not in args:
                    args["open_first"] = True
                print(f"[tool] {name} {json.dumps(args, ensure_ascii=False)[:120]}", file=sys.stderr)
                parsed.append((name, args))

            missing_local_target = None
            for (name, args), result in zip(parsed, self._execute_tools(parsed)):
                ok_evidence = (
                    result.get("ok")
                    or (name == "fetch_web" and "content" in result)
                    or (name == "search_web" and "results" in result)
                    or (name == "search_text" and isinstance(result.get("web_fallback"), dict) and result["web_fallback"].get("ok"))
                )
                if name in EVIDENCE_TOOLS and ok_evidence:
                    evidence_tools.append(name)
                if name == "search_text" and isinstance(result.get("web_fallback"), dict) and result["web_fallback"].get("ok"):
                    evidence_tools.append("search_web")
                    if result["web_fallback"].get("opened_in_browser"):
                        evidence_tools.append("open_url")
                if name == "lookup_creator" and not ok_evidence:
                    self._failed_lookups.add((args.get("site") or "bilibili", args.get("name") or ""))
                if name == "load_tools" and result.get("ok") and result.get("loaded_tools"):
                    tools = self._merge_tool_names(tools, result["loaded_tools"])
                # 捕获本地读取脚本/文件不存在的情况，准备自动触发联网搜索回退
                if name == "read_file" and "路径不存在" in (result.get("error") or ""):
                    missing_local_target = os.path.basename((args.get("path") or "").strip())
                    tools = self._ensure_web_tools(tools)
                result_text = json.dumps(result, ensure_ascii=False)
                if len(result_text) > MAX_TOOL_RESULT_CHARS:
                    result_text = result_text[:MAX_TOOL_RESULT_CHARS] + " (truncated)"
                self.messages.append({"role": "tool", "content": result_text})
            last_calls = parsed

            # 若用户查脚本/文件但 read_file 报错不存在且尚未联网搜索 → 自动联网检索（需要时打开首条）
            if (
                missing_local_target
                and "search_web" not in evidence_tools
                and re.search(r"脚本|script|工具|代码|找|搜|查|打开", user_text, re.I)
            ):
                q = f"{missing_local_target} script" if "." in missing_local_target else missing_local_target
                if self._auto_web_fallback(q, want_open, evidence_tools):
                    self._trim()
                    continue

            if (
                re.search(r"主页|首页|空间|频道", user_text)
                and "lookup_creator" not in evidence_tools
                and any(n == "search_creator" for n, _ in parsed)
                and not any(n in ("open_url", "open_tab") for n, _ in parsed)
            ):
                name, site = self._creator_params(user_text, parsed)
                if (
                    name
                    and name.casefold() not in SITE_NAMES
                    and self._auto_home(name, site, "", evidence_tools)
                ):
                    self._trim()
                    continue

            if (
                re.search(r"播放|看.{0,6}视频", user_text)
                and "search_video" not in evidence_tools
                and not any(n == "search_video" for n, _ in parsed)
            ):
                query, site, sort = self._play_params(user_text, parsed)
                if query and self._auto_play(query, site, "", evidence_tools, sort):
                    self._trim()
                    continue

            self._trim()
        return "(Max tool rounds reached; task incomplete. Try a simpler phrasing.)"

    def _handle_slash_command(self, text):
        """处理 REPL 内置斜杠命令；返回回复字符串，非斜杠命令返回 None。"""
        if not text.startswith("/"):
            return None
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/help", "/?"):
            return (
                "Built-in commands:\n"
                "  /clear          Reset conversation context\n"
                "  /model [name]   Show or switch local Ollama model\n"
                "  /root [dir]     Show or change working directory\n"
                "  /memory         Show saved long-term memories\n"
                "  /undo           Undo last file move, delete, or batch rename\n"
                "  /help           Show this help"
            )

        if cmd == "/clear":
            self.memory = self._load_memory()
            self.messages = [{"role": "system", "content": self._system_prompt()}]
            self._failed_lookups.clear()
            return "Context cleared."

        if cmd == "/model":
            models = self._list_models()
            if not arg:
                lines = [f"Current model: {self.model}"]
                if models:
                    lines.append("Available: " + ", ".join(models))
                return "\n".join(lines)
            if models is not None and arg not in models and not any(m.startswith(arg + ":") for m in models):
                avail = ", ".join(models) if models else "(none)"
                return f"Model not found in Ollama: {arg}\nAvailable: {avail}"
            self.model = arg
            return f"Switched model to: {self.model}"

        if cmd == "/root":
            if not arg:
                return f"Working dir: {self.root}"
            new_root = os.path.realpath(os.path.expanduser(arg))
            if not os.path.isdir(new_root):
                return f"Directory not found: {arg}"
            self.root = new_root
            self.allowed_roots = [self.root, os.path.realpath(os.path.expanduser("~"))]
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0]["content"] = self._system_prompt()
            return f"Working dir changed to: {self.root}"

        if cmd == "/memory":
            self.memory = self._load_memory()
            return self.memory if self.memory else "No saved memories yet."

        if cmd == "/undo":
            res = self._undo_last(confirm=True)
            return res.get("action") or res.get("error") or "Nothing to undo."

        return f"Unknown command: {cmd} (type /help for commands)"

    @staticmethod
    def _load_history():
        if readline is None:
            return
        try:
            readline.set_history_length(500)
            if os.path.isfile(HISTORY_FILE):
                readline.read_history_file(HISTORY_FILE)
        except Exception:
            pass

    @staticmethod
    def _save_history():
        if readline is None:
            return
        try:
            os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
            readline.write_history_file(HISTORY_FILE)
        except Exception:
            pass

    def repl(self):
        self._load_history()
        print("Local AI assistant (mac-agent)")
        print(f"Model: {self.model}")
        print(f"Working dir: {self.root}")
        print("Type /help for commands, exit / quit or Ctrl-D to leave\n")
        try:
            while True:
                try:
                    text = input("You> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if not text:
                    continue
                if text.lower() in ("exit", "quit", "退出"):
                    break
                slash_reply = self._handle_slash_command(text)
                if slash_reply is not None:
                    print(slash_reply)
                    continue
                try:
                    reply = self.run_turn(text, stream=True)
                    if not getattr(self, "_last_streamed", False):
                        print("Agent>", reply)
                except Exception as exc:
                    print(f"Error: {exc}")
        finally:
            self._save_history()


def main():
    parser = argparse.ArgumentParser(description="Local terminal file & web assistant (mac-agent)")
    parser.add_argument("--root", default=".", help="working dir; agent may only modify files inside it (default: current dir)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model name (default: {DEFAULT_MODEL})")
    parser.add_argument("--trash-dir", default=None, help="trash dir (default: ~/.Trash)")
    parser.add_argument("instruction", nargs="?", help="一次性指令；不提供则进入交互模式")
    args = parser.parse_args()

    agent = Agent(args.root, model=args.model, trash_dir=args.trash_dir)
    agent.check_model()
    if args.instruction:
        reply = agent.run_turn(args.instruction, stream=True)
        if not getattr(agent, "_last_streamed", False):
            print("Agent>", reply)
    else:
        agent.repl()
