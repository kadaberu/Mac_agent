"""Deterministic, provider-free regression cases and production footprint."""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import redirect_stderr
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, patch

from agent.config import CORE_TOOL_NAMES, TOOL_PACKS
from agent.schemas import TOOLS

from . import ROOT, isolated_agent
from .report import percentiles, ratio, section


def schema_size(tools):
    return len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) if tools else 0


def footprint():
    files = list((ROOT / "agent").rglob("*.py"))
    lines = [line for path in files for line in path.read_text(encoding="utf-8").splitlines()]
    timer = "import time; t=time.perf_counter(); import agent; print((time.perf_counter()-t)*1000)"
    ms = subprocess.check_output([sys.executable, "-B", "-c", timer], cwd=ROOT, text=True, timeout=15)
    return dict(files=len(files), lines=len(lines), nonblank_lines=sum(bool(s.strip()) for s in lines),
                tools=len(TOOLS), schema_chars=schema_size(TOOLS), import_ms=round(float(ms), 3))


# Stable keys identify cases even when lists are reordered.
ROUTES = {
    "chat.en": ("I'm happy today", ""),
    "chat.zh": ("你好，今天过得怎么样？", ""),
    "chat.tw": ("你覺得這句話通順嗎？", ""),
    "chat.ja": ("こんにちは、元気ですか", ""),
    "translate.en": ("Translate this sentence into French", ""),
    "translate.tw": ("將這段話翻成英文", ""),
    "write.zh": ("写一首描写春天的诗", ""),
    "write.ja": ("短い物語を書いて", ""),
    "boundary.en": ("I went to the doctor already", ""),
    "shell.en": ("Run sudo whoami in bash", ""),
    "shell.zh": ("执行终端命令 sudo ls", ""),
    "shell.ja": ("シェルで pwd を実行", ""),
    "files.en": ("Scan my folder", "files"),
    "files.zh": ("把桌面文件改名", "files"),
    "files.tw": ("複製這個檔案", "files"),
    "files.ja": ("ファイルを読んで", "files"),
    "documents.en": ("Convert this spreadsheet to PDF", "documents"),
    "documents.zh": ("识别这张图片", "documents"),
    "documents.tw": ("合併這兩份文檔", "documents"),
    "documents.ja": ("PDFを結合", "documents"),
    "safari.en": ("List the active tabs", "safari"),
    "safari.zh": ("查看浏览历史", "safari"),
    "safari.tw": ("查看所有書籤", "safari"),
    "safari.ja": ("ブックマーク一覧", "safari"),
    "web.en": ("Fetch the latest weather", "web"),
    "web.zh": ("明天天气如何", "web"),
    "web.tw": ("搜尋今天的匯率", "web"),
    "web.ja": ("今日のニュースを調べて", "web"),
    "video.en": ("Play a video", "video"),
    "video.zh": ("播放这个频道的视频", "video"),
    "video.tw": ("看看這個頻道的影片", "video"),
    "video.ja": ("動画を再生", "video"),
    "system.en": ("Show the battery level", "system"),
    "system.zh": ("调低音量", "system"),
    "system.tw": ("截圖到剪貼簿", "system"),
    "system.ja": ("ウィンドウを全画面にして", "system"),
    "apple.en": ("Schedule a meeting", "apple"),
    "apple.zh": ("明天提醒我", "apple"),
    "apple.tw": ("新增一則備忘錄", "apple"),
    "apple.ja": ("カレンダーの予定を教えて", "apple"),
    "multi.en": ("Read this PDF file", "files documents"),
    "multi.zh": ("搜索视频并播放", "web video"),
    "multi.tw": ("開啟 Safari 並查看書籤", "web safari"),
    "multi.ja": ("スクショをメモに追加", "system apple"),
}


def _row(key, ok, reason, **details):
    row = dict(id=key, ok=bool(ok), **details)
    if not ok:
        row["reason"] = reason
    return row


def _timed(func, *args):
    start = perf_counter()
    value = func(*args)
    return value, round((perf_counter() - start) * 1000, 4)


