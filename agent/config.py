"""Global configuration, constants, aliases, and surgical intent-routing patterns."""

import os
import re

def _env(suffix, default):
    """Prefer MAC_AGENT_* env vars while staying backward-compatible with QWEN_AGENT_*."""
    for prefix in ("MAC_AGENT_", "QWEN_AGENT_"):
        val = os.environ.get(prefix + suffix)
        if val is not None and val != "":
            return val
    return default


DEFAULT_MODEL = _env("MODEL", "qwen2.5:7b-instruct-q4_K_M")
DEFAULT_LANG = _env("LANG", "auto")
DEFAULT_PROFILE = _env("PROFILE", "")
DEFAULT_BACKEND = _env("BACKEND", "")
DEFAULT_BASE_URL = _env("BASE_URL", "")
DEFAULT_API_KEY = _env("API_KEY", "")
OLLAMA_URL = _env("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_KEEP_ALIVE = _env("KEEP_ALIVE", "15m")
MAC_AGENT_PROXY = _env("PROXY", "")
QWEN_AGENT_PROXY = MAC_AGENT_PROXY
AUDIT_LOG = _env("AUDIT", os.path.expanduser("~/.local-file-agent/audit.log"))
MEMORY_FILE = _env("MEMORY", os.path.expanduser("~/.local-file-agent/memory.md"))
BOOKMARKS_FILE = _env("BOOKMARKS", os.path.expanduser("~/.local-file-agent/bookmarks.json"))
HISTORY_FILE = _env("HISTORY", os.path.expanduser("~/.local-file-agent/history"))
PROFILES_FILE = _env("PROFILES", os.path.expanduser("~/.local-file-agent/profiles.json"))
HELPER_BIN_DIR = os.path.expanduser("~/.local-file-agent/bin")
TRASH_DEFAULT = os.path.expanduser("~/.Trash")

MAX_FILES = 500
MAX_SCAN_CHARS = 20000
MAX_READ_BYTES = 512 * 1024
MAX_READ_CHARS = 30000
MAX_WRITE_CHARS = 100000
MAX_TOTAL_CHARS = 50000
CHAT_MAX_TOTAL_CHARS = 18000
MAX_TOOL_RESULT_CHARS = 20000
MAX_TOOL_ROUNDS = 12
MAX_NO_EXT_BYTES = 64 * 1024
MAX_CONVERT_BYTES = 100 * 1024 * 1024
WEB_CACHE_TTL = 120  # 秒：重复检索/抓页直接命中内存缓存

SKIP_DIRS = {".git", "node_modules", "target", "dist", "build", ".next", "__pycache__"}

TEXT_EXTS = {
    "md", "markdown", "txt", "json", "csv", "ts", "tsx", "js", "jsx", "rs", "py",
    "toml", "yaml", "yml", "html", "css", "xml", "sh",
    "conf", "cfg", "ini", "log", "plist", "env", "properties", "hosts", "config",
}

USER_FOLDER_NAMES = {
    "桌面": "Desktop",
    "下载": "Downloads",
    "下載": "Downloads",
    "文档": "Documents",
    "文檔": "Documents",
    "图片": "Pictures",
    "圖片": "Pictures",
    "影片": "Movies",
    "デスクトップ": "Desktop",
    "ダウンロード": "Downloads",
    "書類": "Documents",
    "ドキュメント": "Documents",
    "ピクチャ": "Pictures",
    "ムービー": "Movies",
}

CONVERT_EXTS = {
    "pdf": "pdf",
    "ppt": "ppt",
    "pptx": "pptx",
    "docx": "docx:MS Word 2007 XML",
    "doc": "doc:MS Word 97",
    "rtf": "rtf:Rich Text Format",
    "html": "html:HTML",
    "txt": "txt:Text",
    "md": "md:Markdown",
    "markdown": "md:Markdown",
}

IMAGE_EXTS = {"png", "jpg", "jpeg", "heic", "tiff", "tif", "bmp", "webp", "gif"}

COMMON_SITES = {
    "youtube": "https://www.youtube.com",
    "油管": "https://www.youtube.com",
    "google": "https://www.google.com",
    "谷歌": "https://www.google.com",
    "baidu": "https://www.baidu.com",
    "百度": "https://www.baidu.com",
    "bing": "https://www.bing.com",
    "必应": "https://www.bing.com",
    "duckduckgo": "https://duckduckgo.com",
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
    "ヤフー": "https://www.yahoo.co.jp",
    "yahoo japan": "https://www.yahoo.co.jp",
    "ニコニコ": "https://www.nicovideo.jp",
    "ニコニコ動画": "https://www.nicovideo.jp",
    "アマゾン": "https://www.amazon.co.jp",
    "楽天": "https://www.rakuten.co.jp",
    "ピクシブ": "https://www.pixiv.net",
    "ウィキペディア": "https://ja.wikipedia.org",
    "ユーチューブ": "https://www.youtube.com",
    "ツイッター": "https://x.com",
    "ギットハブ": "https://github.com",
    "グーグル": "https://www.google.com",
}

SITE_NAMES = {k.casefold() for k in COMMON_SITES}

DOMESTIC_DOMAINS = (
    "bilibili.com",
    "cn.bing.com",
    "baidu.com",
    "zhihu.com",
    "weibo.com",
    "taobao.com",
    "jd.com",
    "douyin.com",
    "163.com",
    "qq.com",
    "edu.cn",
    "gov.cn",
)

BLOCKED_APPS = {
    "finder", "dock", "systemuiserver", "controlcenter",
    "windowserver", "loginwindow", "coreaudiod",
}

EVIDENCE_TOOLS = {
    "lookup_creator", "fetch_web", "search_video", "search_web",
    "open_url", "bookmarks", "browser_tabs", "browser_history",
    "finder", "apple_notes", "apple_reminders", "apple_calendar", "apple_shortcuts",
    "app_control", "window_layout", "mac_system_control", "system_status", "capture_screen",
}

# 精细化工具分组：显著降低每轮传给 7B 模型的 tool schema token 数（加速 2~3x）
CORE_TOOL_NAMES = (
    "search_web", "fetch_web", "open_url",
    "read_file", "search_text", "load_tools",
)

# 按领域划分的按需工具包（供 load_tools 动态懒加载，绝不一次性把全部工具塞给 7B 模型）
TOOL_PACKS = {
    "files": [
        "scan_folder", "read_file", "write_file", "move_file", "copy_file",
        "delete_file", "search_text", "spotlight_search", "regex_replace",
        "create_archive", "extract_archive", "backup_folder",
    ],
    "documents": [
        "read_document", "ocr_image", "pdf_tools", "convert_file", "process_image",
    ],
    "safari": [
        "browser_tabs", "browser_history", "open_url", "bookmarks",
    ],
    "web": ["search_web", "fetch_web", "open_url", "download_file"],
    "video": ["search_video", "lookup_creator", "fetch_web", "open_url"],
    "system": [
        "app_control", "window_layout", "mac_system_control", "system_status",
        "capture_screen", "clipboard", "remember",
    ],
    "apple": [
        "finder", "apple_notes", "apple_reminders", "apple_calendar", "apple_shortcuts",
    ],
}

TOOL_GROUPS = {
    "file_read": ["scan_folder", "read_file", "search_text"],
    "spotlight": ["spotlight_search", "search_text"],
    "file_write": ["write_file", "move_file", "copy_file", "delete_file", "regex_replace"],
    "doc_read": ["read_document"],
    "ocr": ["ocr_image", "read_document"],
    "pdf_ops": ["pdf_tools", "read_document"],
    "archive": ["create_archive", "extract_archive"],
    "convert": ["convert_file"],
    "image": ["process_image", "ocr_image"],
    "backup": ["backup_folder"],
    "clipboard": ["clipboard"],
    "memory": ["remember"],
    "web_search": ["search_web", "fetch_web", "open_url"],
    "download": ["download_file", "fetch_web"],
    "browser_ctl": ["browser_tabs", "browser_history", "fetch_web", "bookmarks"],
    "video": ["search_video", "lookup_creator", "fetch_web", "open_url"],
    "bookmark": ["bookmarks", "open_url"],
    "app": ["app_control"],
    "window": ["window_layout", "app_control"],
    "sys_ctl": ["mac_system_control", "system_status"],
    "screenshot": ["capture_screen", "ocr_image"],
    "finder": ["finder"],
    "notes": ["apple_notes"],
    "reminders": ["apple_reminders"],
    "calendar": ["apple_calendar"],
    "shortcuts": ["apple_shortcuts"],
}

# 数据驱动的三语关键词清单（每个工具组按 en / zh / ja 分语言维护，由工厂函数统一编译）
TOOL_GROUP_KEYWORDS = {
    "file_read": {
        "en": [
            r"\.(?:txt|md|py|sh|js|ts|json|csv|yaml|yml|log|conf|c|cpp|h|rs)\b",
            "scan", "read", "find", "files?", "folders?", "director(?:y|ies)", "scripts?", "regex", "regexp",
        ],
        "zh": [
            "扫描", "读取", "阅读", "查看", "找一下", "找个", "找一个", "查找", "搜索", "搜一下", "搜下", "搜一搜",
            "正则", "匹配", "文件", "目录", "文件夹", "脚本", "代码", "桌面", "下载", "文档",
        ],
        "ja": [
            "スキャン", "読み込", "読んで", "閲覧", "ファイル", "フォルダ", "ディレクトリ",
            "デスクトップ", "ダウンロード", "書類", "ドキュメント", "正規表現",
        ],
    },
    "spotlight": {
        "en": ["spotlight", "mdfind", r"recent\s+(?:files?|pdfs?|docs?)", r"search\s+(?:mac|disk|spotlight)"],
        "zh": ["全盘", "电脑里", "本机", "mac上", "上周", r"最近.{0,6}(?:改|修改|编辑|新建|文件|pdf|ppt|文档)", "天内", r"昨天.{0,6}文件"],
        "ja": ["スポットライト", "Mac全体", r"最近.{0,6}(?:更新|変更|編集|作成)"],
    },
    "file_write": {
        "en": ["write", "create", "move", "copy", "delete", "rename", "replace"],
        "zh": ["创建", "新建", "写入", "保存", "修改", "替换", "批量", "移动", "移到", "重命名", "改名", "复制", "拷贝", "删除", "移除", "整理", "归档"],
        "ja": ["作成", "新規", "書き込", "保存", "変更", "置換", "一括", "移動", "リネーム", "名前変更", "コピー", "削除", "整理"],
    },
    "doc_read": {
        "en": ["pdfs?", "word", "docx", "docs?", "documents?", "rtf", "ppts?", "pptx", "excel", "xlsx", "slides?", "spreadsheets?"],
        "zh": ["课件", "幻灯片", "表格", "合同", "报告", "简历"],
        "ja": ["スライド", "資料", "表計算"],
    },
    "ocr": {
        "en": ["ocr", r"recognize\s+text"],
        "zh": [r"识别.{0,6}(?:文字|字|文本)", r"提取.{0,6}文字", "扫描件", "扫描版", r"截图.{0,6}文字", r"图片.{0,6}文字"],
        "ja": ["文字認識", "テキスト抽出", r"画像.{0,6}文字", r"スクショ.{0,6}文字", "スキャン"],
    },
    "pdf_ops": {
        "en": [r"merge\s+pdf", r"split\s+pdf", r"extract\s+pages?", r"images?_to_pdf", r"pdf\s+info"],
        "zh": [r"合并.{0,8}pdf", r"拆分.{0,8}pdf", r"提取.{0,6}页", r"合成.{0,6}pdf", r"图片.{0,6}pdf", r"pdf.{0,6}(?:合并|拆分|几页|页数|信息)"],
        "ja": [r"pdf.{0,8}(?:結合|分割|抽出|ページ数|情報)", r"(?:結合|分割).{0,6}pdf"],
    },
    "archive": {
        "en": ["archive", "zip"],
        "zh": ["打包", "压缩", "解压", "归档"],
        "ja": ["圧縮", "展開", "解凍", "アーカイブ"],
    },
    "convert": {
        "en": ["convert"],
        "zh": ["转换", "转化", "转成", "转为", r"导出.{0,6}pdf"],
        "ja": ["変換", "書き出し"],
    },
    "image": {
        "en": ["resize", "sips", "jpg", "jpeg", "png", "heic", "webp", "tiff"],
        "zh": ["图片", "照片", "截图", "缩小", "缩放"],
        "ja": ["画像", "写真", "スクショ", "リサイズ", "縮小", "ピクチャ"],
    },
    "backup": {
        "en": ["backup"],
        "zh": ["备份"],
        "ja": ["バックアップ"],
    },
    "clipboard": {
        "en": ["clipboard"],
        "zh": ["剪贴板", "粘贴板"],
        "ja": ["クリップボード"],
    },
    "memory": {
        "en": ["remember"],
        "zh": ["记住", "记一下", "偏好", "以后记得"],
        "ja": ["覚えて", "記憶して", "メモして"],
    },
    "web_search": {
        "en": [
            r"https?://", r"www\.", r"\b[a-z0-9\-]+\.(?:com|cn|org|net|io|edu|gov|dev|ai|jp)\b",
            "github", "google", "bing", "baidu", "duckduckgo", "brave",
            "zhihu", "weibo", "pixiv", "twitter", "reddit", "deepseek", "chatgpt", "steam",
            "search", "open", "fetch", "websites?", "urls?", "links?",
            "weather", "forecast", "news", "stocks?", "prices?", r"exchange\s+rate",
            "currency", "crypto", "bitcoin", "ethereum", "gold", "silver", "nasdaq", r"time\s+in", "latest",
        ],
        "zh": [
            "网页", "网站", "官网", "浏览器", "上网", "联网", "检索", "搜索", "搜一下", "搜下", "搜一搜",
            "查一下", "查查", "查询", "访问", "脚本", "找一下", "找个", "找一个",
            "天气", "气温", "几度", "预报", "下雨", "台风", "空气质量", "新闻", "热搜", "头条",
            "汇率", "兑换", "换算", "货币", "港币", "美元", "日元", "欧元", "英镑",
            "股价", "股票", "金价", "黄金", "银价", "白银", "油价", "原油",
            "比特币", "以太坊", "加密货币", "大盘", "指数", "纳斯达克", "纳指", "标普", "恒生", "上证",
            "现在几点", "几点了", "当地时间", "世界时间", "时差", "比分", "赛程", "最新",
            "网址", "链接", "打开", "百度", "必应", "谷歌", "知乎", "微博", "抖音", "淘宝", "京东",
        ],
        "ja": [
            "検索", "調べ", "探して", "開いて", "開く", "サイト", "ウェブ", "ページ",
            "天気", "気温", "予報", "ニュース", "為替", "両替", "換算", "レート",
            "株価", "株式", "日経", "ダウ", "ナスダック", "金価格", "銀価格",
            "ビットコイン", "イーサリアム", "仮想通貨", "暗号資産",
            "今何時", "何時", "現在時刻", "現地時間", "時刻", "時差",
            "ヤフー", "アマゾン", "楽天", "ウィキペディア", "グーグル", "ギットハブ",
        ],
    },
    "download": {
        "en": ["download"],
        "zh": ["下载", "下到本地", "保存到桌面", "保存到下载"],
        "ja": ["ダウンロード"],
    },
    "browser_ctl": {
        "en": [r"current\s+(?:tab|page)", r"active\s+tab", r"browser\s+history", r"safari\s+history", r"duplicate\s+tabs?", r"\btabs?\b"],
        "zh": [
            "标签页", "当前页", "当前网页", r"正在看.{0,6}(?:网页|页面)",
            "浏览历史", "访问历史", "历史记录", "昨天看过", "之前看过",
            r"重复.{0,4}标签", r"切到.{0,6}标签", r"切换.{0,6}标签", r"关掉.{0,6}标签", r"关闭.{0,6}标签",
        ],
        "ja": ["タブ", r"現在の(?:タブ|ページ)", r"今の(?:タブ|ページ)", r"開いている(?:タブ|ページ)", "閲覧履歴", "履歴", r"重複.{0,4}タブ"],
    },
    "video": {
        "en": ["youtube", "bilibili", "lookup", "videos?", "channels?"],
        "zh": ["视频", "播放", "频道", "博主", "UP主", "主页", "首页", "空间", "油管", "b站", "哔哩哔哩"],
        "ja": ["動画", "再生", "チャンネル", "ユーチューブ", "ニコニコ", "ムービー"],
    },
    "bookmark": {
        "en": ["bookmarks?", "tabs?"],
        "zh": ["收藏", "书签", "新标签", "标签页"],
        "ja": ["ブックマーク", "お気に入り", "タブ"],
    },
    "app": {
        "en": [
            "Safari", "Chrome", "WeChat", "VSCode", "Photoshop", "QQ", "Outlook", "Word", "Excel", "PPT",
            "Cursor", "Xcode", "Preview", "iTerm", "Slack", "Notion", "Obsidian", "apps?", "applications?",
            r"running\s+apps?", "frontmost", r"active\s+app", r"switch\s+to", r"hide\s+(?:app|window)",
        ],
        "zh": ["应用", "软件", "程序", "关闭", "退出", "打开", "微信", "网易云", "预览", "运行哪些", "正在运行", "前台", "切到", "切换到", "隐藏"],
        "ja": ["アプリ", "起動", "起動中", "実行中", "最前面", "終了", "閉じて", "閉じる", "開いて", "切り替え", "隠して", "非表示", "サファリ", "メモ", "ターミナル", "ファインダー", "クローム", "ライン", "プレビュー"],
    },
    "window": {
        "en": [
            "windows?", r"split\s+screen", r"left\s+half", r"right\s+half",
            r"(?:on|to)\s+the\s+(?:left|right)\b", r"\bsnap\s+.{1,24}\s+(?:left|right)\b",
            "maximize", "fullscreen", r"center\s+window", r"tile\s+window",
        ],
        "zh": ["窗口", "左半屏", "右半屏", "上半屏", "下半屏", "分屏", "全屏", "最大化", "铺满", "居中"],
        "ja": ["ウィンドウ", "左半分", "右半分", "画面分割", "全画面", "フルスクリーン", "最大化", "中央に配置", "左寄せ", "右寄せ"],
    },
    "sys_ctl": {
        "en": [
            "volume", "mute", "unmute", r"dark\s+mode", r"light\s+mode", "notifications?", "notify",
            "caffeinate", r"prevent\s+sleep", r"keep\s+.{1,20}\s+awake", r"stay\s+awake",
            r"sleep\s+(?:my\s+)?mac", r"put\s+(?:my\s+)?mac\s+to\s+sleep",
            "battery", r"disk\s+space", "storage", r"\bcpu\b", r"\bram\b", r"memory\s+usage", r"\bwi-?fi\b", r"system\s+status",
        ],
        "zh": [
            "音量", "声音", "静音", "深色模式", "浅色模式", "暗黑模式", "亮色模式",
            "系统通知", "发通知", "通知弹窗", "休眠", "防休眠",
            "电量", "电池", "充电", "磁盘", "硬盘", "剩余空间", "内存", r"\bcpu\b", r"wi-?fi",
            "本机状态", "电脑状态", "系统状态",
        ],
        "ja": [
            "音量", "ボリューム", "ミュート", "消音", "ダークモード", "ライトモード",
            "通知", "スリープ", "バッテリー", "充電", "ディスク", "空き容量", "メモリ", r"\bcpu\b", r"wi-?fi", "システム状態",
        ],
    },
    "screenshot": {
        "en": [
            "screenshot", "screencapture",
            r"capture\s+(?:this|the|an?)?\s*(?:screen|window|area|region|selection)",
            r"take\s+a\s+screenshot",
        ],
        "zh": ["截屏", "截一下屏", "截个屏", "截全屏", "截选区", "截窗口", "截图并", "截图提取", "截图识别", "截图翻译", "帮我截图", "截张图"],
        "ja": ["スクリーンショット", r"スクショ.{0,3}撮", "スクショして", "画面キャプチャ", "画面をキャプチャ", "画面を撮"],
    },
    "finder": {
        "en": ["finder", r"selected\s+(?:files?|items?|folders?|pdfs?)", r"reveal\s+.{1,40}\s+in\s+finder"],
        "zh": ["访达", r"选中的.{0,8}(?:文件|照片|图片|pdf|文档|项目|文件夹)", r"定位.{0,8}(?:文件|文件夹|路径)"],
        "ja": ["ファインダー", r"選択中の.{0,8}(?:ファイル|フォルダ|画像|PDF)", r"Finderで(?:表示|開)"],
    },
    "notes": {
        "en": [
            r"\bapple\s+notes?\b", r"\bnotes?\s+app\b", r"\bmy\s+notes?\b",
            r"\b(?:search|find|list|read|show|create|new|add|write)\s+(?:an?\s+|my\s+)?notes?\b",
        ],
        "zh": ["备忘录", "笔记"],
        "ja": ["メモアプリ", "Appleメモ", r"メモ(?:を?(?:検索|探|見|読|一覧|作成|新規|追加|書)|一覧|の中|から)"],
    },
    "reminders": {
        "en": ["reminders?", r"\bto-?dos?\b", r"\bremind\s+me\b", r"\bmark\s+.{1,30}\s+(?:done|complete|completed)\b"],
        "zh": ["提醒事项", "待办", "提醒我", r"(?:加|建|设|添加|新建|创建|查|看|列|完成|勾选).{0,6}提醒"],
        "ja": ["リマインダー", "リマインド", r"\bToDo\b", "やること", r"タスク(?:を?(?:追加|作成|完了|一覧|確認)|一覧)"],
    },
    "calendar": {
        "en": [
            "calendar", "schedule", "agenda", "meetings?", "appointments?",
            r"(?:today|tomorrow|this\s+week)'?s?\s+(?:events?|meetings?|schedule|agenda|calendar)",
            r"\b(?:add|create|check|show|list)\s+(?:an?\s+)?(?:event|meeting|appointment)\b",
        ],
        "zh": [
            "日历", "日程", "行程", "会议", "约会",
            r"(?:今天|明天|今明|后天|本周|下周|这周).{0,6}(?:日程|安排|行程|会议|活动|有什么事|有啥事|几场)",
        ],
        "ja": ["カレンダー", "予定", "スケジュール", "会議", "アポ", r"(?:今日|明日|今週|来週)の(?:予定|スケジュール|会議)"],
    },
    "shortcuts": {
        "en": ["shortcuts?", r"\bapple\s+shortcuts?\b"],
        "zh": ["快捷指令", "捷径"],
        "ja": ["ショートカット"],
    },
}

_EXTRA_INTENT_KEYWORDS = {
    "en": ["close", "quit", "launch", "visit", "match", "merge", "split", "extract", "history"],
    "zh": ["合并", "拆分", "提取", "识别", "影片", "p站"],
    "ja": ["結合", "分割", "抽出", "覚え", "記憶"],
}


def compile_keyword_regex(lang_map):
    """Compile a {'en': [...], 'zh': [...], 'ja': [...]} keyword table into a case-insensitive regex.

    Plain ASCII English keywords are automatically bounded with \\b so substrings like
    'happy' (app), 'doctor' (doc), 'stable' (tab), or 'already' (read) never false-trigger tools.
    """
    patterns = []
    seen = set()
    for lang in ("en", "zh", "ja"):
        for item in lang_map.get(lang, ()):
            if not item:
                continue
            pat = item
            if lang == "en" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_]*\??", item):
                pat = rf"\b{item}\b"
            if pat not in seen:
                seen.add(pat)
                patterns.append(pat)
    return re.compile("|".join(patterns), re.I)


