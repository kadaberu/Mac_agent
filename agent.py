#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
qwen-agent — 终端本地文件助手

通过本机 Ollama 调用 qwen 模型，用自然语言指挥它扫描、读取、
总结和操作文件。所有修改操作都会先展示计划、等待用户确认，
删除只移入废纸篓，并写入审计日志。

用法：
    python3 agent.py --root ~/项目 "把 work 里的 .md 文件移到 docs/"
    python3 agent.py --root ~/项目          # 进入交互模式
"""

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

try:
    import readline  # noqa: F401  让 input() 支持方向键和行编辑
except ImportError:
    pass

# 自带 pypdf（vendor/ 目录），保证 PDF 读取不依赖额外安装
_VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
if os.path.isdir(_VENDOR) and _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)

DEFAULT_MODEL = os.environ.get("QWEN_AGENT_MODEL", "qwen2.5:7b-instruct-q4_K_M")
OLLAMA_URL = os.environ.get("QWEN_AGENT_OLLAMA_URL", "http://127.0.0.1:11434")
QWEN_AGENT_PROXY = os.environ.get("QWEN_AGENT_PROXY", "")
AUDIT_LOG = os.environ.get("QWEN_AGENT_AUDIT", os.path.expanduser("~/.local-file-agent/audit.log"))
MEMORY_FILE = os.environ.get("QWEN_AGENT_MEMORY", os.path.expanduser("~/.local-file-agent/memory.md"))
BOOKMARKS_FILE = os.environ.get("QWEN_AGENT_BOOKMARKS", os.path.expanduser("~/.local-file-agent/bookmarks.json"))
TRASH_DEFAULT = os.path.expanduser("~/.Trash")

MAX_FILES = 500
MAX_SCAN_CHARS = 20000
MAX_READ_BYTES = 512 * 1024
MAX_READ_CHARS = 30000
MAX_WRITE_CHARS = 100000
MAX_TOTAL_CHARS = 50000
CHAT_MAX_TOTAL_CHARS = 6000
MAX_TOOL_RESULT_CHARS = 20000
MAX_TOOL_ROUNDS = 12

SKIP_DIRS = {".git", "node_modules", "target", "dist", "build", ".next", "__pycache__"}
TEXT_EXTS = {
    "md", "markdown", "txt", "json", "csv", "ts", "tsx", "js", "jsx", "rs", "py",
    "toml", "yaml", "yml", "html", "css", "xml", "sh",
    "conf", "cfg", "ini", "log", "plist", "env", "properties", "hosts", "config",
}
MAX_NO_EXT_BYTES = 64 * 1024
USER_FOLDER_NAMES = {
    "桌面": "Desktop",
    "下载": "Downloads",
    "文档": "Documents",
    "图片": "Pictures",
    "影片": "Movies",
}
CONVERT_EXTS = {
    "pdf": "pdf",
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "rtf": "rtf:Rich Text Format",
    "txt": "txt:Text",
}
MAX_CONVERT_BYTES = 100 * 1024 * 1024

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "scan_folder",
            "description": "扫描本地任意目录，返回其中所有文件和子目录的清单（相对 root 的路径、大小、是否可读文本）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地目录路径（相对 root 或绝对路径），默认当前目录 '.'"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取文本文件的内容（仅限常见文本格式，单个文件最大 512KB，最多返回前 30000 字符）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地文件路径（相对 root 或绝对路径）"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_pdf",
            "description": "读取 PDF 文件的文字内容（依赖本机 LibreOffice；图片型/扫描件 PDF 无法提取文字）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 PDF 文件路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_word",
            "description": "读取 Word（.docx/.doc）文件的文字内容（依赖本机 LibreOffice）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 Word 文件路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_file",
            "description": "在 PDF / Word（docx、doc）/ RTF / txt 之间互相转换（依赖本机 LibreOffice）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源文件路径（本地任意位置）"},
                    "dst": {"type": "string", "description": "目标文件路径，必须在 root 或主目录内（扩展名决定输出格式）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_rtf",
            "description": "读取 RTF 文件的纯文本内容（自动去掉格式代码）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 RTF 文件路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在 root 内创建新文件或覆盖写入文本文件。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对 root 的文件路径"},
                    "content": {"type": "string", "description": "要写入的完整文本内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "move_file",
            "description": "移动或重命名文件/目录（必须在 root 内）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "相对 root 的源路径"},
                    "dst": {"type": "string", "description": "相对 root 的目标路径（可以是新名字或目标目录）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "copy_file",
            "description": "复制文件/目录到 root 内另一个位置。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "相对 root 的源路径"},
                    "dst": {"type": "string", "description": "相对 root 的目标路径"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "删除文件或目录，只会移入废纸篓（可恢复），不会永久删除。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对 root 的文件或目录路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "在目录里全文搜索包含指定文字的本地文件，返回文件清单（支持中文）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的文字"},
                    "path": {"type": "string", "description": "要搜索的目录（默认 '.'）"},
                    "max_results": {"type": "integer", "description": "最多返回多少个文件（默认 30）"},
                    "file_type": {"type": "string", "description": "可选：限定文件类型，如 'md' 或 'py,md'（不填搜索所有文本）"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_archive",
            "description": "把多个文件/文件夹打包成一个 zip 压缩包。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "files": {"type": "array", "items": {"type": "string"}, "description": "要打包的文件或文件夹路径列表"},
                    "output": {"type": "string", "description": "压缩包输出路径（.zip），必须在 root 或主目录内"},
                },
                "required": ["files", "output"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_archive",
            "description": "解压 zip 压缩包到指定目录（自动防止路径穿越）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "archive": {"type": "string", "description": "zip 压缩包路径"},
                    "dest": {"type": "string", "description": "解压目标目录，必须在 root 或主目录内"},
                },
                "required": ["archive", "dest"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_clipboard",
            "description": "读取剪贴板中的文本内容。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_clipboard",
            "description": "把文本写入剪贴板。",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "要复制的文本"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_image",
            "description": "用 macOS 自带 sips 处理图片：调整大小（如 50% 或 1024）和/或转换格式（jpg/png 等）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源图片路径（本地任意位置）"},
                    "dst": {"type": "string", "description": "输出图片路径，必须在 root 或主目录内（扩展名决定格式）"},
                    "size": {"type": "string", "description": "可选：缩放比例如 '50%'，或最大边长数字如 '1024'"},
                    "quality": {"type": "integer", "description": "可选：图片质量 0-100（仅 jpeg 等有损格式）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "backup_folder",
            "description": "把整个文件夹复制备份到目标目录（自动加时间戳，跳过隐藏文件和符号链接）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "要备份的文件夹路径（本地任意位置）"},
                    "dst_dir": {"type": "string", "description": "备份存放目录，必须在 root 或主目录内"},
                },
                "required": ["src", "dst_dir"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "把用户的重要信息/偏好记入长期记忆文件，下次启动会话仍然有效（无需确认）。",
            "parameters": {
                "type": "object",
                "properties": {"content": {"type": "string", "description": "要记住的内容（最多 2000 字符）"}},
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "在默认浏览器中打开网页。可以直接给完整网址（https://...），也可以给常见网站名（如 YouTube、Google、B站），会自动补全网址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "网址或网站名，例如 https://www.youtube.com 或 YouTube"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "打开 macOS 上的应用程序（如 Safari、QQ、网易云音乐）。支持应用名或 .app 路径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "应用名称或路径，例如 Safari、QQ、网易云音乐"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_tab",
            "description": "在默认浏览器的新标签页中打开网页。支持完整网址或常见网站名（YouTube、B站 等）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "网址或网站名，例如 https://www.youtube.com 或 YouTube"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_bookmark",
            "description": "收藏一个网站（存入本地书签文件）。同名收藏会更新网址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "收藏名称，例如 我的YouTube"},
                    "url": {"type": "string", "description": "网址或网站名"},
                },
                "required": ["name", "url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_bookmarks",
            "description": "列出本地收藏的所有网站。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_bookmark",
            "description": "打开一个已收藏的网站。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "收藏名称"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "关闭一个 macOS 应用程序（优先优雅退出，应用会提示保存未保存内容）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "应用名称，例如 Safari、QQ"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "在搜索引擎中搜索关键词并打开结果页（支持 google / bing / baidu / bilibili / youtube）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "搜索引擎：google / bing / baidu / bilibili / youtube"},
                    "query": {"type": "string", "description": "搜索关键词"},
                },
                "required": ["site", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_video",
            "description": "搜索 YouTube 或 B站 的视频，并默认在浏览器打开第 1 个结果（可指定第几个、可排序：播放量/最新）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube 或 bilibili"},
                    "query": {"type": "string", "description": "搜索关键词"},
                    "index": {"type": "integer", "description": "打开第几个结果（默认 1）"},
                    "sort": {"type": "string", "description": "排序：'播放量' 或 '最新'；不填用站点默认排序"},
                },
                "required": ["site", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_creator",
            "description": "打开 B站 UP主 或 YouTube 频道的创作者搜索页，用于找某个博主/媒体/频道本人。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube 或 bilibili"},
                    "name": {"type": "string", "description": "创作者名称，例如 央视"},
                },
                "required": ["site", "name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_creator",
            "description": "根据创作者的中文名/模糊名称，查出其在 YouTube 或 B站 的真实频道句柄/UID 和主页 URL（不打开页面，只返回结果）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube 或 bilibili"},
                    "name": {"type": "string", "description": "创作者名称，例如 野兽先生、央视"},
                },
                "required": ["site", "name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web",
            "description": "抓取网页内容并提取文字，供分析和汇报。YouTube/B站页面自动走 yt-dlp 提取结构化信息；普通网页返回正文文本。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要抓取的完整网址（http/https）"},
                },
                "required": ["url"],
            },
        },
    },
]

COMMON_SITES = {
    "youtube": "https://www.youtube.com",
    "油管": "https://www.youtube.com",
    "google": "https://www.google.com",
    "baidu": "https://www.baidu.com",
    "百度": "https://www.baidu.com",
    "bing": "https://www.bing.com",
    "github": "https://github.com",
    "bilibili": "https://www.bilibili.com",
    "b站": "https://www.bilibili.com",
    "哔哩哔哩": "https://www.bilibili.com",
    "weibo": "https://weibo.com",
    "微博": "https://weibo.com",
    "zhihu": "https://www.zhihu.com",
    "知乎": "https://www.zhihu.com",
    "douyin": "https://www.douyin.com",
    "抖音": "https://www.douyin.com",
    "taobao": "https://www.taobao.com",
    "淘宝": "https://www.taobao.com",
    "jd": "https://www.jd.com",
    "京东": "https://www.jd.com",
    "chatgpt": "https://chatgpt.com",
    "deepseek": "https://chat.deepseek.com",
    "ollama": "https://ollama.com",
    "pixiv": "https://www.pixiv.net",
    "p站": "https://www.pixiv.net",
    "pixiv站": "https://www.pixiv.net",
    "x": "https://x.com",
    "twitter": "https://twitter.com",
    "推特": "https://twitter.com",
    "instagram": "https://www.instagram.com",
    "ins": "https://www.instagram.com",
    "reddit": "https://www.reddit.com",
    "steam": "https://store.steampowered.com",
}
BLOCKED_APPS = {
    "finder", "dock", "systemuiserver", "controlcenter",
    "windowserver", "loginwindow", "coreaudiod",
}
EVIDENCE_TOOLS = {
    "lookup_creator", "fetch_web", "search_video", "search_web",
    "search_creator", "open_url", "open_tab", "open_bookmark",
}
TOOL_INTENT_RE = re.compile(
    r"扫描|读取|阅读|查看|创建|写入|保存|移动|移到|复制|删除|整理|打包|解压|转换|备份|"
    r"搜索|查找|剪贴板|记住|收藏|重命名|关闭|打开|"
    r"桌面|下载|文档|图片|影片|文件|目录|文件夹|网页|网站|浏览器|视频|频道|博主|UP主|主页|首页|空间|"
    r"scan|read|write|create|move|copy|delete|search|open|convert|backup|archive|"
    r"bookmark|clipboard|remember|rename|file|folder|directory"
)
TOOL_GROUPS = {
    "core": [
        "scan_folder", "read_file", "read_pdf", "read_word", "read_rtf",
        "search_text", "write_file", "move_file", "copy_file", "delete_file",
        "remember",
    ],
    "archive": ["create_archive", "extract_archive"],
    "convert": ["convert_file"],
    "image": ["process_image"],
    "backup": ["backup_folder"],
    "clipboard": ["read_clipboard", "write_clipboard"],
    "browser": [
        "open_url", "open_tab", "fetch_web", "search_web", "search_video",
        "search_creator", "lookup_creator", "add_bookmark",
        "list_bookmarks", "open_bookmark",
    ],
    "app": ["open_app", "close_app"],
}
TOOL_GROUP_RE = {
    "archive": re.compile(r"打包|压缩|解压|归档|archive|zip"),
    "convert": re.compile(r"转换|转化|转成|convert"),
    "image": re.compile(r"缩小|缩放|resize|sips|格式转换"),
    "backup": re.compile(r"备份|backup"),
    "clipboard": re.compile(r"剪贴板|clipboard"),
    "browser": re.compile(
        r"网页|网站|浏览器|视频|频道|博主|UP主|主页|首页|空间|收藏|书签|网址|链接|打开|"
        r"百度|google|youtube|bilibili|pixiv|twitter|steam|open|bookmark|fetch|lookup"
    ),
    "app": re.compile(r"应用|关闭|打开|Safari|Chrome|微信|VSCode|网易云|Photoshop|QQ|app"),
}
_SITE_NAMES = {k.casefold() for k in COMMON_SITES}

# 应用简称 → 真实应用名（键为小写去空格后的名称）
APP_ALIASES = {
    "outlook": "Microsoft Outlook",
    "word": "Microsoft Word",
    "excel": "Microsoft Excel",
    "ppt": "Microsoft PowerPoint",
    "powerpoint": "Microsoft PowerPoint",
    "ps": "Adobe Photoshop 2025",
    "photoshop": "Adobe Photoshop 2025",
    "pr": "Adobe Premiere Pro 2025",
    "premiere": "Adobe Premiere Pro 2025",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "wechat": "WeChat",
    "微信": "WeChat",
    "music": "网易云音乐",
    "网易云": "网易云音乐",
    "terminal": "Terminal",
    "终端": "Terminal",
    "finder": "Finder",
    "访达": "Finder",
    "notes": "Notes",
    "备忘录": "Notes",
    "steam": "Steam",
    "clash": "Clash Verge",
    "quark": "Quark",
    "ollama": "Ollama",
    "safari": "Safari",
}

SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "bing": "https://www.bing.com/search?q={}",
    "baidu": "https://www.baidu.com/s?wd={}",
    "百度": "https://www.baidu.com/s?wd={}",
    "bilibili": "https://search.bilibili.com/all?keyword={}",
    "b站": "https://search.bilibili.com/all?keyword={}",
    "哔哩哔哩": "https://search.bilibili.com/all?keyword={}",
    "youtube": "https://www.youtube.com/results?search_query={}",
    "油管": "https://www.youtube.com/results?search_query={}",
}
SEARCH_EXCLUDE_DIRS = [
    ".git", "node_modules", "target", "dist", "build", ".next",
    "Library", ".cache", ".Trash", "__pycache__", ".venv", "venv",
    "Pods", ".tox", ".idea", ".vscode",
]

CREATOR_SEARCH_URLS = {
    "bilibili": "https://search.bilibili.com/upuser?keyword={}",
    "b站": "https://search.bilibili.com/upuser?keyword={}",
    "哔哩哔哩": "https://search.bilibili.com/upuser?keyword={}",
    "youtube": "https://www.youtube.com/results?search_query={}&sp=EgIQAg%3D%3D",
    "油管": "https://www.youtube.com/results?search_query={}&sp=EgIQAg%3D%3D",
}


class Agent:
    _proxy_cache = None

    @classmethod
    def _http_proxy(cls):
        """返回可用 HTTP 代理：env 指定优先，其次探测常见本地代理端口。无则空串。"""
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
            for port in (7890, 7897, 7891, 1080, 8888, 10809):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.25)
                try:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        proxy = f"http://127.0.0.1:{port}"
                        break
                finally:
                    s.close()
        cls._proxy_cache = proxy
        return proxy

    def __init__(self, root, model=DEFAULT_MODEL, trash_dir=None):
        self.root = os.path.realpath(os.path.expanduser(root))
        if not os.path.isdir(self.root):
            raise SystemExit(f"Invalid root directory: {root}")
        self.model = model
        self.trash_dir = os.path.realpath(os.path.expanduser(trash_dir or TRASH_DEFAULT))
        home = os.path.expanduser("~")
        self.user_bases = [os.path.realpath(os.path.join(home, folder)) for folder in USER_FOLDER_NAMES.values()]
        # 修改类操作的范围：root + 主目录；读取不受此限制（本地任意位置可读）
        self.allowed_roots = [self.root, os.path.realpath(home)]
        self.memory = self._load_memory()
        self.messages = [{"role": "system", "content": self._system_prompt()}]

    @staticmethod
    def _load_memory():
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as fh:
                content = fh.read().strip()
            return content if len(content) <= 3000 else content[:3000] + "\n（记忆过长，已截断）"
        except FileNotFoundError:
            return ""
        except Exception:
            return ""

    def _system_prompt(self):
        now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M（%A）")
        prompt = (
            "你是运行在用户 Mac 上的本地 AI 助手，基于 qwen 模型。"
            "你既擅长普通聊天、回答问题、写作、翻译等通用对话，也具备文件操作能力。\n"
            f"工作目录（root）：{self.root}\n"
            f"当前系统时间：{now}（用户本地时区）。回答任何关于日期、年份、时间的问题都以这个时间为准。\n"
            "规则：\n"
            "1. 普通聊天、问答、写作、翻译等任务：直接回答，不要调用任何工具。\n"
            "2. 只有用户要求扫描、查看、创建、移动、复制、删除、整理文件时，才调用文件工具。\n"
            "3. 读取范围：本地任意位置都可以读取，包括 /etc、/System 等系统目录，用户要求读就照做（例如读取 /etc/hosts，"
            "直接调用 read_file 读取并汇报，不要以“系统目录/没有权限”为由拒绝）。"
            "修改（写入/移动/复制/删除/转换）范围：root 目录 + 主目录（~/），主目录之外不可修改。\n"
            "4. 用户说“桌面/下载/文档/图片/影片”时，直接映射到对应真实路径（例如 桌面/李白.txt → ~/Desktop/李白.txt），"
            "然后调用工具完成，不要反复询问具体路径，也不要让用户到 root 里找位置。\n"
            "5. 文件路径可以是相对 root 的路径，也可以是 ~ 开头或绝对的本地路径；"
            "不了解结构时先调用 scan_folder / read_file 获取真实结果，严禁猜测或编造。"
            "用户给的文件名可能不带扩展名（如“读取 报告”）：不要反问路径，直接调用 read_file / read_pdf / "
            "read_word / read_rtf 尝试，工具会自动匹配同名文件；若匹配到多个，工具会返回候选清单，"
            "你补全扩展名重试即可。\n"
            "6. 修改类工具（write_file、move_file、copy_file、delete_file）会自动请求用户确认，执行结果会返回给你。\n"
            "7. 删除只会移入废纸篓，可恢复；严禁在回复中直接伪造工具结果 JSON，一切结果必须来自真实工具调用。\n"
            "8. 文件任务完成后，用与用户输入相同的语言简洁总结做了什么、结果如何（中文输入就中文，英文输入就英文）。\n"
            "9. 一条指令包含多个文件任务时，必须逐个调用工具（可一次调用多个），直到全部完成，不能只做第一步就停下。\n"
            "10. 额外能力：可用 read_pdf / read_word / read_rtf 读取 PDF、Word、RTF 的文字内容；"
            "可用 convert_file 在 pdf / docx / doc / rtf / txt 之间互转（依赖本机 LibreOffice；图片型 PDF 没有文字可提取）。"
            "读取 PDF / Word / RTF 时必须调用 read_pdf / read_word / read_rtf，不要用 read_file。\n"
            "11. 其他本地工具：search_text 全文搜索、create_archive / extract_archive 打包解压、"
            "read_clipboard / write_clipboard 剪贴板、process_image 图片处理、backup_folder 备份、remember 长期记忆。\n"
            "12. 打开网页和应用：需要打开网页时先调用 open_url / open_tab（YouTube、Google、B站 等常见网站名直接识别），"
            "需要打开应用时先调用 open_app；这两个动作无需确认。"
            "调用工具时不要先写文字，直接生成 tool_calls；工具返回成功后再用一句话确认并结束。"
            "未调用工具之前，禁止在回复中声称已打开。"
            "页面由浏览器展示，终端里无法展示页面内容/图片/截图，不要主动提及展示、图片或截图。\n"
            "13. 浏览器与应用增强：open_tab 新标签页打开；add_bookmark / list_bookmarks / open_bookmark 收藏与打开收藏；"
            "close_app 关闭应用（优先优雅退出）。这些动作无需确认。\n"
            "14. 网络搜索：search_web 打开搜索引擎结果页；search_video 用 yt-dlp 搜索 YouTube / B站 视频并打开指定结果。"
            "用户说应用简称（Outlook、Word、PS、VSCode 等）时自动映射为完整应用名。"
            "若 search_video 报错或搜不到，改用 search_web 打开搜索结果页兜底；搜索失败时如实报告错误，不要假装成功。"
            "用户要求“播放量最高/最新”的视频时，把 sort 参数传给 search_video。\n"
            "15. 当用户说“播 XX 的视频 / 看 XX 的最新视频”，而 XX 可能是创作者（UP主、频道、媒体、明星、账号）时："
            "不要直接把 XX 当关键词搜索！先反问澄清：“你是想找 XX 这个博主/频道本人的视频，还是搜包含 XX 关键词的视频？”"
            "用户明确是博主本人后，再用 search_creator 打开创作者搜索页；用户说是关键词，才用 search_video / search_web。\n"
            "16. 用户说“去 XX 的主页 / 频道 / 空间”时：中文名或不确定的创作者名，禁止直接拼 youtube.com/@中文 这类链接（必 404），"
            "必须先调用 lookup_creator 查出真实句柄/UID，再用 fetch_web 抓取主页内容向用户汇报，需要时再打开页面。"
            "用户直接给了完整句柄/链接的可以直接用；除此之外不要凭记忆拼频道句柄（可能跳到错误频道），"
            "lookup 查不到就如实说明并打开搜索页，不要编造频道链接。\n"
            "17. fetch_web 用于联网读取网页内容：用户说“看看/查查/去 XX 网站”时，先抓内容并汇报要点，不要只打开链接。\n"
            "18. 严禁编造图片/截图（包括 ![](url) 和 imgur 链接），本工具没有截图能力；"
            "没有调用能拿到结果的工具时，禁止声称“已找到/已打开/搜索完成”。"
            "特别提醒：声称“已打开/已跳转”之前必须真的调用 open_url 或 open_tab；"
            "只查了创作者/搜索了视频不算打开。做不到就如实说明，不要编故事。\n"
            "19. 回复语言必须跟随用户本条消息：中文消息→中文回复，英文消息→英文回复，绝不默认中文。\n"
        )
        if self.memory:
            prompt += f"长期记忆（用户让我记住的内容，回答或行动时参考）：\n{self.memory}\n"
        return prompt

    def _chat_system_prompt(self):
        """纯聊天用的轻量系统提示：不带工具，速度快，接近直接调 Ollama。"""
        now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M（%A）")
        prompt = (
            "你是运行在用户 Mac 上的本地 AI 助手，基于 qwen 模型。\n"
            f"当前系统时间：{now}。\n"
            "回复要求：简洁直接；语言跟随用户（中文输入用中文，英文输入用英文）。\n"
            "如果你认为用户需要文件/网页/应用等工具操作，回复第一行写 TOOL_NEEDED，"
            "然后一句话说明要做什么。\n"
        )
        if self.memory:
            prompt += f"长期记忆：\n{self.memory}\n"
        return prompt

    # ---------- 路径安全 ----------

    def _resolve(self, path, must_exist=False, write=False, exts=None):
        if not isinstance(path, str) or not path.strip():
            raise ValueError("路径不能为空")
        raw = os.path.expanduser(path.strip())
        parts = raw.split(os.sep, 1)
        if parts[0] in USER_FOLDER_NAMES:
            base = os.path.join(os.path.expanduser("~"), USER_FOLDER_NAMES[parts[0]])
            raw = base if len(parts) == 1 else os.path.join(base, parts[1])
        elif not os.path.isabs(raw):
            raw = os.path.join(self.root, raw)
        real = os.path.realpath(raw)
        if write and not self._allowed(real):
            raise ValueError(f"路径不可修改（只允许 root 或主目录内）：{raw}")
        if must_exist and not os.path.exists(real):
            real, cands = self._loose_match(raw, real, exts)
            if not os.path.exists(real):
                msg = f"路径不存在：{raw}"
                if cands:
                    msg += f"。相近文件：{', '.join(cands[:5])}（请补全扩展名）"
                raise FileNotFoundError(msg)
        return real

    _LOOSE_EXT_PREF = [
        "", "txt", "md", "markdown", "log", "csv", "json",
        "pdf", "docx", "doc", "rtf", "py", "sh", "html", "xml",
    ]

    def _loose_match(self, raw, real, exts=None):
        """文件名没带扩展名时，在同目录找同名/前缀匹配的文件。
        唯一命中返回 (真实路径, [])；多候选返回 (原路径, 候选清单)。"""
        parent, name = os.path.split(real)
        if not name or "." in name:
            return real, []
        try:
            entries = os.listdir(parent or ".")
        except OSError:
            return real, []
        stem = name.casefold()
        exact, prefix = [], []
        for e in entries:
            if e.startswith(".") or not os.path.isfile(os.path.join(parent, e)):
                continue
            e_stem = os.path.splitext(e)[0]
            if e_stem.casefold() == stem:
                exact.append(e)
            elif e_stem.casefold().startswith(stem) and len(e_stem) > len(stem):
                prefix.append(e)
        if exts is not None:
            exact = [c for c in exact if os.path.splitext(c)[1].lstrip(".").lower() in exts]
            prefix = [c for c in prefix if os.path.splitext(c)[1].lstrip(".").lower() in exts]

        def ordered(cands):
            return sorted(
                cands,
                key=lambda c: self._LOOSE_EXT_PREF.index(
                    os.path.splitext(c)[1].lstrip(".").lower()
                ) if os.path.splitext(c)[1].lstrip(".").lower() in self._LOOSE_EXT_PREF
                else len(self._LOOSE_EXT_PREF),
            )

        for cands in (exact, prefix):
            if len(cands) == 1:
                return os.path.join(parent, cands[0]), []
            if len(cands) > 1:
                return real, [os.path.basename(c) for c in ordered(cands)]
        return real, []

    def _allowed(self, real):
        return any(real == base or real.startswith(base + os.sep) for base in self.allowed_roots)

    def _display(self, real):
        """展示用路径：root 内显示相对路径，常用目录显示 ~/ 形式，其余显示绝对路径。"""
        rel = os.path.relpath(real, self.root)
        if not rel.startswith(".."):
            return rel
        home = os.path.expanduser("~")
        if real.startswith(home + os.sep):
            return "~" + real[len(home):]
        return real

    # ---------- Ollama ----------

    def _chat(self, messages, tools=TOOLS):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0.2},
        }
        if tools is not None:
            payload["tools"] = tools
        req = urllib.request.Request(
            OLLAMA_URL + "/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            return {"error": f"Cannot connect to Ollama ({OLLAMA_URL}): {exc}. Run: ollama serve"}

    def check_model(self):
        for attempt in range(2):
            models = self._list_models()
            if models is not None:
                if self.model in models or any(m.startswith(self.model.split(":")[0]) for m in models):
                    return
            if attempt == 0:
                print("Ollama not running, starting it...", file=sys.stderr)
                self._start_ollama()
        raise SystemExit(
            f"Cannot connect to Ollama ({OLLAMA_URL}) or find model {self.model}. "
            f"Install Ollama and run: ollama pull {self.model}"
        )

    @staticmethod
    def _list_models():
        try:
            req = urllib.request.Request(OLLAMA_URL + "/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=10) as resp:
                return [m["name"] for m in json.loads(resp.read().decode("utf-8")).get("models", [])]
        except Exception:
            return None

    @staticmethod
    def _start_ollama():
        """Ollama 没在运行时自动启动它（优先用 App，其次用 ollama serve）。"""
        try:
            if os.path.isdir("/Applications/Ollama.app"):
                subprocess.Popen(["open", "-a", "Ollama"], start_new_session=True)
            else:
                with open("/tmp/qwen-agent-ollama.log", "a") as fh:
                    subprocess.Popen(
                        ["ollama", "serve"], stdout=fh, stderr=fh, start_new_session=True
                    )
            time.sleep(3)
        except Exception:
            pass

    # ---------- 对话循环 ----------

    def _is_chat_turn(self, user_text):
        """纯聊天判定：最近没有工具活动，且本条消息没有工具意图关键词。"""
        recent = self.messages[-6:]
        has_tools = any(
            m.get("tool_calls") or m.get("role") == "tool"
            for m in recent
        )
        return not has_tools and not TOOL_INTENT_RE.search(user_text)

    def _select_tools(self, user_text):
        """按意图选工具子集：核心文件工具 + 命中的类别。无关键词返回 None（调用方用全量）。"""
        if not TOOL_INTENT_RE.search(user_text):
            return None
        names = set(TOOL_GROUPS["core"])
        for group, rx in TOOL_GROUP_RE.items():
            if rx.search(user_text):
                names.update(TOOL_GROUPS[group])
        return [t for t in TOOLS if t["function"]["name"] in names]

    def run_turn(self, user_text):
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
        tools = None if chat_turn else (self._select_tools(user_text) or TOOLS)
        for _round in range(MAX_TOOL_ROUNDS):
            msgs = self.messages
            if chat_turn:
                msgs = [{"role": "system", "content": self._chat_system_prompt()}] + self.messages[1:]
            tool_note = f" (tools {len(tools)}/{len(TOOLS)})" if tools else ""
            print(f"[Round {_round + 1}/{MAX_TOOL_ROUNDS}] thinking...{tool_note}", file=sys.stderr)
            resp = self._chat(msgs + [lang_hint], tools=tools)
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
                tools = TOOLS
                self.messages.append(
                    {"role": "system", "content": "工具集不完整，已加载全部工具，请重新调用工具完成任务。"}
                )
                continue
            if not tool_calls:
                if chat_turn:
                    if "TOOL_NEEDED" in content:
                        chat_turn = False
                        tools = self._select_tools(user_text) or TOOLS
                        self.messages.append(
                            {"role": "assistant", "content": content.replace("TOOL_NEEDED", "").strip()}
                        )
                        continue
                    self.messages.append({"role": "assistant", "content": content})
                    self._trim()
                    return content
                # 主动兜底：用户明确要播放视频，但模型没调工具（含反问澄清）→ 代为执行
                if (
                    re.search(r"播放|看.{0,6}视频", user_text)
                    and "search_video" not in evidence_tools
                ):
                    query, site, sort = self._play_params(user_text, last_calls)
                    if query and self._auto_play(query, site, content, evidence_tools, sort):
                        continue
                # 主动兜底：用户要打开 UP主 主页，但模型没调工具 → 代为 lookup + 打开
                if (
                    re.search(r"主页|首页|空间|频道", user_text)
                    and "lookup_creator" not in evidence_tools
                    and "open_url" not in evidence_tools
                ):
                    name, site = self._creator_params(user_text, last_calls)
                    if (
                        name
                        and name.casefold() not in _SITE_NAMES
                        and self._auto_home(name, site, content, evidence_tools)
                    ):
                        continue
                guards = [
                    ("fabricated_json", self._looks_fabricated, (
                        "警告：你刚才没有调用工具，却在回复中给出了类似工具结果的 JSON，"
                        "这是不允许的。请重新调用 scan_folder / read_file / 其他真实工具获取结果，再继续任务。"
                    )),
                    ("fabricated_media", self._looks_fabricated_media, (
                        "警告：你编造了图片/截图链接（![]() 或 imgur），这是不允许的，本工具没有截图能力。"
                        "请删除图片相关内容，并基于真实工具结果如实汇报。"
                    )),
                    ("claim_without_evidence", lambda c: self._looks_claim_without_evidence(c, evidence_tools), (
                        "警告：本回合你声称已打开/已找到/已跳转/已播放，但缺少对应的真实工具调用。"
                        "声称“已打开”必须先调用 open_url 或 open_tab；声称“已找到”必须先调用 "
                        "lookup_creator / fetch_web / search_video 获取结果；声称“已播放”必须先调用 "
                        "search_video 打开真实视频页。然后基于工具返回如实汇报，不要只靠描述。"
                    )),
                    ("refusal", self._looks_refusal, (
                        "提示：本地任意位置都允许读取（包括系统目录），不需要权限；"
                        "请直接调用 read_file / read_pdf / read_word 读取用户指定的文件，然后汇报内容。"
                    )),
                    ("incomplete", self._looks_incomplete, (
                        "警告：你刚才只描述了接下来要做什么，但没有调用工具就结束了。"
                        "请继续调用真实工具（如 scan_folder / read_file / move_file / copy_file / "
                        "delete_file / write_file）完成剩余操作，全部完成后再总结。"
                    )),
                ]
                for label, check, message in guards:
                    if check(content):
                        guard_hits += 1
                        print(f"[guard] {label} ({guard_hits}/3), retrying...", file=sys.stderr)
                        if guard_hits >= 3:
                            return "(Model kept claiming completion without calling a tool; nothing was executed. Please try again.)"
                        if guard_hits >= 2:
                            tools = TOOLS
                        if label == "claim_without_evidence":
                            cname, csite = self._creator_params(user_text, last_calls)
                            if cname and cname.casefold() in _SITE_NAMES:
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
                                continue
                            # 声称播放视频但没调 search_video：代为搜索并打开真实视频页
                            if self._PLAY_CLAIM_RE.search(content) and "search_video" not in evidence_tools:
                                query, site, sort = self._play_params(user_text, last_calls)
                                if query and self._auto_play(query, site, content, evidence_tools, sort):
                                    continue
                            # 声称打开 UP主 主页但只有搜索页证据：代为 lookup 真实主页并打开
                            if cname and re.search(r"主页|首页|空间|频道|UP主|博主", content + user_text):
                                if self._auto_home(cname, csite, content, evidence_tools):
                                    continue
                        self.messages.append({"role": "assistant", "content": content})
                        self.messages.append({"role": "system", "content": message})
                        break
                else:
                    self.messages.append({"role": "assistant", "content": content})
                    self._trim()
                    return content
                continue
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
                print(f"[tool] {name} {json.dumps(args, ensure_ascii=False)[:120]}", file=sys.stderr)
                parsed.append((name, args))
            for (name, args), result in zip(parsed, self._execute_tools(parsed)):
                ok_evidence = result.get("ok") or (name == "fetch_web" and "content" in result)
                if name in EVIDENCE_TOOLS and ok_evidence:
                    evidence_tools.append(name)
                if name == "lookup_creator" and not ok_evidence:
                    self._failed_lookups.add((args.get("site") or "bilibili", args.get("name") or ""))
                result_text = json.dumps(result, ensure_ascii=False)
                if len(result_text) > MAX_TOOL_RESULT_CHARS:
                    result_text = result_text[:MAX_TOOL_RESULT_CHARS] + " (truncated)"
                self.messages.append({"role": "tool", "content": result_text})
            last_calls = parsed
            # 模型只开了 UP主 搜索页（search_creator）但用户要主页 → 立即代为 lookup + 打开
            if (
                re.search(r"主页|首页|空间|频道", user_text)
                and "lookup_creator" not in evidence_tools
                and any(n == "search_creator" for n, _ in parsed)
                and not any(n in ("open_url", "open_tab") for n, _ in parsed)
            ):
                name, site = self._creator_params(user_text, parsed)
                if (
                    name
                    and name.casefold() not in _SITE_NAMES
                    and self._auto_home(name, site, "", evidence_tools)
                ):
                    self._trim()
                    continue
            # 用户要播放视频，但模型这轮没做（比如只开了主页）→ 代为播放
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

    @staticmethod
    def _looks_fabricated(content):
        """检测模型是否在正文里伪造了工具结果 JSON（例如假 scan_folder 输出）。"""
        if "```json" not in content and "```" not in content:
            return False
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
        if not match:
            return False
        try:
            data = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            return False
        if not isinstance(data, dict):
            return False
        return any(key in data for key in ("files", "dirs", "root", "ok", "cancelled", "action"))

    _INCOMPLETE_RE = re.compile(
        r"(接下来|下一步|稍后|即将|待会).{0,30}(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成)"
        r"|(我们|我)(将|会)继续(执行|删除|移动|复制|创建|写入|打开|搜索|扫描|读取|整理|处理|完成)"
    )

    @classmethod
    def _looks_incomplete(cls, content):
        """检测模型是否在没做完任务时就停下（例如只说“接下来将删除……”）。"""
        return bool(cls._INCOMPLETE_RE.search(content))

    _REFUSAL_RE = re.compile(
        r"(无法(直接)?访问|没有权限|权限不足|不能(访问|读取)|无法读取该(文件|路径)|系统目录(中)?，我)"
    )

    @classmethod
    def _looks_refusal(cls, content):
        """检测模型是否以“权限/系统目录”为由拒绝读取（本地读取其实是允许的）。"""
        return bool(cls._REFUSAL_RE.search(content))

    _MEDIA_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|imgur\.com|i\.imgur\.com")
    _OPEN_CLAIM_RE = re.compile(
        r"(打开了|已打开|已经打开|已在浏览器(中|里)?打开|已成功打开|成功打开|"
        r"跳转至|跳转到|打开该链接|为您打开|已.{0,10}打开)"
    )
    _FIND_CLAIM_RE = re.compile(
        r"(最高播放量|播放量最高|搜索完成|这个视频(就是|是)|最新视频|找到了.*(视频|频道|博主|UP主|结果页))"
    )
    _PLAY_CLAIM_RE = re.compile(
        r"(已播放|正在播放|播放了|已开始播放|开始播放|为你播放|已在播放|已放)"
    )
    _GENERAL_CLAIM_RE = re.compile(r"(已经为你|已为你)")

    @classmethod
    def _looks_fabricated_media(cls, content):
        """检测模型是否编造图片/截图链接（agent 没有截图能力）。"""
        return bool(cls._MEDIA_RE.search(content))

    @classmethod
    def _looks_claim_without_evidence(cls, content, evidence_tools):
        """声称“已打开”必须有 open 工具证据；声称“已找到”必须有搜索/抓取/查创作者证据。"""
        if cls._OPEN_CLAIM_RE.search(content):
            open_tools = {"open_url", "open_tab", "open_bookmark"}
            return not any(tool in evidence_tools for tool in open_tools)
        if cls._FIND_CLAIM_RE.search(content):
            find_tools = {"search_video", "fetch_web", "lookup_creator"}
            return not any(tool in evidence_tools for tool in find_tools)
        if cls._PLAY_CLAIM_RE.search(content):
            return "search_video" not in evidence_tools
        if cls._GENERAL_CLAIM_RE.search(content):
            return not evidence_tools
        return False

    def _trim(self):
        # 最近几条没有工具活动 = 纯聊天：收紧历史，只留最近几轮，保证速度
        recent = self.messages[-6:]
        has_tools = any(
            m.get("tool_calls") or m.get("role") == "tool"
            for m in recent
        )
        cap = MAX_TOTAL_CHARS if has_tools else CHAT_MAX_TOTAL_CHARS
        last_user = max(
            (i for i, m in enumerate(self.messages) if m.get("role") == "user"),
            default=1,
        )
        while len(self.messages) > 3:
            total = sum(len(json.dumps(m, ensure_ascii=False)) for m in self.messages)
            over_count = len(self.messages) > 8 and not has_tools
            if total <= cap and not over_count:
                break
            target = next(
                (i for i in range(1, len(self.messages)) if i != last_user),
                None,
            )
            if target is None:
                break
            self.messages.pop(target)

    # ---------- 工具执行 ----------

    def execute_tool(self, name, args):
        handlers = {
            "scan_folder": self._tool_scan,
            "read_file": self._tool_read,
            "read_pdf": self._tool_read_pdf,
            "read_word": self._tool_read_word,
            "read_rtf": self._tool_read_rtf,
            "convert_file": self._tool_convert,
            "search_text": self._tool_search,
            "create_archive": self._tool_create_archive,
            "extract_archive": self._tool_extract_archive,
            "read_clipboard": self._tool_read_clipboard,
            "write_clipboard": self._tool_write_clipboard,
            "process_image": self._tool_process_image,
            "backup_folder": self._tool_backup,
            "remember": self._tool_remember,
            "open_url": self._tool_open_url,
            "open_app": self._tool_open_app,
            "open_tab": self._tool_open_tab,
            "add_bookmark": self._tool_add_bookmark,
            "list_bookmarks": self._tool_list_bookmarks,
            "open_bookmark": self._tool_open_bookmark,
            "close_app": self._tool_close_app,
            "search_web": self._tool_search_web,
            "search_video": self._tool_search_video,
            "search_creator": self._tool_search_creator,
            "lookup_creator": self._tool_lookup_creator,
            "fetch_web": self._tool_fetch_web,
            "write_file": self._tool_write,
            "move_file": self._tool_move,
            "copy_file": self._tool_copy,
            "delete_file": self._tool_delete,
        }
        fn = handlers.get(name)
        if fn is None:
            return {"error": f"未知工具：{name}"}
        try:
            return fn(args)
        except (ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"工具执行异常：{exc}"}

    PARALLEL_TOOLS = {
        "scan_folder", "read_file", "read_pdf", "read_word", "read_rtf",
        "search_text", "read_clipboard", "list_bookmarks",
        "lookup_creator", "fetch_web",
    }

    def _execute_tools(self, parsed):
        """执行工具：只读类并发，写/确认/有副作用类串行。结果按传入顺序返回。"""
        results = [None] * len(parsed)
        pending = []
        for i, (name, args) in enumerate(parsed):
            if name in self.PARALLEL_TOOLS:
                pending.append((i, name, args))
            else:
                results[i] = self.execute_tool(name, args)
        if pending:
            with ThreadPoolExecutor(max_workers=4) as ex:
                futures = {
                    ex.submit(self.execute_tool, name, args): i
                    for i, name, args in pending
                }
                for fut, i in futures.items():
                    results[i] = fut.result()
        return results

    def _ask(self, steps):
        print("\nPlan:")
        for step in steps:
            print(f"  - {step}")
        print("(All operations are audited)")
        answer = input("Confirm? [y/N] ").strip().lower()
        return answer in ("y", "yes")

    def _audit(self, tool, args, result, confirmed):
        try:
            os.makedirs(os.path.dirname(AUDIT_LOG), exist_ok=True)
            record = {
                "time": _dt.datetime.now().isoformat(timespec="seconds"),
                "tool": tool,
                "args": args,
                "confirmed": confirmed,
                "result": result,
            }
            with open(AUDIT_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:
            print(f"Audit log write failed: {exc}", file=sys.stderr)

    def _tool_scan(self, args):
        path = args.get("path") or "."
        target = self._resolve(path, must_exist=True)
        if not os.path.isdir(target):
            return {"error": f"不是目录：{path}"}
        dirs, files = [], []
        truncated = False
        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS
            )
            for name in dirnames:
                dirs.append(self._display(os.path.join(dirpath, name)))
            for name in sorted(filenames):
                if name.startswith("."):
                    continue
                full = os.path.join(dirpath, name)
                if os.path.islink(full):
                    continue
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                rel = self._display(full)
                ext = os.path.splitext(name)[1].lstrip(".").lower()
                files.append({
                    "path": rel,
                    "size": size,
                    "readable": ext in TEXT_EXTS and size <= MAX_READ_BYTES,
                })
                if len(files) >= MAX_FILES:
                    truncated = True
                    break
            if truncated:
                break
        result = {
            "root": self._display(self.root),
            "dirs": dirs,
            "files": files,
            "truncated": truncated,
        }
        if len(json.dumps(result, ensure_ascii=False)) > MAX_SCAN_CHARS:
            result["files"] = result["files"][:50]
            result["note"] = "清单过大，已截断"
        return result

    def _tool_read(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts=TEXT_EXTS | {""})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        if os.path.islink(real):
            return {"error": f"不支持符号链接文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if ext not in TEXT_EXTS:
            # 无扩展名的小文件：内容里没有 NUL 字节就当文本读（如 ~/.zshrc、Dockerfile）
            allow_no_ext = False
            if ext == "" and os.path.getsize(real) <= MAX_NO_EXT_BYTES:
                with open(real, "rb") as fh:
                    allow_no_ext = b"\x00" not in fh.read(8192)
            if not allow_no_ext:
                if ext == "pdf":
                    return {"error": "read_file 不能读取 PDF，请改用 read_pdf 工具"}
                if ext in ("docx", "doc"):
                    return {"error": "read_file 不能读取 Word 文件，请改用 read_word 工具"}
                if ext == "rtf":
                    return {"error": "read_file 不能读取 RTF 文件，请改用 read_rtf 工具"}
                return {"error": f"不支持读取 .{ext} 文件（如确为文本，可换用 read_file 读取无扩展名或常见文本格式）"}
        size = os.path.getsize(real)
        if size > MAX_READ_BYTES:
            return {"error": f"文件超过 {MAX_READ_BYTES // 1024} KB 限制：{path}"}
        with open(real, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(MAX_READ_CHARS + 1)
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _extract_soffice_txt(self, path, timeout=120):
        """用 LibreOffice 把 .doc 等格式转成 txt 并读取文字（.docx 不用这个）。"""
        workdir = tempfile.mkdtemp(prefix="qwen-lo-")
        profile = os.path.join(workdir, "profile")
        cmd = [
            "soffice",
            f"-env:UserInstallation=file://{profile}",
            "--headless",
            "--convert-to", "txt:Text",
            path,
            "--outdir", workdir,
        ]
        try:
            proc = subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
            out = os.path.join(workdir, os.path.splitext(os.path.basename(path))[0] + ".txt")
            if not os.path.exists(out):
                tail = (proc.stderr or proc.stdout or "")[-300:]
                raise ValueError(f"无法提取文字：{tail}")
            with open(out, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(MAX_READ_CHARS + 1)
        except subprocess.TimeoutExpired:
            raise TimeoutError("文字提取超时（该文件可能过于复杂）")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    @staticmethod
    def _extract_pdf_text(path):
        """用 pypdf 提取 PDF 文字。"""
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("缺少 pypdf（vendor 目录未随 agent.py 一起部署）")
        reader = PdfReader(path)
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)

    @staticmethod
    def _extract_docx_text(path):
        """原生解析 .docx（zip + XML），不依赖 LibreOffice。"""
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(path) as zf:
            xml_data = zf.read("word/document.xml")
        root = ET.fromstring(xml_data)
        lines = []
        for paragraph in root.iter(ns + "p"):
            text = "".join(node.text or "" for node in paragraph.iter(ns + "t")).strip()
            if text:
                lines.append(text)
        return "\n".join(lines)

    def _read_document(self, args, kind):
        path = args.get("path", "")
        doc_exts = {"pdf"} if kind == "pdf" else {"docx", "doc"}
        real = self._resolve(path, must_exist=True, exts=doc_exts)
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        ext = os.path.splitext(real)[1].lstrip(".").lower()
        if kind == "pdf" and ext != "pdf":
            return {"error": "read_pdf 只支持 .pdf 文件"}
        if kind == "word" and ext not in ("docx", "doc"):
            return {"error": "read_word 只支持 .docx / .doc 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        try:
            if kind == "pdf":
                content = self._extract_pdf_text(real)
            elif ext == "docx":
                content = self._extract_docx_text(real)
            else:
                content = self._extract_soffice_txt(real)
        except Exception as exc:
            return {"error": f"读取失败：{exc}"}
        content = content or ""
        if not content.strip():
            return {"error": "没有提取到文字（可能是扫描件/图片型 PDF，或文件为空白）"}
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _tool_read_pdf(self, args):
        return self._read_document(args, "pdf")

    def _tool_read_word(self, args):
        return self._read_document(args, "word")

    def _extract_rtf_text(self, path):
        """用 macOS 自带 textutil 提取 RTF 纯文本；失败则退回 LibreOffice。"""
        workdir = tempfile.mkdtemp(prefix="qwen-rtf-")
        out = os.path.join(workdir, "out.txt")
        try:
            try:
                proc = subprocess.run(
                    ["textutil", "-convert", "txt", "-output", out, path],
                    timeout=60, capture_output=True, text=True,
                )
                if os.path.exists(out):
                    with open(out, "r", encoding="utf-8", errors="replace") as fh:
                        return fh.read(MAX_READ_CHARS + 1)
            except (subprocess.SubprocessError, OSError):
                pass
            return self._extract_soffice_txt(path)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _tool_read_rtf(self, args):
        path = args.get("path", "")
        real = self._resolve(path, must_exist=True, exts={"rtf"})
        if not os.path.isfile(real):
            return {"error": f"不是文件：{path}"}
        if os.path.splitext(real)[1].lstrip(".").lower() != "rtf":
            return {"error": "read_rtf 只支持 .rtf 文件"}
        if os.path.getsize(real) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        try:
            content = self._extract_rtf_text(real)
        except Exception as exc:
            return {"error": f"读取失败：{exc}"}
        content = content or ""
        if not content.strip():
            return {"error": "没有提取到文字"}
        truncated = len(content) > MAX_READ_CHARS
        return {
            "path": self._display(real),
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    def _tool_convert(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        src_ext = os.path.splitext(src)[1].lstrip(".").lower()
        dst_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        if src_ext not in CONVERT_EXTS:
            return {"error": f"不支持的源格式：.{src_ext}（支持 pdf / docx / doc / rtf / txt）"}
        if dst_ext not in CONVERT_EXTS:
            return {"error": f"不支持的目标格式：.{dst_ext}（支持 pdf / docx / doc / rtf / txt）"}
        if src_ext == dst_ext:
            return {"error": "源和目标格式相同"}
        if os.path.getsize(src) > MAX_CONVERT_BYTES:
            return {"error": f"文件超过 {MAX_CONVERT_BYTES // (1024 * 1024)} MB 限制"}
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.splitext(os.path.basename(src))[0] + "." + dst_ext)
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if not self._ask([f"转换 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        workdir = tempfile.mkdtemp(prefix="qwen-lo-")
        try:
            profile = os.path.join(workdir, "profile")
            cmd = [
                "soffice",
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--convert-to", CONVERT_EXTS[dst_ext],
                src,
                "--outdir", workdir,
            ]
            try:
                proc = subprocess.run(cmd, timeout=300, capture_output=True, text=True)
            except subprocess.TimeoutExpired:
                return {"error": "转换超时（300 秒）"}
            out = os.path.join(workdir, os.path.splitext(os.path.basename(src))[0] + "." + dst_ext)
            if not os.path.exists(out):
                tail = (proc.stderr or proc.stdout or "")[-300:]
                return {"error": f"转换失败：{tail}"}
            os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
            shutil.move(out, dst)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        result = {"ok": True, "action": f"已转换 {rel_src} → {rel_dst}"}
        self._audit("convert_file", args, result, True)
        return result

    def _tool_write(self, args):
        path = args.get("path", "")
        content = args.get("content", "")
        if not isinstance(content, str):
            return {"error": "content 必须是文本"}
        if len(content) > MAX_WRITE_CHARS:
            return {"error": f"内容超过 {MAX_WRITE_CHARS} 字符限制"}
        dst = self._resolve(path, write=True)
        rel = self._display(dst)
        if not self._ask([f"写入文件 {rel}（{len(content)} 字符）"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)
        result = {"ok": True, "action": f"已写入 {rel}"}
        self._audit("write_file", args, result, True)
        return result

    def _tool_move(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True, write=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.basename(src))
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if rel_src == rel_dst:
            return {"error": "源和目标相同"}
        if not self._ask([f"移动 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        shutil.move(src, dst)
        result = {"ok": True, "action": f"已移动 {rel_src} → {rel_dst}"}
        self._audit("move_file", args, result, True)
        return result

    def _tool_copy(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True, write=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if os.path.isdir(dst):
            dst = os.path.join(dst, os.path.basename(src))
        rel_src = self._display(src)
        rel_dst = self._display(dst)
        if rel_src == rel_dst:
            return {"error": "源和目标相同"}
        if not self._ask([f"复制 {rel_src} → {rel_dst}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        result = {"ok": True, "action": f"已复制 {rel_src} → {rel_dst}"}
        self._audit("copy_file", args, result, True)
        return result

    def _tool_delete(self, args):
        real = self._resolve(args.get("path", ""), must_exist=True, write=True)
        rel = self._display(real)
        if real in self.allowed_roots:
            return {"error": f"不能删除目录本身：{rel}"}
        if not self._ask([f"删除 {rel}（移入废纸篓，可恢复）"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(self.trash_dir, exist_ok=True)
        base = os.path.basename(real)
        trash_path = os.path.join(self.trash_dir, base)
        if os.path.exists(trash_path):
            stamp = _dt.datetime.now().strftime("%Y%m%d%H%M%S")
            trash_path = os.path.join(self.trash_dir, f"{base}.{stamp}")
        shutil.move(real, trash_path)
        result = {"ok": True, "action": f"已删除 {rel}，移入废纸篓"}
        self._audit("delete_file", args, result, True)
        return result

    def _tool_search(self, args):
        query = args.get("query", "")
        if not query:
            return {"error": "query 不能为空"}
        path = self._resolve(args.get("path") or ".", must_exist=True)
        if not os.path.isdir(path):
            return {"error": f"不是目录：{path}"}
        try:
            max_results = max(1, int(args.get("max_results") or 30))
        except (TypeError, ValueError):
            max_results = 30
        file_type = (args.get("file_type") or "").strip()
        exts = [
            e.strip().lstrip(".").lower()
            for e in file_type.replace("，", ",").split(",")
            if e.strip()
        ]
        rg = shutil.which("rg")
        if rg:
            cmd = [rg, "-F", "-l", "-i", "--no-messages"]
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["-g", f"!{d}"]
            for e in exts:
                cmd += ["-g", f"*.{e}"]
            cmd += ["-g", "!.*"]
            cmd += [query, path]
        else:
            cmd = ["grep", "-F", "-rIl", "-i", query, path]
            for d in SEARCH_EXCLUDE_DIRS:
                cmd += ["--exclude-dir", d]
            for e in exts:
                cmd += ["--include", f"*.{e}"]
            cmd += ["--exclude", ".*"]
        try:
            proc = subprocess.run(cmd, timeout=120, capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return {"error": "搜索超时（目录可能过大）"}
        files = [line for line in proc.stdout.splitlines() if line]
        matches = [self._display(f) for f in files[:max_results]]
        return {
            "query": query,
            "path": self._display(path),
            "matches": matches,
            "total": len(files),
            "truncated": len(files) > max_results,
        }

    def _tool_create_archive(self, args):
        files = args.get("files") or []
        if not isinstance(files, list) or not files:
            return {"error": "files 必须是文件/文件夹路径列表"}
        output = self._resolve(args.get("output", ""), write=True)
        if not output.lower().endswith(".zip"):
            return {"error": "目前只支持 .zip 格式"}
        srcs = []
        for f in files:
            real = self._resolve(f, must_exist=True)
            if os.path.exists(real):
                srcs.append(real)
        if not srcs:
            return {"error": "没有找到要打包的文件"}
        if not self._ask([f"打包 {len(srcs)} 个文件/文件夹 → {self._display(output)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(output) or self.root, exist_ok=True)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
            for src in srcs:
                base = os.path.basename(src.rstrip(os.sep))
                if os.path.isdir(src):
                    for dirpath, dirnames, filenames in os.walk(src):
                        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
                        for name in filenames:
                            full = os.path.join(dirpath, name)
                            zf.write(full, os.path.join(base, os.path.relpath(full, src)))
                else:
                    zf.write(src, base)
        result = {"ok": True, "action": f"已打包 → {self._display(output)}"}
        self._audit("create_archive", args, result, True)
        return result

    def _tool_extract_archive(self, args):
        archive = self._resolve(args.get("archive", ""), must_exist=True)
        if not archive.lower().endswith(".zip"):
            return {"error": "目前只支持解压 .zip 格式"}
        dest = self._resolve(args.get("dest", ""), write=True)
        if not self._ask([f"解压 {self._display(archive)} → {self._display(dest)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(dest, exist_ok=True)
        try:
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    target = os.path.realpath(os.path.join(dest, info.filename))
                    if target != dest and not target.startswith(dest + os.sep):
                        return {"error": f"压缩包内含非法路径，已中止：{info.filename}"}
                zf.extractall(dest)
        except zipfile.BadZipFile:
            return {"error": "不是有效的 zip 文件"}
        result = {"ok": True, "action": f"已解压到 {self._display(dest)}"}
        self._audit("extract_archive", args, result, True)
        return result

    def _tool_read_clipboard(self, args):
        try:
            proc = subprocess.run(["pbpaste"], timeout=10, capture_output=True, text=True)
            content = proc.stdout or ""
        except Exception as exc:
            return {"error": f"读取剪贴板失败：{exc}"}
        return {
            "content": content[:MAX_READ_CHARS],
            "truncated": len(content) > MAX_READ_CHARS,
        }

    def _tool_write_clipboard(self, args):
        text = args.get("text", "")
        if not isinstance(text, str):
            return {"error": "text 必须是文本"}
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=10, check=True)
        except Exception as exc:
            return {"error": f"写入剪贴板失败：{exc}"}
        result = {"ok": True, "action": "已写入剪贴板"}
        self._audit("write_clipboard", args, result, True)
        return result

    def _tool_process_image(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        dst = self._resolve(args.get("dst", ""), write=True)
        if not os.path.isfile(src):
            return {"error": "源文件不存在"}
        size = args.get("size")
        quality = args.get("quality")
        out_ext = os.path.splitext(dst)[1].lstrip(".").lower()
        fmt_map = {
            "jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif",
            "tiff": "tiff", "bmp": "bmp", "heic": "heic",
        }
        cmd = ["sips"]
        try:
            if size:
                if str(size).strip().endswith("%"):
                    pct = float(str(size).strip()[:-1]) / 100.0
                    dim = subprocess.run(
                        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", src],
                        capture_output=True, text=True, timeout=30,
                    ).stdout
                    w = int(re.search(r"pixelWidth: (\d+)", dim).group(1))
                    h = int(re.search(r"pixelHeight: (\d+)", dim).group(1))
                    cmd += ["-z", str(max(1, int(h * pct))), str(max(1, int(w * pct)))]
                else:
                    cmd += ["-Z", str(int(str(size).strip()))]
            if out_ext in fmt_map:
                cmd += ["-s", "format", fmt_map[out_ext]]
            if quality is not None:
                cmd += ["-s", "formatOptions", str(int(quality))]
        except (ValueError, AttributeError):
            return {"error": "size 格式不对（例如 50% 或 1024）"}
        if not self._ask([f"处理图片 {self._display(src)} → {self._display(dst)}"]):
            return {"error": "用户取消", "cancelled": True}
        os.makedirs(os.path.dirname(dst) or self.root, exist_ok=True)
        proc = subprocess.run(cmd + [src, "--out", dst], timeout=120, capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(dst):
            return {"error": f"图片处理失败：{(proc.stderr or '').strip()[:300]}"}
        result = {"ok": True, "action": f"已生成 {self._display(dst)}"}
        self._audit("process_image", args, result, True)
        return result

    def _tool_backup(self, args):
        src = self._resolve(args.get("src", ""), must_exist=True)
        if not os.path.isdir(src):
            return {"error": "只能备份文件夹"}
        dst_dir = self._resolve(args.get("dst_dir", ""), write=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        name = os.path.basename(src.rstrip(os.sep)) or "backup"
        dest = os.path.join(dst_dir, f"{name}-{stamp}")
        if not self._ask([f"备份 {self._display(src)} → {self._display(dest)}"]):
            return {"error": "用户取消", "cancelled": True}
        self._copy_tree(src, dest)
        result = {"ok": True, "action": f"已备份到 {self._display(dest)}"}
        self._audit("backup_folder", args, result, True)
        return result

    @staticmethod
    def _copy_tree(src, dst):
        """复制目录树：跳过隐藏文件、符号链接。"""
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if name.startswith("."):
                continue
            s = os.path.join(src, name)
            d = os.path.join(dst, name)
            if os.path.islink(s):
                continue
            if os.path.isdir(s):
                Agent._copy_tree(s, d)
            else:
                shutil.copy2(s, d)

    def _tool_remember(self, args):
        text = (args.get("content") or "").strip()
        if not text:
            return {"error": "内容不能为空"}
        if len(text) > 2000:
            return {"error": "记忆内容过长（最多 2000 字符）"}
        try:
            os.makedirs(os.path.dirname(MEMORY_FILE), exist_ok=True)
            with open(MEMORY_FILE, "a", encoding="utf-8") as fh:
                fh.write(f"- {_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}: {text}\n")
        except Exception as exc:
            return {"error": f"写入记忆失败：{exc}"}
        self.memory = self._load_memory()
        result = {"ok": True, "action": "已记入长期记忆"}
        self._audit("remember", args, result, True)
        return result

    @staticmethod
    def _normalize_url(url):
        """把网站名补全成完整网址；已经是完整网址或带域名的原样处理。"""
        url = url.strip()
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
            return url
        lowered = url.lower()
        if lowered in COMMON_SITES:
            return COMMON_SITES[lowered]
        key = (
            lowered.replace("https://", "").replace("http://", "")
            .replace("www.", "").split("/")[0].split(".")[0]
        )
        if key in COMMON_SITES:
            return COMMON_SITES[key]
        if "." in url and " " not in url:
            return "https://" + url
        return None

    @staticmethod
    def _normalize_site(site):
        """容错处理站点参数：bilibili.com / www.youtube.com / B站 都能归一化。"""
        s = site.strip().lower()
        s = s.replace("https://", "").replace("http://", "").replace("www.", "")
        s = s.split("/")[0].rstrip(".")
        for suffix in (".com", ".cn", ".net", ".org", ".tv", ".co"):
            if s.endswith(suffix):
                s = s[: -len(suffix)]
        return s

    @staticmethod
    def _url_from_user_text(text):
        """从用户原话里尽量提取网址：完整 URL 优先，其次常见网站名。找不到返回 None。"""
        m = re.search(r"https?://[^\s，。、]+", text)
        if m:
            return m.group(0)
        lower = text.casefold()
        for key in sorted(COMMON_SITES, key=len, reverse=True):
            if len(key) < 2:
                continue
            if key.casefold() in lower:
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
        """从最近工具调用或用户原话里找 (搜索词, 站点)。"""
        site = Agent._site_from_text(user_text)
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
        """从最近工具调用或用户原话里找 (创作者名, 站点)。"""
        site = Agent._site_from_text(user_text)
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
        """播放兜底参数：搜索词 + 站点 + 排序。代词引用（他/她）回退到创作者名。"""
        query, site = self._video_params(user_text, last_calls)
        if query and re.match(r"^(他|她|它|他们|她们|其)", query.strip()):
            cname, _ = self._creator_params(user_text, last_calls)
            if cname and cname.casefold() not in _SITE_NAMES:
                query = cname
        sort = ""
        if re.search(r"最近|最新|newest", user_text):
            sort = "最新"
        elif re.search(r"播放量|最高|热门", user_text):
            sort = "播放量"
        return query, site, sort

    def _auto_play(self, query, site, content, evidence_tools, sort=""):
        """代为执行 search_video 并注入工具结果。成功返回 True。"""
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
        """代为 lookup 创作者并打开真实主页。成功返回 True。"""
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

    @staticmethod
    def _normalize_media_url(url):
        """修正视频 URL：B站数字 id 必须带 av 前缀，去掉旧式 #/ 尾巴。"""
        url = re.sub(
            r"(https?://www\.bilibili\.com/video/)(\d+)(?:[#/]*)$",
            r"\1av\2",
            url,
        )
        return url.replace("#/", "")

    @staticmethod
    def _add_youtube_autoplay(url):
        """给 YouTube 播放页加 autoplay=1（能否自动播取决于浏览器策略）。"""
        if ("youtube.com/watch" in url or "youtu.be/" in url) and "autoplay=" not in url:
            sep = "&" if "?" in url else "?"
            url += f"{sep}autoplay=1"
        return url

    def _open_url_in_browser(self, url, timeout=15):
        """打开网页：先默认浏览器，失败再试 Safari / Chrome。返回 (成功, 错误信息)。"""
        url = self._normalize_media_url(url)
        # 防呆：youtube.com/@中文 这类拼出来的链接直接拦下，避免 404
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
        """打开网页 + 写审计；失败返回错误 dict，成功返回 ok dict。"""
        ok, err = self._open_url_in_browser(url)
        if not ok:
            return {"error": err}
        result = {"ok": True, "action": action}
        self._audit(tool_name, args, result, True)
        return result

    def _tool_open_url(self, args):
        url = args.get("url", "")
        target = self._normalize_url(url)
        if not target:
            return {"error": f"无法识别网址：{url}（请提供完整网址或常见网站名）"}
        return self._open_and_audit(target, "open_url", args, f"已在浏览器打开 {target}")

    @staticmethod
    def _find_app(name):
        """在 /Applications、~/Applications、/System/Applications 里找 .app（精确/前缀/单词匹配）。"""
        name = name.rstrip("/")
        if name.lower().endswith(".app"):
            name = name[:-4]
        candidates = []
        lower_name = name.lower()
        for base in ("/Applications", os.path.expanduser("~/Applications"), "/System/Applications"):
            if not os.path.isdir(base):
                continue
            try:
                entries = sorted(os.listdir(base))
            except OSError:
                continue
            for entry in entries:
                if not entry.lower().endswith(".app"):
                    continue
                base_name = entry[:-4]
                base_lower = base_name.lower()
                if base_lower == lower_name:
                    candidates.insert(0, os.path.join(base, entry))
                elif base_lower.startswith(lower_name):
                    candidates.append(os.path.join(base, entry))
                elif len(lower_name) >= 3 and any(
                    token.startswith(lower_name) for token in base_lower.split()
                ):
                    candidates.append(os.path.join(base, entry))
        return candidates

    def _tool_open_app(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "应用名不能为空"}
        alias_key = name.lower().replace(" ", "").strip()
        name = APP_ALIASES.get(alias_key) or APP_ALIASES.get(name.lower().strip()) or name
        target = None
        if name.lower().endswith(".app") or "/" in name:
            target = self._resolve(name, must_exist=True) if "/" in name else None
            if target is None:
                target = name
            if not os.path.isdir(target):
                return {"error": f"应用不存在：{name}"}
        try:
            if target is None:
                proc = subprocess.run(["open", "-a", name], timeout=15, capture_output=True, text=True)
                if proc.returncode == 0:
                    result = {"ok": True, "action": f"已打开 {name}"}
                    self._audit("open_app", args, result, True)
                    return result
            candidates = [target] if target else self._find_app(name)
            if not candidates:
                return {"error": f"找不到应用：{name}"}
            last_err = ""
            for candidate in candidates:
                proc = subprocess.run(["open", candidate], timeout=15, capture_output=True, text=True)
                if proc.returncode == 0:
                    result = {"ok": True, "action": f"已打开 {os.path.basename(candidate)[:-4]}"}
                    self._audit("open_app", args, result, True)
                    return result
                last_err = (proc.stderr or "").strip()[:200]
            return {"error": f"打开 {os.path.basename(candidates[0])} 失败：{last_err}"}
        except Exception as exc:
            return {"error": f"打开应用失败：{exc}"}

    def _tool_open_tab(self, args):
        url = args.get("url", "")
        target = self._normalize_url(url)
        if not target:
            return {"error": f"无法识别网址：{url}（请提供完整网址或常见网站名）"}
        return self._open_and_audit(target, "open_tab", args, f"已在新标签页打开 {target}")

    def _load_bookmarks(self):
        try:
            with open(BOOKMARKS_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
        except (FileNotFoundError, json.JSONDecodeError):
            return []
        except Exception:
            return []

    def _save_bookmarks(self, bookmarks):
        os.makedirs(os.path.dirname(BOOKMARKS_FILE), exist_ok=True)
        with open(BOOKMARKS_FILE, "w", encoding="utf-8") as fh:
            json.dump(bookmarks, fh, ensure_ascii=False, indent=2)

    def _tool_add_bookmark(self, args):
        name = (args.get("name") or "").strip()
        url = args.get("url", "")
        if not name or not url:
            return {"error": "name 和 url 都不能为空"}
        target = self._normalize_url(url)
        if not target:
            return {"error": f"无法识别网址：{url}"}
        now = _dt.datetime.now().isoformat(timespec="seconds")
        bookmarks = self._load_bookmarks()
        for b in bookmarks:
            if b.get("name", "").lower() == name.lower():
                b["url"] = target
                b["updated_at"] = now
                self._save_bookmarks(bookmarks)
                result = {"ok": True, "action": f"已更新收藏：{name} → {target}"}
                self._audit("add_bookmark", args, result, True)
                return result
        bookmarks.append({"name": name, "url": target, "added_at": now})
        self._save_bookmarks(bookmarks)
        result = {"ok": True, "action": f"已收藏：{name} → {target}"}
        self._audit("add_bookmark", args, result, True)
        return result

    def _tool_list_bookmarks(self, args):
        bookmarks = self._load_bookmarks()
        return {"bookmarks": bookmarks, "count": len(bookmarks)}

    def _tool_open_bookmark(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "收藏名称不能为空"}
        bookmarks = self._load_bookmarks()
        found = next(
            (b for b in bookmarks if b.get("name", "").lower() == name.lower()),
            None,
        )
        if not found:
            return {"error": f"收藏里没有：{name}（可先用 list_bookmarks 查看）"}
        return self._open_and_audit(
            found["url"], "open_bookmark", args,
            f"已打开收藏 {found['name']} → {found['url']}",
        )

    def _tool_close_app(self, args):
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "应用名不能为空"}
        check = name.lower().rstrip(".app")
        if check in BLOCKED_APPS:
            return {"error": f"出于安全考虑，不关闭系统关键应用：{name}"}
        script = (
            'tell application "' + name + '"\n'
            '    if it is running then\n'
            '        quit\n'
            '        return "closed"\n'
            '    else\n'
            '        error "app_not_running"\n'
            '    end if\n'
            'end tell'
        )
        quit_proc = None
        try:
            quit_proc = subprocess.run(
                ["osascript", "-e", script],
                timeout=15, capture_output=True, text=True,
            )
            if quit_proc.returncode == 0 and "closed" in (quit_proc.stdout or ""):
                result = {"ok": True, "action": f"已关闭 {name}"}
                self._audit("close_app", args, result, True)
                return result
        except Exception:
            pass
        try:
            proc = subprocess.run(["killall", name], timeout=10, capture_output=True, text=True)
        except Exception as exc:
            return {"error": f"关闭失败：{exc}"}
        if proc.returncode == 0:
            result = {"ok": True, "action": f"已关闭 {name}"}
            self._audit("close_app", args, result, True)
            return result
        if quit_proc is not None and "app_not_running" in (quit_proc.stderr or ""):
            return {"error": f"{name} 没有在运行"}
        return {"error": f"关闭失败：{name}（应用可能没在运行，或需要先允许终端控制应用）"}

    def _tool_search_web(self, args):
        site = self._normalize_site(args.get("site") or "")
        query = (args.get("query") or "").strip()
        if not query:
            return {"error": "搜索关键词不能为空"}
        template = SEARCH_URLS.get(site)
        if not template:
            return {"error": f"不支持的搜索引擎：{site}（支持 google / bing / baidu / bilibili / youtube）"}
        url = template.format(urllib.parse.quote(query))
        return self._open_and_audit(url, "search_web", args, f"已打开 {site} 搜索：{query}")

    def _ytdlp_search(self, prefix, count, query, full_only=False):
        """用 yt-dlp 搜索视频。先快查（扁平），失败再完整抓取重试。返回 (entries, error)。"""
        yt = shutil.which("yt-dlp")
        if not yt:
            return None, "缺少 yt-dlp，请先安装：pip3 install --user yt-dlp （或 brew install yt-dlp），装完重试"
        modes = [(False, 90)] if full_only else [(True, 45), (False, 90)]
        for flat, timeout in modes:
            cmd = [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
            proxy = self._http_proxy()
            if proxy:
                cmd += ["--proxy", proxy]
            if flat:
                cmd.append("--flat-playlist")
            cmd.append(f"{prefix}{count}:{query}")
            try:
                proc = subprocess.run(
                    cmd, timeout=timeout, capture_output=True, text=True,
                )
            except subprocess.TimeoutExpired:
                continue
            entries = []
            for line in proc.stdout.splitlines():
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                url = data.get("url") or ""
                vid = data.get("id") or ""
                if not url and vid:
                    if "ytsearch" in prefix:
                        url = f"https://www.youtube.com/watch?v={vid}"
                    elif "bilisearch" in prefix:
                        url = f"https://www.bilibili.com/video/{vid}"
                if not url or "http" not in url:
                    continue
                url = self._normalize_media_url(url)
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
                # B站数字 id → BV 并发解析，不再串行逐个等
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
        return None, "没有搜到结果（站点可能反爬，稍后重试，或改用 search_web 打开搜索页）"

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

    def _fetch_html(self, url, timeout=20, max_bytes=2 * 1024 * 1024, headers=None):
        """用 curl 抓取网页 HTML（限大小、限时间）。失败返回 None。"""
        try:
            cmd = [
                "curl", "-sL", "--max-time", str(timeout),
                "-A", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                "-H", "Accept-Language: zh-CN,zh;q=0.9",
            ]
            proxy = self._http_proxy()
            if proxy:
                cmd += ["-x", proxy]
            if headers:
                for key, value in headers.items():
                    cmd += ["-H", f"{key}: {value}"]
            cmd.append(url)
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout + 10,
            )
            if proc.returncode != 0:
                return None
            return proc.stdout[:max_bytes]
        except Exception:
            return None

    @staticmethod
    def _html_to_text(html):
        """把 HTML 粗略转成可读文本（去脚本/样式/标签，保留段落换行）。"""
        html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
        html = re.sub(r"(?is)<br\s*/?>", "\n", html)
        html = re.sub(r"(?is)</(p|div|h[1-6]|li|tr|section|article)>", "\n", html)
        html = re.sub(r"(?s)<[^>]+>", " ", html)
        for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                     ("&quot;", '"'), ("&#39;", "'"), ("&apos;", "'")):
            html = html.replace(a, b)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in html.splitlines()]
        text = "\n".join(line for line in lines if line)
        return re.sub(r"\n{3,}", "\n\n", text)

    def _tool_lookup_creator(self, args):
        site = self._normalize_site(args.get("site") or "")
        name = (args.get("name") or "").strip()
        if not name:
            return {"error": "创作者名称不能为空"}
        if site in ("youtube", "油管"):
            search_url = "https://www.youtube.com/results?search_query={}&sp=EgIQAg%3D%3D".format(
                urllib.parse.quote(name)
            )
            html = self._fetch_html(search_url)
            handles = re.findall(r'"canonicalBaseUrl":"(/@[^"]+)"', html) if html else []
            if not handles:
                handles = re.findall(r'"url":"(/@[\w.\-]+)"', html) if html else []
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
                # 兜底 1：解析 UP主 搜索页 HTML
                html = self._fetch_html(search_url, headers={"Referer": "https://search.bilibili.com/"})
                mids = []
                if html:
                    mids = re.findall(r'"mid"\s*:\s*"?(\d{3,})"?', html)
                    if not mids:
                        mids = re.findall(r'data-mid="(\d+)"', html)
                    if not mids:
                        mids = re.findall(r'space\.bilibili\.com/(\d+)', html)
                seen = list(dict.fromkeys(mids))
                users = [{"uid": uid, "uname": name} for uid in seen[:5]]
            if not users:
                # 兜底 2：用必应搜 site:space.bilibili.com
                bing = "https://www.bing.com/search?q={}".format(
                    urllib.parse.quote(f'site:space.bilibili.com "{name}"')
                )
                html = self._fetch_html(bing)
                if html:
                    mids = re.findall(r'space\.bilibili\.com/(\d+)', html)
                    seen = list(dict.fromkeys(mids))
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
        """优先走 B站 搜索 API 查 UP主；返回 [{uid, uname}]，失败返回 []。"""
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
        """B站视频搜索走官方 API（带播放量字段），order: '' / 'click'(播放量) / 'pubdate'(最新)。"""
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
            title = re.sub(r"<[^>]+>", "", item.get("title") or "")
            entries.append({
                "title": title,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "view_count": item.get("play"),
                "pubdate": item.get("pubdate"),
            })
        return entries

    def _yt_search_channels(self, name):
        """用 yt-dlp 搜视频，从结果里提取创作者频道 URL（YouTube 直连被反爬时的替代路）。"""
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
        """最后一招：必应搜 YouTube 频道链接（有代理用国际版；国内版会隐藏 YouTube 结果）。"""
        query = urllib.parse.quote(f'youtube channel "{name}"')
        if self._http_proxy():
            bing = f"https://www.bing.com/search?q={query}"
        else:
            bing = f"https://cn.bing.com/search?q={query}"
        html = self._fetch_html(bing)
        if not html:
            return []
        urls = re.findall(r"https://www\.youtube\.com/@[\w.\-]+", html)
        urls += re.findall(r"https://www\.youtube\.com/channel/UC[\w\-]+", html)
        seen = []
        for u in urls:
            if u not in seen:
                seen.append(u)
        return [{"name": name, "url": u} for u in seen[:5]]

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

    def _tool_fetch_web(self, args):
        raw = (args.get("url") or "").strip()
        if not raw:
            return {"error": "url 不能为空"}
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", raw):
            return {"error": "fetch_web 需要完整网址（http/https），例如 https://www.youtube.com/@MrBeast/videos"}
        target = self._normalize_media_url(raw)
        yt = shutil.which("yt-dlp")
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
                    if proxy:
                        cmd += ["--proxy", proxy]
                    cmd.append(page)
                    proc = subprocess.run(cmd, timeout=60, capture_output=True, text=True)
                    titles = []
                    for line in proc.stdout.splitlines():
                        try:
                            data = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        url = data.get("url") or data.get("id") or ""
                        titles.append(f"- {data.get('title') or '无标题'}  {url}")
                        if len(titles) >= 10:
                            break
                    content = "频道/空间最近内容：\n" + "\n".join(titles) if titles else ""
                else:
                    proxy = self._http_proxy()
                    proc = subprocess.run(
                        [yt, "--ignore-errors", "--no-warnings", "--dump-json"]
                        + (["--proxy", proxy] if proxy else [])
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
                html = self._fetch_html(target)
                if not html:
                    return {"error": f"抓取失败：{target}（网络不通或站点拦截）"}
                content = self._html_to_text(html)
                if not content.strip():
                    return {"error": "页面没有提取到文字（可能是纯 JS 渲染）"}
        except subprocess.TimeoutExpired:
            return {"error": "抓取超时（页面过大或网络慢）"}
        except Exception as exc:
            return {"error": f"抓取失败：{exc}"}
        truncated = len(content) > MAX_READ_CHARS
        return {
            "url": target,
            "content": content[:MAX_READ_CHARS],
            "truncated": truncated,
        }

    # ---------- 交互 ----------

    def repl(self):
        print("Local AI assistant (qwen-agent)")
        print(f"Model: {self.model}")
        print(f"Working dir: {self.root}")
        print("Type exit / quit or Ctrl-D to leave\n")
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
            try:
                print("Agent>", self.run_turn(text))
            except Exception as exc:
                print(f"Error: {exc}")


def main():
    parser = argparse.ArgumentParser(description="Local terminal file assistant (qwen-agent)")
    parser.add_argument("--root", default=".", help="working dir; agent may only modify files inside it (default: current dir)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model name (default: {DEFAULT_MODEL})")
    parser.add_argument("--trash-dir", default=None, help="trash dir (default: ~/.Trash)")
    parser.add_argument("instruction", nargs="?", help="一次性指令；不提供则进入交互模式")
    args = parser.parse_args()

    agent = Agent(args.root, model=args.model, trash_dir=args.trash_dir)
    agent.check_model()
    if args.instruction:
        print("Agent>", agent.run_turn(args.instruction))
    else:
        agent.repl()


if __name__ == "__main__":
    main()