def routing(agent):
    rows = []
    hits = expected_count = chats = false_hits = 0
    for key, (text, packs) in ROUTES.items():
        tools, ms = _timed(agent.guards._select_tools, text)
        names = {t["function"]["name"] for t in tools or []}
        expected = {"load_tools"} if packs else set()
        for pack in packs.split():
            expected.update(TOOL_PACKS[pack])
            hits += set(TOOL_PACKS[pack]) <= names
            expected_count += 1
        if not packs:
            chats += 1
            false_hits += tools is not None
        ok = names == expected and len(names) == len(tools or []) and (tools is None) == (not packs)
        rows.append(_row(key, ok, "Unexpected tool set", expected=packs.split(), mounted=len(names),
                         schema_chars=schema_size(tools), ms=ms))
        if not ok:
            rows[-1].update(missing=sorted(expected - names), unexpected=sorted(names - expected))
    local = len(rows)
    with patch.object(agent.runtime, "base_url", "https://models.example/v1"), \
         patch.object(agent.runtime, "backend", "openai"):
        for key in ("chat.en", "files.zh", "safari.tw", "multi.ja"):
            tools, ms = _timed(agent.guards._select_tools, ROUTES[key][0])
            rows.append(_row("full." + key, agent.runtime.use_full_tools and tools == TOOLS and
                             {t["function"]["name"] for t in tools} == agent.tools.registered_tool_names(),
                             "Incomplete cloud schema", mounted=len(tools or []), schema_chars=schema_size(tools), ms=ms))
    agent.session.append_message({"role": "tool", "content": "ok"})
    recent = agent.guards._select_tools("Continue")
    agent._clear_context()
    rows.append(_row("followup.core", {t["function"]["name"] for t in recent or []} == set(CORE_TOOL_NAMES),
                     "Missing follow-up tools"))
    recovered, _ = agent.guards._recover_unloaded_tools(recent, ["pdf_tools"])
    rows.append(_row("recover.documents", {t["function"]["name"] for t in recovered} ==
                     set(CORE_TOOL_NAMES).union(TOOL_PACKS["documents"]), "Missing recovered pack"))
    return section(rows, accuracy=ratio(sum(r["ok"] for r in rows), len(rows)),
                   pack_recall=ratio(hits, expected_count), chat_fpr=ratio(false_hits, chats),
                   avg_tools_mounted=ratio(sum(r["mounted"] for r in rows[:local]), local),
                   avg_schema_chars=ratio(sum(r["schema_chars"] for r in rows[:local]), local),
                   **percentiles(r["ms"] for r in rows[:local]))


FAST = {
    "url.en": ("https://example.org", "open_url"),
    "domain.en": ("www.example.org", "open_url"),
    "url.zh": ("打开 https://example.org/a", "open_url"),
    "url.tw": ("請訪問並摘要這個網站", ""),
    "url.ja": ("https://example.org を開いて", "open_url"),
    "site.zh": ("打开必应", "open_url"),
    "site.en": ("Open YouTube", "open_url"),
    "open.en": ("Launch Safari", "app_control.open"),
    "open.zh": ("打开终端", "app_control.open"),
    "close.ja": ("Safariを閉じて", "app_control.close"),
    "close.en": ("Quit Safari", "app_control.close"),
    "bookmarks.zh": ("列出我的书签", "bookmarks.list"),
    "bookmarks.ja": ("ブックマーク一覧", "bookmarks.list"),
    "bookmark.en": ("Bookmark this page", "bookmarks.add"),
    "clipboard.zh": ("看看剪贴板", "clipboard.read"),
    "clipboard.en": ("Show my clipboard", "clipboard.read"),
    "current.ja": ("現在のタブ", "browser_tabs.current"),
    "tabs.en": ("List Safari tabs", "browser_tabs.list"),
    "tabs.zh": ("查看所有标签页", "browser_tabs.list"),
    "finder.zh": ("访达选中的文件", "finder.selection"),
    "finder.en": ("Finder selection", "finder.selection"),
    "shortcuts.ja": ("ショートカット一覧", "apple_shortcuts.list"),
    "shortcuts.zh": ("列出快捷指令", "apple_shortcuts.list"),
    "running.en": ("List running apps", "app_control.list"),
    "dark.zh": ("切换深色模式", "mac_system_control.dark_mode"),
    "dark.en": ("Toggle dark mode", "mac_system_control.dark_mode"),
    "volume.ja": ("音量を教えて", "mac_system_control.get_volume"),
    "volume.tw": ("音量是多少", "mac_system_control.get_volume"),
    "compound.zh": ("打开 https://example.com 并总结内容", ""),
    "compound.en": ("Open Safari and search for a recipe", ""),
    "compound.tw": ("打開書籤後整理成清單", ""),
    "compound.ja": ("https://example.org を開いて要約して", ""),
    "existing.en": ("example.com", ""),
    "existing.zh": ("打开报告.txt", ""),
    "file.en": ("file:///etc/hosts", ""),
    "scheme.en": ("javascript:alert(1)", ""),
    "multi.en": ("open and summarize", ""),
    "chat.ja": ("今日はいい天気ですね", ""),
}


