#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only live network verification script for Mac Agent (requires internet access).
Usage: python3 verify_network.py
"""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent as ag  # noqa: E402


def main():
    a = ag.Agent(os.getcwd())

    print("== 1. yt-dlp & local proxy detection ==")
    yt = shutil.which("yt-dlp")
    print("yt-dlp:", yt or "not installed (optional: brew install yt-dlp)")
    print("proxy:", a.http._http_proxy() or "(direct)")

    print("\n== 2. search_web general web search (Python official docs) ==")
    r = a.tools.execute_tool("search_web", {"query": "Python official docs", "site": "bing", "open_browser": False})
    print("engine:", r.get("engine"), "count:", r.get("count"))
    for item in (r.get("results") or [])[:3]:
        print(" -", item["title"], "->", item["url"])

    print("\n== 3. search_web live instant data (Tokyo weather) ==")
    r = a.tools.execute_tool("search_web", {"query": "Tokyo weather", "open_browser": False})
    print("engine:", r.get("engine"), "instant_answer:", (r.get("instant_answer") or "(none)")[:200])

    print("\n== 4. fetch_web plain webpage extraction (python.org, omitting https://) ==")
    r = a.tools.execute_tool("fetch_web", {"url": "python.org"})
    print((r.get("content") or r.get("error") or "")[:400])

    print("\n== 5. lookup_creator YouTube channel lookup (MrBeast) ==")
    r = a.tools.execute_tool("lookup_creator", {"site": "youtube", "name": "MrBeast"})
    print(json.dumps(r, ensure_ascii=False, indent=1))

    print("\n== 6. fetch_web YouTube channel recent videos (MrBeast) ==")
    r = a.tools.execute_tool("fetch_web", {"url": "https://www.youtube.com/@MrBeast/videos"})
    print((r.get("content") or r.get("error") or "")[:500])

    print("\nVerification complete.")


if __name__ == "__main__":
    main()
