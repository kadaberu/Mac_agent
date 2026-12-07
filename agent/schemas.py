"""Ollama / OpenAI / Anthropic function-calling tool schemas (52 tools)."""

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
            "description": "读取 PDF 文件文字（内置 pypdf，零依赖；遇到扫描件/图片型 PDF 自动启用 macOS Apple Vision 离线中英文 OCR）。支持可选 pages 页码范围。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 PDF 文件路径"},
                    "pages": {"type": "string", "description": "可选页码范围，如 '1-5' 或 '1,3,5-8'"},
                    "ocr": {"type": "boolean", "description": "可选：true 强制使用离线 OCR，false 禁用自动 OCR 回退"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_word",
            "description": "读取 Word（.docx/.doc）文件的文字内容（.docx 原生 XML 解析，.doc 优先使用 macOS 原生 textutil，无需 LibreOffice）。",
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
            "name": "read_slides",
            "description": "读取 PowerPoint 课件（.pptx / .ppt）的逐页正文内容与备注（零外部依赖，支持修复旧版 PPT 数学符号）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 .pptx 或 .ppt 文件路径"},
                    "slides": {"type": "string", "description": "可选幻灯片页码范围（仅 .pptx），如 '1-10'"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_excel",
            "description": "原生读取 Excel（.xlsx）工作表数据并格式化为表格文本，零外部依赖。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "任意本地 .xlsx 文件路径"},
                    "sheet": {"type": "string", "description": "可选工作表名称或序号（从 1 开始），不填读全部"},
                    "max_rows": {"type": "integer", "description": "每个工作表最多读取行数（默认 200）"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_image",
            "description": "使用 macOS 原生 Apple Vision 框架对图片（png/jpg/heic/tiff/bmp/webp）或扫描版 PDF 执行离线中英文文字识别（OCR）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "本地图片或 PDF 文件路径"},
                    "pages": {"type": "string", "description": "当 path 为 PDF 时的可选页码范围，如 '1-5'"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_tools",
            "description": "零依赖 PDF 工具箱：查看页数信息（info）、合并多个 PDF（merge）、按页拆分提取（split）、或将多张图片/图片文件夹合成为 PDF（images_to_pdf）。写操作执行前会请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "操作类型：info / merge / split / images_to_pdf"},
                    "src": {"type": "string", "description": "单个源文件路径（用于 info 或 split）"},
                    "inputs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "多个输入路径列表（用于 merge 或 images_to_pdf，也可传图片文件夹）",
                    },
                    "pages": {"type": "string", "description": "用于 split 的页码范围，如 '1-5,8,10-12'"},
                    "output": {"type": "string", "description": "输出 .pdf 文件路径（用于 merge / split / images_to_pdf）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_file",
            "description": "原生文档/课件格式转换：支持将 PPT/PPTX/Word(docx/doc)/RTF/HTML/TXT 转为矢量 PDF，以及 docx/doc/rtf/html/txt 互转（使用 macOS 原生 QuickLook/WebKit/textutil，无需安装 LibreOffice）。执行前会请求用户确认。",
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
            "description": "在本地目录按文件名和全文内容搜索脚本/文件，支持正则表达式（regex=true）和返回命中行号（show_lines=true）；非正则模式下若本地未找到且 fallback_web=true，会自动联网检索并返回相关网页结果。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的脚本名、文件名、关键词或正则表达式"},
                    "path": {"type": "string", "description": "本地搜索目录（默认 '.'）"},
                    "max_results": {"type": "integer", "description": "最多返回文件数（默认 30）"},
                    "file_type": {"type": "string", "description": "可选文件后缀，如 'py,sh' 或 'md'"},
                    "regex": {"type": "boolean", "description": "是否把 query 当作正则表达式匹配文件名与正文（默认 false）"},
                    "case_sensitive": {"type": "boolean", "description": "是否区分大小写（默认 false）"},
                    "show_lines": {"type": "boolean", "description": "是否返回带行号的命中内容片段（默认 false）"},
                    "fallback_web": {"type": "boolean", "description": "本地无结果时是否自动联网搜索（普通搜索默认 true，正则搜索默认 false）"},
                    "open_first": {"type": "boolean", "description": "触发联网回退时是否自动在浏览器打开第 1 条结果（默认 false）"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spotlight_search",
            "description": "使用 macOS 原生 Spotlight（mdfind）毫秒级检索电脑中的文件，支持关键词、扩展名、目录范围、最近修改天数及可选 Python 正则（regex）二次过滤文件名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词（可选，配合 regex / file_type / modified_days 可留空）"},
                    "regex": {"type": "string", "description": "可选 Python 正则表达式，对 Spotlight 返回的文件名精确过滤（如 '^week\\d+_.*\\.c$'）"},
                    "path": {"type": "string", "description": "限定目录（默认主目录 ~，传 'all' 查全盘）"},
                    "file_type": {"type": "string", "description": "可选文件后缀过滤，如 'pdf' 或 'ppt,pptx'"},
                    "modified_days": {"type": "integer", "description": "可选：只查最近 N 天内修改过的文件，如 7"},
                    "name_only": {"type": "boolean", "description": "是否仅按文件名匹配（默认 false，同时搜内容）"},
                    "case_sensitive": {"type": "boolean", "description": "regex 是否区分大小写（默认 false）"},
                    "max_results": {"type": "integer", "description": "最多返回条数（默认 30）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "regex_replace",
            "description": "安全的正则表达式批量替换工具：mode='content' 替换文件/目录中匹配的文本内容（支持反向引用 \\1），mode='rename' 按正则批量重命名目录内文件。支持 dry_run 预览，实际修改前会打印完整清单并请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目标文件或目录路径（必须在 root 或主目录内）"},
                    "pattern": {"type": "string", "description": "Python 正则表达式，例如 'IMG_(\\d+)\\.jpg' 或 'http://(\\S+)'"},
                    "replacement": {"type": "string", "description": "替换模板（支持捕获组反向引用如 'photo_\\1.jpg'）"},
                    "mode": {"type": "string", "description": "'content'（默认，文本内容替换）或 'rename'（目录内文件批量重命名）"},
                    "file_type": {"type": "string", "description": "content 模式可选后缀过滤，如 'md,txt'"},
                    "case_sensitive": {"type": "boolean", "description": "是否区分大小写（content 默认 true，rename 默认 false）"},
                    "dry_run": {"type": "boolean", "description": "true 时仅返回预览清单，不修改磁盘（默认 false）"},
                },
                "required": ["path", "pattern", "replacement"],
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
            "description": "打开 macOS 应用程序（如 Safari、VSCode、Photoshop、Preview、微信），并可选用该应用直接打开指定本地文件或目录（如用 VSCode 打开当前目录、用 Photoshop 打开桌面图片）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "应用名称、简称或 .app 路径"},
                    "path": {"type": "string", "description": "可选：要用该应用打开的单个本地文件或目录路径"},
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：要用该应用同时打开的多个本地文件路径",
                    },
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
            "name": "browser_tabs",
            "description": "双向控制 Safari 标签页：获取当前正在看的网页（current）、列出所有标签页（list）、按序号/关键词/正则切换标签页（switch）、关闭匹配标签页（close）或一键关闭重复标签页（close_duplicates）。关闭操作前会请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "current / list / switch / close / close_duplicates"},
                    "query": {"type": "string", "description": "可选：按标题或网址关键词筛选标签页"},
                    "regex": {"type": "string", "description": "可选：按正则表达式筛选标签页"},
                    "index": {"type": "integer", "description": "可选：按 list 返回的 1 起始序号指定单个标签页"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_history",
            "description": "只读检索 Safari 本地浏览历史记录（隐私不出本机），支持关键词、正则、最近 N 天筛选，设 open_first=true 可直接重新打开首条记录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "可选：搜索标题或网址的关键词"},
                    "regex": {"type": "string", "description": "可选：按正则表达式筛选历史记录"},
                    "days": {"type": "integer", "description": "可选：只查最近 N 天内访问过的网页，如 1 或 7"},
                    "limit": {"type": "integer", "description": "最多返回条数（默认 20）"},
                    "open_first": {"type": "boolean", "description": "是否直接重新打开第 1 条命中历史（默认 false）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_bookmark",
            "description": "收藏网站到本地书签文件（同名会更新）；将 url 设为 'current' 可直接收藏 Safari 当前正在看的网页（自动取标题）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "收藏名称（收藏当前网页时可留空，自动用网页标题）"},
                    "url": {"type": "string", "description": "网址、网站名，或 'current' 表示 Safari 当前标签页"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_bookmarks",
            "description": "列出本地收藏的网站（支持可选 query 关键词过滤）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "可选过滤关键词"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_bookmark",
            "description": "打开本地收藏的网站（支持精确名称或模糊关键词匹配名称/网址）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "收藏名称或部分关键词"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_bookmark",
            "description": "删除本地收藏的书签（支持精确或唯一模糊匹配）。执行前会请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "要删除的书签名称或关键词"},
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
            "description": "联网检索网站与脚本资源，直接返回标题、真实网址与摘要；支持站内限定（site_filter）、时效过滤（freshness）、正则筛选（regex）及并发读取前几条正文（fetch_top）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词（若本身是完整 https:// 或 www. 网址则毫秒级直达）"},
                    "site": {"type": "string", "description": "可选引擎：bing（默认）/ google / baidu / duckduckgo / bilibili / youtube"},
                    "site_filter": {"type": "string", "description": "仅当用户明确指定在某个网站内搜索时才填写域名（如 'github.com'），否则务必留空"},
                    "freshness": {"type": "string", "description": "仅当用户明确要求时间范围（如最近一天/一周/一月）时才填 day/week/month/year，否则务必留空"},
                    "fetch_top": {"type": "integer", "description": "可选：并发读取前 1~3 条结果的网页正文一并返回（默认 0）"},
                    "regex": {"type": "string", "description": "可选正则表达式，按标题/网址/摘要精确过滤搜索结果"},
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
            "description": "抓取网页正文（静态页极速直抓，JS 动态渲染页自动走 macOS 原生 WebKit 无头兜底）；支持 url='current' 直接抓 Safari 当前页、extract_links 提取页面链接、regex 正则精准提取。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要抓取的网址、域名，或 'current' 表示直接抓取 Safari 当前正在看的网页"},
                    "regex": {"type": "string", "description": "可选正则表达式，直接从网页正文或链接中提取全部匹配项"},
                    "extract_links": {"type": "boolean", "description": "是否一并提取页面中的主要链接列表（默认 false）"},
                    "render_js": {"type": "boolean", "description": "可选：true 强制使用 WebKit 执行 JS 渲染，false 禁用自动 JS 兜底"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_file",
            "description": "安全下载网络文件（PDF、脚本、压缩包、图片等）到 root 或主目录（默认 ~/Downloads，上限 200MB）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http/https 下载链接（或 'current' 使用 Safari 当前页链接）"},
                    "dst": {"type": "string", "description": "可选保存路径或目标目录（默认 ~/Downloads/原文件名）"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finder_selection",
            "description": "读取 macOS 访达（Finder）中当前选中的全部文件/文件夹绝对路径以及当前打开的访达目录，可直接串联 pdf_tools / read_pdf / move_file / apple_shortcuts 等工具。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reveal_in_finder",
            "description": "在 macOS 访达（Finder）中定位并高亮显示指定本地文件或文件夹（支持桌面/下载/文档别名与模糊文件名匹配）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要定位的本地文件或文件夹路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_notes",
            "description": "操作 macOS 原生「备忘录」（Apple Notes）：支持 list（列出最近备忘录）、search（按关键词或正则搜索标题与正文）、read（读取指定备忘录全文）、create（新建备忘录，执行前弹窗确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / search / read / create"},
                    "query": {"type": "string", "description": "search 时的搜索关键词或正则（也用于 read 按标题查找）"},
                    "title": {"type": "string", "description": "read 时的备忘录标题，或 create 时的标题"},
                    "body": {"type": "string", "description": "create 时的正文内容（支持多行纯文本）"},
                    "folder": {"type": "string", "description": "可选备忘录文件夹名称"},
                    "note_id": {"type": "string", "description": "可选：read 时精确指定备忘录 id"},
                    "regex": {"type": "boolean", "description": "search 时是否按正则匹配（默认 false）"},
                    "limit": {"type": "integer", "description": "最多返回条数（默认 20，最大 50）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_reminders",
            "description": "操作 macOS 原生「提醒事项」（Apple Reminders）：支持 lists（查看全部列表）、list（列出待办/筛选截止时间与关键词）、create（新建提醒事项，支持截止时间/列表/优先级，执行前确认）、complete（勾选完成指定提醒，执行前确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "lists / list / create / complete"},
                    "title": {"type": "string", "description": "create 时的待办标题，或 complete 时要勾选完成的标题"},
                    "due": {"type": "string", "description": "可选截止时间，如 '2026-12-08 09:00'、'2026-12-08'、'tomorrow 10:00'、'明天下午3点'"},
                    "list_name": {"type": "string", "description": "可选提醒事项列表名"},
                    "notes": {"type": "string", "description": "create 时的可选备注"},
                    "priority": {"type": "string", "description": "可选优先级：high / medium / low / none（或 1 / 5 / 9 / 0）"},
                    "flagged": {"type": "boolean", "description": "create 时是否加旗标（默认 false）"},
                    "query": {"type": "string", "description": "list 时的关键词筛选"},
                    "due_before": {"type": "string", "description": "list 时筛选截止时间不晚于该时间的待办"},
                    "include_completed": {"type": "boolean", "description": "list 时是否包含已完成项（默认 false）"},
                    "reminder_id": {"type": "string", "description": "complete 时可选精确 id"},
                    "limit": {"type": "integer", "description": "list 最多返回条数（默认 30）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_calendar",
            "description": "操作 macOS 原生「日历」（Apple Calendar）：支持 calendars（列出全部日历）、events（查询指定日期或未来 N 天日程，默认今明 2 天，支持展开重复日程）、create（新建日程，执行前弹窗确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "calendars / events / create"},
                    "start": {"type": "string", "description": "开始时间/日期，如 '2026-12-08 15:00'、'today'、'tomorrow'、'明天下午3点'"},
                    "end": {"type": "string", "description": "结束时间/日期（create 未填时默认开始后 1 小时或全天）"},
                    "days": {"type": "integer", "description": "events 查询天数（默认 2，即今明两天；最大 90）"},
                    "title": {"type": "string", "description": "create 时的日程标题"},
                    "calendar": {"type": "string", "description": "可选日历名称"},
                    "location": {"type": "string", "description": "create 时的可选地点"},
                    "notes": {"type": "string", "description": "create 时的可选备注"},
                    "all_day": {"type": "boolean", "description": "create 时是否为全天日程"},
                    "query": {"type": "string", "description": "events 时的可选关键词过滤"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_shortcuts",
            "description": "操作 macOS 原生「快捷指令」（Apple Shortcuts）：支持 list（列出所有快捷指令）、folders（列出文件夹）、run（触发运行指定快捷指令，可传文本或本地文件作为输入，执行前弹窗确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / folders / run"},
                    "name": {"type": "string", "description": "run 时要运行的快捷指令名称"},
                    "query": {"type": "string", "description": "list 时的可选名称关键词过滤"},
                    "folder": {"type": "string", "description": "list 时的可选文件夹名"},
                    "input_text": {"type": "string", "description": "run 时可选传给快捷指令的文本输入"},
                    "input_files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "run 时可选传给快捷指令的本地文件路径列表",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_apps",
            "description": "深度管理 macOS 正在运行的应用：list（查看当前运行中的全部软件）、frontmost（查看当前前台应用与窗口标题）、activate（一键切换到前台）、hide / show（隐藏或重新显示应用）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / frontmost / activate / hide / show"},
                    "name": {"type": "string", "description": "activate / hide / show 时的目标应用名称或简称"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_layout",
            "description": "智能排布 macOS 应用窗口（自动避开顶部菜单栏与 Dock）：支持 left（左半屏）、right（右半屏）、top/bottom、maximize（全屏铺满）、center（居中）、四角/三分屏，或 info（查看窗口位置与屏幕尺寸）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layout": {
                        "type": "string",
                        "description": "left / right / top / bottom / maximize / center / top_left / top_right / bottom_left / bottom_right / left_third / right_third / left_two_thirds / right_two_thirds / info",
                    },
                    "app": {"type": "string", "description": "可选目标应用名或简称（留空则操作当前前台应用）"},
                },
                "required": ["layout"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mac_system_control",
            "description": "控制 macOS 系统状态：调节音量/静音（get_volume/set_volume/mute/unmute/toggle_mute）、切换深色/浅色外观（dark_mode）、发送系统通知弹窗（notify）、触发休眠（sleep，需确认）与定时防休眠（caffeinate/caffeinate_status/caffeinate_stop，开启需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "get_volume / set_volume / mute / unmute / toggle_mute / dark_mode / notify / sleep / caffeinate / caffeinate_status / caffeinate_stop",
                    },
                    "volume": {"type": "integer", "description": "set_volume 时的目标音量（0-100）"},
                    "mode": {"type": "string", "description": "dark_mode 时的模式：dark / light / toggle / status"},
                    "title": {"type": "string", "description": "notify 时的通知标题"},
                    "subtitle": {"type": "string", "description": "notify 时的可选副标题"},
                    "message": {"type": "string", "description": "notify 时的通知正文"},
                    "sound": {"type": "string", "description": "notify 时的可选系统提示音名（如 Glass / Ping）"},
                    "minutes": {"type": "integer", "description": "caffeinate 防休眠时长（分钟，默认 30，最大 1440）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "只读查询 Mac 本机硬件与网络状态：电池电量与充电状态（battery）、磁盘剩余空间（disk）、内存占用（memory）、CPU 负载（cpu）、Wi-Fi 连接与局域网 IP（wifi），或 all 一次查看全部。",
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {"type": "string", "description": "all（默认） / battery / disk / memory / cpu / wifi"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_screen",
            "description": "调用 macOS 原生 screencapture 截全屏/交互选区/交互窗口，并可直接串联本地离线 Apple Vision OCR（设 ocr=true 即可一步提取屏幕里的报错/日文/英文/中文文字供分析或翻译）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "description": "fullscreen（全屏，默认）/ selection（交互框选区域）/ window（交互点击窗口）"},
                    "ocr": {"type": "boolean", "description": "是否截图后直接执行本地 Apple Vision 离线 OCR 提取文字（默认 false）"},
                    "dst": {"type": "string", "description": "可选保存路径（如 桌面/screen.png；仅做临时 OCR 时可留空）"},
                    "save": {"type": "boolean", "description": "是否保留截图文件（ocr=false 或填了 dst 时默认 true；纯 ocr 且未填 dst 时默认 false）"},
                    "delay": {"type": "integer", "description": "可选延时截图秒数（0-30）"},
                    "sound": {"type": "boolean", "description": "是否播放快门音（默认 false 静音）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": "当当前可用工具不够用时，按能力包动态加载对应工具（files=文件读写/重命名/压缩/Spotlight，documents=PDF/Word/PPT/Excel/OCR/转换，safari=Safari标签页/历史/书签，web=联网/下载，video=视频/博主，system=应用与窗口排布/系统控制与本机状态/截屏OCR/剪贴板/记忆，apple=访达选中与定位/Apple备忘录/提醒事项/日历/快捷指令）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pack": {
                        "type": "string",
                        "description": "要加载的工具包名：files / documents / safari / web / video / system / apple",
                    },
                },
                "required": ["pack"],
            },
        },
    },
]