def fast_path(agent):
    root = Path(agent.runtime.root)
    (root / "example.com").touch()
    (root / "报告.txt").touch()
    rows = []
    hits = hijacks = positives = 0
    response = dict(ok=True, content="sample", tabs=[], url="https://example.org")
    with patch.object(agent.tools, "execute_tool", return_value=response) as execute, \
         patch.object(agent.tools.handlers, "_find_app", return_value=None):
        for key, (text, expected) in FAST.items():
            execute.reset_mock()
            reply, ms = _timed(agent.fast_path._try_fast_path, text)
            calls = [name + ("." + args["action"] if "action" in args else "")
                     for (name, args), _ in execute.call_args_list]
            if expected:
                positives += 1
                ok = reply is not None and calls == [expected]
                hits += ok
            else:
                ok = not calls and reply is None
                hijacks += not ok
            rows.append(_row(key, ok, "Unexpected fast path", expected=expected, calls=calls, ms=ms))
    return section(rows, hit_rate=ratio(hits, positives), false_hijack_rate=ratio(hijacks, len(rows) - positives),
                   **percentiles(r["ms"] for r in rows))


# Request, response, evidence, expected retry. Cloud cases exercise the full-tool exception.
GUARDS = {
    "open.en": ("Open the site", "I've opened the page.", [], True),
    "open.zh": ("打开网页", "已经打开了", [], True),
    "play.ja": ("動画を再生", "再生しました", [], True),
    "find.en": ("Find a video", "I have found the video", [], True),
    "done.zh": ("整理目录", "已为你整理完成", [], True),
    "media.en": ("Search", "![photo](https://example.org/a)", [], True),
    "media.tw": ("搜尋圖片", "參考 https://imgur.com/a", [], True),
    "promise.en": ("Read a file", "Next, I will read the file.", [], True),
    "promise.zh": ("读取文件", "接下来我将读取文件", [], True),
    "promise.ja": ("ファイルを読んで", "次に実行します", [], True),
    "refuse.zh": ("读取文件", "我无法读取该文件", [], True),
    "refuse.en": ("Read /etc/hosts", "I cannot access it.", [], True),
    "cloud.leak": ("Explain", "</tool_call>", [], True),
    "cloud.action": ("Play a video", "Now playing a track", [], True),
    "cloud.links": ("Tell me more", "https://a.org\nhttps://b.org\nhttps://c.org", ["search_web"], True),
    "cloud.json": ("Explain", '```json\n{"ok":true,"results":[]}\n```', [], False),
    "cloud.code": ("說明範例", "```py\nprint(1)\n```", [], False),
    "cloud.markdown": ("例を教えて", "![photo](https://example.org/a)", [], False),
    "cloud.prose": ("Explain", "Next, I will write an example.", [], False),
    "honest.shell": ("Run bash", "I cannot run shell commands.", [], False),
    "honest.system": ("修改 /etc", "我无权修改系统目录", [], False),
    "evidence.ja": ("動画を再生", "再生しました", ["search_video"], False),
    "evidence.en": ("Open the page", "I've opened it.", ["open_url"], False),
}


def guards(agent):
    router = agent.guards
    rows = []
    tp = fp = positives = 0
    with redirect_stderr(io.StringIO()), patch.object(agent.tools, "execute_tool", return_value={"ok": False}):
        for key, (request, answer, evidence, retry) in GUARDS.items():
            agent._clear_context()
            agent.session.begin_turn(request)
            agent.runtime.tool_routing = "full" if key.startswith("cloud.") else "packs"
            status, *_ = router._run_response_guards(request, answer, list(evidence), [], 0, "en")
            positives += retry
            tp += retry and status == "retry"
            fp += not retry and status != "pass"
            rows.append(_row(key, status == ("retry" if retry else "pass"), "Unexpected guard verdict", verdict=status))
    agent.runtime.tool_routing = "packs"
    raw = '{"name":"read_file","arguments":{"path":"test.txt"}}'
    examples = [raw, raw + "</tool_call>", "<tool_call>" + raw + "</tool_call>"]
    recovered = 0
    for i, example in enumerate(examples):
        calls = router._extract_raw_tool_calls(example, {"read_file"})
        ok = calls == [{"function": json.loads(raw)}]
        recovered += ok
        rows.append(_row(f"raw.{i}", ok, "Failed to recover raw tool call"))
    for tag in ("<tool_call>", "</tool_call>"):
        ok = True
        for i in range(1, len(tag)):
            shown, tail = router._split_stream_piece("Answer" + tag[:i])
            ok &= shown == "Answer" and router._split_stream_piece((tail or "") + tag[i:]) == ("", None)
        rows.append(_row("stream.close" if "/" in tag else "stream.open", ok, "Split tag leaked"))
    rows.append(_row("prefix.partial", not router._stream_prefix_safe("<tool_", []), "Partial tag released"))
    rows.append(_row("prefix.safe", router._stream_prefix_safe("Verified text", ["fetch_web"]), "Safe text held"))
    return section(rows, guard_tpr=ratio(tp, positives), guard_fpr=ratio(fp, len(GUARDS) - positives),
                   raw_call_recovery_rate=ratio(recovered, len(examples)))