TOOL_GROUP_RE = {
    group: compile_keyword_regex(spec)
    for group, spec in TOOL_GROUP_KEYWORDS.items()
}

TOOL_INTENT_RE = compile_keyword_regex({
    lang: [
        item
        for spec in list(TOOL_GROUP_KEYWORDS.values()) + [_EXTRA_INTENT_KEYWORDS]
        for item in spec.get(lang, ())
    ]
    for lang in ("en", "zh", "ja")
})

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
    "cursor": "Cursor",
    "xcode": "Xcode",
    "iterm": "iTerm",
    "preview": "Preview",
    "预览": "Preview",
    "プレビュー": "Preview",
    "slack": "Slack",
    "discord": "Discord",
    "spotify": "Spotify",
    "notion": "Notion",
    "obsidian": "Obsidian",
    "keynote": "Keynote",
    "pages": "Pages",
    "numbers": "Numbers",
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
    "reminders": "Reminders",
    "提醒事项": "Reminders",
    "リマインダー": "Reminders",
    "calendar": "Calendar",
    "日历": "Calendar",
    "カレンダー": "Calendar",
    "shortcuts": "Shortcuts",
    "快捷指令": "Shortcuts",
    "ショートカット": "Shortcuts",
    "steam": "Steam",
    "clash": "Clash Verge",
    "quark": "Quark",
    "ollama": "Ollama",
    "safari": "Safari",
    "サファリ": "Safari",
    "クローム": "Google Chrome",
    "ターミナル": "Terminal",
    "ファインダー": "Finder",
    "メモ": "Notes",
    "メール": "Mail",
    "ミュージック": "Music",
    "ライン": "LINE",
    "line": "LINE",
    "フォトショップ": "Adobe Photoshop 2025",
    "ワード": "Microsoft Word",
    "エクセル": "Microsoft Excel",
    "パワーポイント": "Microsoft PowerPoint",
    "スラック": "Slack",
    "vsコード": "Visual Studio Code",
    "写真": "Photos",
    "システム設定": "System Settings",
}

SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "谷歌": "https://www.google.com/search?q={}",
    "bing": "https://www.bing.com/search?q={}",
    "必应": "https://www.bing.com/search?q={}",
    "brave": "https://search.brave.com/search?q={}",
    "duckduckgo": "https://duckduckgo.com/?q={}",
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
