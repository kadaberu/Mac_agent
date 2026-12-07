"""Ollama / OpenAI / Anthropic function-calling tool schemas (39 unified tools)."""

TOOLS = [
    # ---- Files, Search & Archives ----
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
            "description": "读取纯文本或代码文件内容（单个文件最大 512KB，最多返回前 30000 字符；读 PDF/Word/PPT/Excel/RTF 请用 read_document）。",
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
            "name": "write_file",
            "description": "在 root 或主目录内创建新文件或覆盖写入文本文件。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目标路径（必须在 root 或主目录内）"},
                    "content": {"type": "string", "description": "写入的完整文本内容"},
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
                    "dst": {"type": "string", "description": "目标路径或目标目录"},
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
                    "src": {"type": "string", "description": "源路径（可读全盘）"},
                    "dst": {"type": "string", "description": "目标路径或目标目录（限 root 或主目录）"},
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
                    "path": {"type": "string", "description": "要删除的路径（限 root 或主目录）"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "在本地目录按文件名和全文内容搜索脚本/文件，支持正则表达式（regex=true）和返回命中行号（show_lines=true）；未找到时支持自动联网回退。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要搜索的关键词或正则表达式"},
                    "path": {"type": "string", "description": "搜索目录（默认 '.'）"},
                    "regex": {"type": "boolean", "description": "是否按正则表达式匹配（默认 false）"},
                    "case_sensitive": {"type": "boolean", "description": "是否区分大小写（默认 false）"},
                    "show_lines": {"type": "boolean", "description": "是否返回命中行号与正文片段（默认 false）"},
                    "web_fallback": {"type": "boolean", "description": "非正则模式下本地未找到时是否自动联网搜索（默认 true）"},
                    "open_first": {"type": "boolean", "description": "联网回退时是否自动打开首条结果（默认 false）"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spotlight_search",
            "description": "使用 macOS 原生 Spotlight（mdfind）毫秒级检索电脑中的文件，支持关键词、扩展名、目录范围、最近修改天数与可选正则二次过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "文件名或全文内容关键词（可留空，仅按 ext/days 筛最近文件）"},
                    "scope": {"type": "string", "description": "可选目录范围（如 桌面、下载、文档；默认主目录 ~）"},
                    "ext": {"type": "string", "description": "可选扩展名过滤（如 pdf、pptx、docx）"},
                    "days": {"type": "integer", "description": "可选：只找最近 N 天内修改过的文件"},
                    "name_only": {"type": "boolean", "description": "是否仅按文件名匹配（默认 false）"},
                    "regex": {"type": "string", "description": "可选：对命中路径/文件名再做 Python 正则过滤"},
                    "limit": {"type": "integer", "description": "最多返回条数（默认 30）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "regex_replace",
            "description": "安全的正则表达式批量替换工具：mode='content' 替换文件/目录中匹配的文本内容（支持 \\1 反向引用），mode='rename' 批量正则重命名目录内文件。支持 dry_run 预览并请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目标文件或目录（限 root 或主目录）"},
                    "pattern": {"type": "string", "description": "正则表达式"},
                    "replacement": {"type": "string", "description": "替换文本（支持 \\1 等分组引用）"},
                    "mode": {"type": "string", "description": "'content'（改内容，默认）或 'rename'（批量重命名）"},
                    "case_sensitive": {"type": "boolean", "description": "是否区分大小写（默认 true）"},
                    "dry_run": {"type": "boolean", "description": "仅预览不修改（默认 false）"},
                    "file_glob": {"type": "string", "description": "可选：过滤文件名通配符（如 '*.py'）"},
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
                    "sources": {"type": "array", "items": {"type": "string"}, "description": "要打包的文件或目录路径列表"},
                    "dst": {"type": "string", "description": "输出 zip 文件路径（限 root 或主目录）"},
                },
                "required": ["sources", "dst"],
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
                    "src": {"type": "string", "description": "源 zip 文件路径"},
                    "dst": {"type": "string", "description": "解压目标目录（限 root 或主目录）"},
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
                    "src": {"type": "string", "description": "要备份的源目录"},
                    "dst": {"type": "string", "description": "备份存放目录（限 root 或主目录）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    # ---- Documents, OCR, PDF & Images ----
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "统一读取各类富文档：自动按扩展名解析 PDF（扫描件自动启用 macOS Apple Vision 离线中/英/日 OCR）、Word（.docx/.doc）、RTF、PowerPoint 课件（.pptx/.ppt，自动修复旧版数学符号）与 Excel（.xlsx）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "本地文档路径（.pdf / .docx / .doc / .rtf / .pptx / .ppt / .xlsx）"},
                    "pages": {"type": "string", "description": "可选：PDF 页码或 PPT 幻灯片范围，如 '1-5' 或 '1,3,5-8'"},
                    "slides": {"type": "string", "description": "可选：.pptx 幻灯片范围（同 pages）"},
                    "sheet": {"type": "string", "description": "可选：Excel 工作表名称"},
                    "max_rows": {"type": "integer", "description": "可选：Excel 每张表最多返回行数（默认 200）"},
                    "ocr": {"type": "boolean", "description": "可选（仅 PDF）：true 强制离线 OCR，false 禁用自动 OCR 回退"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr_image",
            "description": "使用 macOS 原生 Apple Vision 框架对图片（png/jpg/heic/tiff/bmp/webp）或扫描版 PDF 执行完全离线的中/英/日文字识别（OCR）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "本地图片或 PDF 文件路径"},
                    "pages": {"type": "string", "description": "当输入为 PDF 时可选页码范围，如 '1-3'"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_tools",
            "description": "零依赖 PDF 工具箱：查看页数信息（info）、合并多个 PDF（merge）、按页拆分提取（split）、或将多张图片合成一个 PDF（images_to_pdf）。写操作前会请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "info / merge / split / images_to_pdf"},
                    "path": {"type": "string", "description": "info 或 split 时的源 PDF 路径"},
                    "files": {"type": "array", "items": {"type": "string"}, "description": "merge 时的 PDF 路径列表，或 images_to_pdf 时的图片路径列表"},
                    "pages": {"type": "string", "description": "split 时提取的页码范围，如 '1-5,8'"},
                    "dst": {"type": "string", "description": "输出 PDF 文件路径（限 root 或主目录）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_file",
            "description": "原生文档/课件格式转换：将 PPT/PPTX/Word(docx/doc)/Markdown(md)/RTF/HTML/TXT 转为矢量 PDF，或 md/doc/docx/rtf/html/txt 互转（零 LibreOffice 依赖）。执行前会请求确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源文件路径"},
                    "dst": {"type": "string", "description": "目标文件路径（包含目标扩展名，限 root 或主目录）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "process_image",
            "description": "用 macOS 自带 sips 处理图片：按比例或像素缩放，和/或转换格式（jpg/png/webp/tiff/bmp）。执行前会请求用户确认。",
            "parameters": {
                "type": "object",
                "properties": {
                    "src": {"type": "string", "description": "源图片路径"},
                    "dst": {"type": "string", "description": "输出图片路径（限 root 或主目录）"},
                    "resize": {"type": "string", "description": "可选：缩放比例（如 '50%'）或最长边像素（如 '1024'）"},
                    "format": {"type": "string", "description": "可选：目标格式（jpg/png/bmp/tiff/gif）"},
                },
                "required": ["src", "dst"],
            },
        },
    },
    # ---- Apps, Windows, System Control, Status, Screenshot, Clipboard & Memory ----
    {
        "type": "function",
        "function": {
            "name": "app_control",
            "description": "统一控制 macOS 应用全生命周期：open（打开应用，可选传 path/paths 用该软件打开指定文件/目录）、close（优雅关闭应用）、list（查看运行中软件）、frontmost（查看当前前台应用与窗口）、activate（切到前台）、hide / show（隐藏或显示）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "open / close / list / frontmost / activate / hide / show"},
                    "name": {"type": "string", "description": "目标应用名、简称（如 VSCode、Photoshop、Safari、微信、Preview）或 .app 路径"},
                    "path": {"type": "string", "description": "open 时可选：要用该应用打开的单个本地文件或目录路径"},
                    "paths": {"type": "array", "items": {"type": "string"}, "description": "open 时可选：要用该应用打开的多个本地文件路径"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_layout",
            "description": "智能排布 macOS 应用窗口（自动避开顶部菜单栏与 Dock）：支持 left / right / top / bottom / maximize / center / 四角 / 三分屏，或 info（查看窗口与屏幕尺寸）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "layout": {"type": "string", "description": "left / right / top / bottom / maximize / center / top_left / top_right / bottom_left / bottom_right / left_third / right_third / left_two_thirds / right_two_thirds / info"},
                    "app": {"type": "string", "description": "可选目标应用名或简称（留空操作当前前台应用）"},
                },
                "required": ["layout"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clipboard",
            "description": "读写 macOS 剪贴板：action='read' 读取剪贴板文本，action='write' 写入文本到剪贴板。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "read / write"},
                    "text": {"type": "string", "description": "write 时要写入剪贴板的文本"},
                },
                "required": ["action"],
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
                "properties": {
                    "content": {"type": "string", "description": "要记住的简短内容"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mac_system_control",
            "description": "控制 macOS 系统状态：音量/静音（get_volume/set_volume/mute/unmute/toggle_mute）、深色/浅色模式（dark_mode）、系统通知弹窗（notify）、休眠（sleep，需确认）与定时防休眠（caffeinate/caffeinate_status/caffeinate_stop，开启需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "get_volume / set_volume / mute / unmute / toggle_mute / dark_mode / notify / sleep / caffeinate / caffeinate_status / caffeinate_stop"},
                    "volume": {"type": "integer", "description": "set_volume 目标音量（0-100）"},
                    "mode": {"type": "string", "description": "dark_mode 模式：dark / light / toggle / status"},
                    "title": {"type": "string", "description": "notify 通知标题"},
                    "subtitle": {"type": "string", "description": "notify 可选副标题"},
                    "message": {"type": "string", "description": "notify 通知正文"},
                    "sound": {"type": "string", "description": "notify 可选系统提示音名"},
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
            "description": "只读查询 Mac 本机硬件与网络状态：电池电量与充电（battery）、磁盘剩余空间（disk）、内存占用（memory）、CPU 负载（cpu）、Wi-Fi 与局域网 IP（wifi），或 all 一次查看全部。",
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {"type": "string", "description": "all（默认） / battery / disk / memory / cpu / wifi（支持逗号组合如 'battery,disk,memory'）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_screen",
            "description": "调用 macOS 原生 screencapture 截全屏/交互选区/交互窗口，设 ocr=true 可直接串联本地离线 Apple Vision OCR 提取文字供分析或翻译。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "description": "fullscreen（默认）/ selection（交互框选）/ window（交互窗口）"},
                    "ocr": {"type": "boolean", "description": "是否直接运行离线 Apple Vision OCR 提取文字（默认 false）"},
                    "dst": {"type": "string", "description": "可选保存路径（纯 OCR 临时截屏可留空）"},
                    "save": {"type": "boolean", "description": "是否保留截图文件"},
                    "delay": {"type": "integer", "description": "可选延时秒数（0-30）"},
                    "sound": {"type": "boolean", "description": "是否播放快门音（默认 false）"},
                },
                "required": [],
            },
        },
    },
    # ---- Safari, Bookmarks, Web & Video ----
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "在默认浏览器（新标签页）中打开网页。支持完整网址、域名、常见网站名，也支持任意未预设的网站名（自动联网模糊解析官网）。",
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
            "name": "browser_tabs",
            "description": "双向控制 Safari 标签页：获取当前网页（current）、列出所有标签页（list）、按序号/关键词/正则切换（switch）、关闭匹配标签页（close，需确认）或一键关闭重复标签页（close_duplicates，需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "current / list / switch / close / close_duplicates"},
                    "query": {"type": "string", "description": "可选：按标题或网址关键词筛选"},
                    "regex": {"type": "string", "description": "可选：按正则表达式筛选"},
                    "index": {"type": "integer", "description": "可选：按 list 返回的 1 起始序号指定标签页"},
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
                    "query": {"type": "string", "description": "可选：标题或网址关键词"},
                    "regex": {"type": "string", "description": "可选：正则表达式筛选"},
                    "days": {"type": "integer", "description": "可选：最近 N 天内"},
                    "limit": {"type": "integer", "description": "最多返回条数（默认 20）"},
                    "open_first": {"type": "boolean", "description": "是否直接重新打开首条命中历史（默认 false）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bookmarks",
            "description": "管理本地网站书签：list（列出/搜索）、add（新增或更新，url='current' 直接收藏 Safari 当前页）、open（打开匹配书签）、delete（删除书签，需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / add / open / delete"},
                    "name": {"type": "string", "description": "书签名称（add/open/delete 时使用；收藏当前页时可留空）"},
                    "url": {"type": "string", "description": "add 时的网址、网站名或 'current'"},
                    "query": {"type": "string", "description": "list 时的可选关键词过滤"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "联网检索网页与实时直出数据（天气/汇率/股价/指数/金价/加密货币/世界时间），支持站内限定（site_filter）、时效过滤（freshness）、正则筛选（regex）与并发抓正文（fetch_top）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或完整网址"},
                    "site": {"type": "string", "description": "可选：google / bing / brave / duckduckgo / baidu / bilibili / youtube"},
                    "site_filter": {"type": "string", "description": "仅当用户明确指定网站时填写，如 'github.com'"},
                    "freshness": {"type": "string", "description": "仅当用户明确限定时间范围时填写：day / week / month / year"},
                    "regex": {"type": "string", "description": "可选正则表达式，筛选结果或从网页提取精确匹配片段"},
                    "fetch_top": {"type": "integer", "description": "可选：并发抓前 1~3 条网页正文摘要"},
                    "open_first": {"type": "boolean", "description": "是否自动在浏览器打开第 1 条结果（默认 false）"},
                    "open_browser": {"type": "boolean", "description": "是否打开搜索引擎结果页（默认 false）"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web",
            "description": "抓取网页正文（静态页极速直抓，JS 动态渲染页自动走 macOS 原生 WebKit 无头兜底）；支持 url='current' 直接抓 Safari 当前页、extract_links 提取链接、regex 正则提取。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "网址、域名，或 'current' 表示 Safari 当前网页"},
                    "regex": {"type": "string", "description": "可选正则表达式提取匹配项"},
                    "extract_links": {"type": "boolean", "description": "是否提取页面主要链接列表（默认 false）"},
                    "render_js": {"type": "boolean", "description": "可选：true 强制 WebKit JS 渲染，false 禁用自动 JS 兜底"},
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
                    "dst": {"type": "string", "description": "可选保存路径或目录（默认 ~/Downloads/原文件名）"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_video",
            "description": "搜索 YouTube 或 B站 的视频，并默认在浏览器打开第 1 个结果（可指定第几个、可按播放量/最新排序）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube 或 bilibili"},
                    "query": {"type": "string", "description": "搜索词"},
                    "index": {"type": "integer", "description": "打开第几个结果（默认 1）"},
                    "sort": {"type": "string", "description": "可选排序：'最新' 或 '播放量'"},
                    "open_browser": {"type": "boolean", "description": "是否自动打开视频页（默认 true）"},
                },
                "required": ["site", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_creator",
            "description": "根据创作者名称查出其在 YouTube 或 B站 的真实频道句柄/UID 和主页 URL；设 open_search_page=true 可直接打开创作者搜索页。",
            "parameters": {
                "type": "object",
                "properties": {
                    "site": {"type": "string", "description": "youtube 或 bilibili"},
                    "name": {"type": "string", "description": "创作者名称"},
                    "open_search_page": {"type": "boolean", "description": "是否直接打开该站点的创作者搜索页（默认 false）"},
                },
                "required": ["site", "name"],
            },
        },
    },
    # ---- Apple Native Productivity ----
    {
        "type": "function",
        "function": {
            "name": "finder",
            "description": "macOS 访达（Finder）联动：action='selection' 读取当前选中的文件/文件夹路径及当前窗口目录（可直接串联 pdf_tools / app_control / apple_shortcuts）；action='reveal' 在访达中定位并高亮指定本地文件或目录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "selection / reveal"},
                    "path": {"type": "string", "description": "reveal 时要定位的本地文件或目录路径"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_notes",
            "description": "操作 macOS 原生「备忘录」（Apple Notes）：list（列出最近备忘录）、search（按关键词或正则搜索）、read（读取全文）、create（新建备忘录，执行前确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / search / read / create"},
                    "query": {"type": "string", "description": "search 关键词或正则（也用于 read 按标题查）"},
                    "title": {"type": "string", "description": "read 或 create 时的标题"},
                    "body": {"type": "string", "description": "create 时的正文内容"},
                    "folder": {"type": "string", "description": "可选文件夹名称"},
                    "note_id": {"type": "string", "description": "可选：read 时精确 note_id"},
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
            "description": "操作 macOS 原生「提醒事项」（Apple Reminders）：lists（查看全部列表）、list（列出/筛选待办）、create（新建提醒事项，支持中/英/日相对时间与优先级，需确认）、complete（勾选完成，需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "lists / list / create / complete"},
                    "title": {"type": "string", "description": "create 或 complete 时的待办标题"},
                    "due": {"type": "string", "description": "可选截止时间，如 '2026-12-08 09:00'、'tomorrow at 3pm'、'明天下午3点'、'明日の午後3時'"},
                    "list_name": {"type": "string", "description": "可选列表名"},
                    "notes": {"type": "string", "description": "create 时的可选备注"},
                    "priority": {"type": "string", "description": "可选优先级：high / medium / low / none"},
                    "flagged": {"type": "boolean", "description": "create 时是否加旗标"},
                    "query": {"type": "string", "description": "仅用于按标题/备注关键词筛选（查今天/本周等日期范围时请留空）"},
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
            "description": "操作 macOS 原生「日历」（Apple Calendar）：calendars（列出全部日历）、events（查询指定日期或未来 N 天日程，默认今明 2 天，支持展开重复日程）、create（新建日程，需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "calendars / events / create"},
                    "start": {"type": "string", "description": "开始时间/日期"},
                    "end": {"type": "string", "description": "结束时间/日期（create 未填默认开始后 1 小时或全天）"},
                    "days": {"type": "integer", "description": "events 查询天数（默认 2，最大 90）"},
                    "title": {"type": "string", "description": "create 时的日程标题"},
                    "calendar": {"type": "string", "description": "可选日历名称"},
                    "location": {"type": "string", "description": "create 时的可选地点"},
                    "notes": {"type": "string", "description": "create 时的可选备注"},
                    "all_day": {"type": "boolean", "description": "create 时是否为全天日程"},
                    "query": {"type": "string", "description": "仅用于按日程标题/地点关键词过滤（查今天/明天等时间范围时请留空，用 start/days）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apple_shortcuts",
            "description": "操作 macOS 原生「快捷指令」（Apple Shortcuts）：list（列出快捷指令）、folders（列出文件夹）、run（触发运行指定快捷指令，可传文本或本地文件，需确认）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "list / folders / run"},
                    "name": {"type": "string", "description": "run 时的快捷指令名称"},
                    "query": {"type": "string", "description": "list 时的可选关键词过滤"},
                    "folder": {"type": "string", "description": "list 时的可选文件夹名"},
                    "input_text": {"type": "string", "description": "run 时可选文本输入"},
                    "input_files": {"type": "array", "items": {"type": "string"}, "description": "run 时可选本地文件路径列表"},
                },
                "required": ["action"],
            },
        },
    },
    # ---- Dynamic Lazy Loader ----
    {
        "type": "function",
        "function": {
            "name": "load_tools",
            "description": "按能力包动态加载工具（files=文件读写/重命名/压缩/Spotlight，documents=文档读取/OCR/PDF/转换/图片，safari=Safari标签页/历史/书签，web=联网/下载，video=视频/博主，system=应用与窗口排布/系统控制与状态/截屏OCR/剪贴板/记忆，apple=访达/备忘录/提醒事项/日历/快捷指令）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pack": {"type": "string", "description": "files / documents / safari / web / video / system / apple"},
                },
                "required": ["pack"],
            },
        },
    },
]