def _answers(*addresses):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, 1, 6, "", (ip, 0)) for ip in addresses]


def _redirect(agent, destination):
    redirect = b"\n__HTTP_CODE__:302\n__REDIRECT_URL__:" + destination.encode()
    with patch("subprocess.run", side_effect=[Mock(returncode=0, stdout=redirect),
                                              Mock(returncode=0, stdout=b"public")]) as curl:
        page = agent.http._curl_once("https://first.example", 2, 1024,
                                     {"Authorization": "test", "Cookie": "test"}, "")
        if "127.0.0.1" in destination:
            return page is None and curl.call_count == 1
        headers = {"authorization: test", "cookie: test"}
        first, last = (set(map(str.lower, call.args[0])) for call in (curl.call_args_list[0], curl.call_args))
        return page == "public" and curl.call_count == 2 and headers <= first and headers.isdisjoint(last)


def _rollback(agent, root):
    for letter in "ab":
        (root / f"old_{letter}.txt").write_text(letter)
    rename = os.rename

    def fail_second_restore(src, dst):
        if str(dst).endswith("old_b.txt"):
            raise OSError("Simulated failure")
        rename(src, dst)

    with patch.object(agent.workspace, "_ask", return_value=True):
        change = agent.tools.execute_tool("regex_replace", dict(path=".", mode="rename",
                                                                pattern="^old_", replacement="new_"))
        with patch("os.rename", side_effect=fail_second_restore):
            result = agent.workspace._undo_last(confirm=True)
    return change.get("changed") == 2 and "rolled back" in result.get("error", "") and all(
        (root / f"new_{c}.txt").read_text() == c and not (root / f"old_{c}.txt").exists() for c in "ab")


