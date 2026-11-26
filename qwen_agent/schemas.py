"""Ollama / OpenAI function-calling tool schemas (30 tools)."""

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
            "description": "读取 PDF 文件的文字内容（内置 pypdf，无需额外安装；图片型/扫描件 PDF 无法提取文字）。",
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
            "description": "读取 Word（.docx/.doc）文件的文字内容（.docx 原生解析，.doc 依赖本机 LibreOffice）。",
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
            "description": "在 root 或主目录内创建新文件或覆盖写入文本文件。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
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
            "description": "移动或重命名文件/目录（必须在 root 或主目录内）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源路径"},
                    "dst": {"type": "string", "description": "目标路径（可以是新名字或目标目录）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "copy_file",
            "description": "复制文件/目录到 root 或主目录内另一个位置。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源路径（本地任意位置）"},
                    "dst": {"type": "string", "description": "目标路径（必须在 root 或主目录内）"},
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
                    "path": {"type": "string", "description": "要删除的文件或目录路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "在本地目录按文件名和全文内容搜索脚本/文件；若本地未找到且 fallback_web=true（默认），会自动联网检索并返回相关网页结果，open_first=true 时自动打开第 1 条结果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的脚本名、文件名或关键词"},
                    "path": {"type": "string", "description": "本地搜索目录（默认 '.'）"},
                    "max_results": {"type": "integer", "description": "最多返回文件数（默认 30）"},
                    "file_type": {"type": "string", "description": "可选文件后缀，如 'py,sh' 或 'md'"},
                    "fallback_web": {"type": "boolean", "description": "本地无结果时是否自动联网搜索（默认 true）"},
                    "open_first": {"type": "boolean", "description": "触发联网回退时是否自动在浏览器打开第 1 条结果（默认 false）"},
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
                    "dst": {"type": "string", "description": "输出图片路径，必须在 root 或主目录内"},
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
            "description": "在默认浏览器中打开网页。支持完整网址、域名、常见网站名，也支持任意未预设的网站名（如 洛谷、豆瓣、少数派、HuggingFace、清华大学官网），会自动联网模糊检索官网并打开。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "网址、域名或任意网站名"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "打开 macOS 上的应用程序（如 Safari、QQ、微信、VSCode、网易云音乐）。支持简称或 .app 路径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "应用名称、简称或路径"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_tab",
            "description": "在默认浏览器的新标签页中打开网页。支持完整网址、域名或常见网站名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "网址、域名或网站名"},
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
            "description": "关闭一个 macOS 应用程序（支持简称，优先优雅退出，不关闭系统关键进程）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "应用名称或简称，例如 Safari、微信、VSCode"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "联网检索网站与脚本资源，直接返回标题、真实网址与摘要；open_first=true 自动打开第 1 条真实网页，open_browser=true 打开搜索引擎结果页。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                    "site": {"type": "string", "description": "可选引擎：bing（默认）/ google / baidu / duckduckgo / bilibili / youtube"},
                    "open_first": {"type": "boolean", "description": "是否自动在浏览器打开第 1 条真实结果（默认 false）"},
                    "open_browser": {"type": "boolean", "description": "是否在浏览器打开搜索引擎结果页（默认 false）"},
                },
                "required": ["query"],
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
            "description": "抓取网页内容并提取标题与正文文字，供分析和汇报。支持完整网址、域名（如 python.org）或常见网站名；YouTube/B站自动提取视频/频道结构化信息。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要抓取的网址或域名，例如 https://www.python.org 或 github.com/openai/codex"},
                },
                "required": ["url"],
            },
        },
    },
]
