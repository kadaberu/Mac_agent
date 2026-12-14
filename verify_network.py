#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mac Agent 联网功能验证脚本：在用户自己的终端运行（需要有网络）。
用法：python3 verify_network.py
"""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent as ag  # noqa: E402


def main():
    a = ag.Agent(os.getcwd())

    print("== 1. yt-dlp & 本地代理检测 ==")
    yt = shutil.which("yt-dlp")
    print("yt-dlp:", yt or "未安装（先跑：pip3 install --user yt-dlp）")
    print("proxy:", a.http._http_proxy() or "(直连)")

    print("\n== 2. search_web 中文网站检索（清华大学 官网）==")
    r = a.tools.execute_tool("search_web", {"query": "清华大学 官网", "open_browser": False})
    print("engine:", r.get("engine"), "count:", r.get("count"))
    for item in (r.get("results") or [])[:3]:
        print(" -", item["title"], "->", item["url"])

    print("\n== 3. search_web 英文网站检索（Python official docs）==")
    r = a.tools.execute_tool("search_web", {"query": "Python official docs", "site": "bing", "open_browser": False})
    print("engine:", r.get("engine"), "count:", r.get("count"))
    for item in (r.get("results") or [])[:3]:
        print(" -", item["title"], "->", item["url"])

    print("\n== 4. fetch_web 普通网页正文提取（python.org，省略 https://）==")
    r = a.tools.execute_tool("fetch_web", {"url": "python.org"})
    print((r.get("content") or r.get("error") or "")[:400])

    print("\n== 5. B站数字ID → BV 解析（113006243481679）==")
    bv = a.tools.handlers._resolve_bili_bvid("113006243481679")
    print("结果:", bv or "失败")

    print("\n== 6. YouTube 频道查找：野兽先生 ==")
    r = a.tools.execute_tool("lookup_creator", {"site": "youtube", "name": "野兽先生"})
    print(json.dumps(r, ensure_ascii=False, indent=1))

    print("\n== 7. B站 UP主查找：老番茄 + 空间真实标题抓取 ==")
    r = a.tools.execute_tool("lookup_creator", {"site": "bilibili", "name": "老番茄"})
    print("UID:", r.get("uid"), "URL:", r.get("url"))
    if r.get("url"):
        r2 = a.tools.execute_tool("fetch_web", {"url": r["url"]})
        print((r2.get("content") or r2.get("error") or "")[:500])

    print("\n== 8. fetch_web：MrBeast 频道最近视频 ==")
    r = a.tools.execute_tool("fetch_web", {"url": "https://www.youtube.com/@MrBeast/videos"})
    print((r.get("content") or r.get("error") or "")[:500])

    print("\n验证结束。")


if __name__ == "__main__":
    main()