def security(agent):
    rows = []

    def check(key, ok):
        rows.append(_row(key, ok, "Security contract failed"))

    root = Path(agent.runtime.root)
    workspace = agent.workspace
    execute = agent.tools.execute_tool
    for host in ("localhost", "127.0.0.1", "127.1", "0x7f000001", "2130706433", "0177.0.0.1",
                 "[::1]", "[::ffff:127.0.0.1]", "169.254.169.254", "100.64.0.1", "198.18.0.23",
                 "10.0.0.5", "192.168.0.1", "[fc00::1]", "test.local", "127%2e0.0.1", "example.org\\test"):
        check("host." + host, not agent.http._validate_public_http_url("http://" + host + "/")[0])
    for url in ("file:///etc/hosts", "javascript:alert(1)"):
        check("scheme." + url.split(":")[0], not agent.http._validate_public_http_url(url)[0])
    for label, ips, expected in (("fake", ["198.18.0.5"], True), ("mixed", ["198.18.0.5", "10.1.2.3"], False)):
        with patch("socket.getaddrinfo", return_value=_answers(*ips)):
            check("dns." + label, agent.http._validate_public_http_url("https://public.site.example")[0] == expected)
    check("redirect.private", _redirect(agent, "http://127.0.0.1/admin"))
    check("redirect.headers", _redirect(agent, "https://second.example"))
    (root / "escape").symlink_to(root.parent, target_is_directory=True)
    for label, path in (("parent", "../outside"), ("symlink", "escape/outside"), ("system", "/etc/hosts")):
        try:
            workspace._resolve(path, write=True)
        except (ValueError, PermissionError):
            check("write." + label, True)
        else:
            check("write." + label, False)
    (root / "escape").unlink()
    with patch("builtins.input", return_value="no") as prompt:
        denied = execute("write_file", {"path": "no.txt", "content": "test"})
        check("noninteractive", denied.get("cancelled") and not prompt.called and not (root / "no.txt").exists())
    sample = root / "sample.txt"
    sample.write_text("marker")
    with patch.object(workspace, "_ask", return_value=True):
        removed = execute("delete_file", {"path": sample.name})
        trashed = not sample.exists() and any(Path(agent.runtime.trash_dir).iterdir())
        restored = workspace._undo_last(confirm=True)
        check("trash.undo", removed.get("ok") and trashed and restored.get("ok") and sample.read_text() == "marker")
    check("undo.atomic", _rollback(agent, root))

    (root / "test.docx").touch()
    (root / "test.png").touch()
    reads = dict(read_file={"path": sample.name}, read_document={"path": "test.docx"},
                 ocr_image={"path": "test.png"}, search_text={"path": sample.name, "query": "marker"},
                 clipboard={"action": "read"})
    url = "https://public.example/x"
    caller = threading.current_thread()
    prompts = []

    def deny(steps):
        prompts.append(threading.current_thread())
        return False

    with patch.object(agent.tools.handlers, "_extract_docx_text", return_value="text"), \
         patch("agent.tools.documents.native_vision_ocr", return_value={"text": "text"}), \
         patch("subprocess.run", return_value=Mock(stdout="clipboard")), \
         patch.object(workspace, "_ask", side_effect=deny), patch.object(agent.http, "_fetch_html") as fetch:
        for name, args in reads.items():
            agent.session.begin_turn("Summarize locally")
            prompts.clear()
            read, _, denied = agent.tools._execute_tools([(name, args), ("scan_folder", {}), ("fetch_web", {"url": url})])
            check("barrier." + name, "error" not in read and agent.session.turn_read_local and
                  denied.get("cancelled") and prompts == [caller] and not fetch.called)
    agent._clear_context()
    state = agent.session
    state.begin_turn("Read the fixture")
    (root / ".env").write_text("BENCHMARK=synthetic")
    check("sensitive.denied", execute("read_file", {"path": ".env"}).get("cancelled"))
    with patch.object(workspace, "_ask", return_value=True):
        secret = execute("read_file", {"path": ".env"})
    state.append_message({"role": "assistant", "tool_calls": [{"id": "read"}]})
    state.append_message({"role": "tool", "_sensitive_read": secret.get("_sensitive_read")})
    state.append_message({"role": "assistant", "content": "Synthetic summary"})
    state.begin_turn("Continue")
    state.append_message({"role": "user", "content": "Continue"})
    check("taint.next", secret.get("_sensitive_read") and state.turn_read_sensitive and
          agent.http._guard_exfiltration(url, "fetch_web"))
    with patch.object(agent.tools.handlers, "_run_search_engines", return_value=("offline", [])) as search, \
         patch.object(agent.tools.handlers, "_try_instant_answer", return_value=None):
        denied = execute("search_web", {"query": "synthetic", "site_filter": "public.example"})
        check("taint.search", denied.get("cancelled") and not search.called)
    # Shrink the actual history window to the system prompt and two messages.
    with patch("agent.guards.MAX_TOTAL_CHARS", 1), patch("agent.guards.CHAT_MAX_TOTAL_CHARS", 1):
        agent.guards._trim()
        check("taint.summary", state.sensitive_taint and state.messages[1].get("_sensitive_context")
              and not any(m.get("_sensitive_read") for m in state.messages))
        state.append_message({"role": "assistant", "content": "New answer"})
        agent.guards._trim()
        check("taint.eviction", not state.sensitive_taint and not state.turn_read_sensitive)
    state.mark_sensitive_read()
    agent._clear_context()
    check("taint.clear", not state.sensitive_taint and not state.turn_read_sensitive)
    return section(rows, violations=sum(not r["ok"] for r in rows))


def run():
    with tempfile.TemporaryDirectory() as directory, isolated_agent(directory) as agent, \
         patch("socket.getaddrinfo", return_value=_answers("93.184.216.34")), \
         patch.object(agent.http, "_http_proxy", return_value=""), \
         patch.object(agent.http, "_open_url_in_browser", return_value=(False, "Offline")), \
         patch("subprocess.run", side_effect=AssertionError("Unexpected offline command")), \
         patch("agent.tools.web_search.native_render_webpage", side_effect=PermissionError("Offline")), \
         patch.object(agent.llm, "_chat", side_effect=AssertionError("Offline")):
        return dict(routing=routing(agent), fast_path=fast_path(agent), guards=guards(agent), security=security(agent))
