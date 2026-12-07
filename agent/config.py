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
CHAT_MAX_TOTAL_CHARS = 6000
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
    "文档": "Documents",
    "图片": "Pictures",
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
    "search_creator", "open_url", "open_tab", "open_bookmark",
    "browser_tabs", "browser_history",
}

TOOL_INTENT_RE = re.compile(
    r"扫描|读取|阅读|查看|创建|新建|写入|保存|移动|移到|复制|删除|整理|打包|解压|转换|转化|转成|转为|备份|"
    r"合并|拆分|提取|识别|ocr|spotlight|mdfind|全盘|课件|表格|幻灯片|扫描件|正则|匹配|替换|批量|"
    r"标签页|当前页|当前网页|浏览历史|访问历史|历史记录|重复标签|切换标签|"
    r"天气|气温|几度|预报|下雨|台风|空气质量|新闻|热搜|头条|汇率|兑换|换算|货币|港币|美元|日元|欧元|英镑|股价|股票|金价|黄金|银价|白银|油价|原油|比特币|以太坊|加密货币|大盘|指数|纳斯达克|纳指|标普|恒生|上证|现在几点|几点了|当地时间|世界时间|时差|比分|赛程|最新|"
    r"搜索|检索|搜一下|搜|查找|找一下|找个|找一个|查一下|查查|查询|剪贴板|记住|收藏|书签|重命名|关闭|打开|访问|上网|联网|"
    r"桌面|下载|文档|图片|影片|文件|目录|文件夹|脚本|代码|网页|网站|官网|网址|链接|浏览器|视频|频道|博主|UP主|主页|首页|空间|"
    r"百度|必应|谷歌|知乎|微博|抖音|淘宝|京东|油管|b站|p站|"
    r"google|bing|baidu|duckduckgo|youtube|bilibili|github|zhihu|weibo|pixiv|twitter|reddit|deepseek|chatgpt|steam|"
    r"https?://|www\.|\b[a-z0-9\-]+\.(?:com|cn|org|net|io|edu|gov|dev|ai|py|sh|js|ts|md|txt|pdf|docx|doc|rtf|ppt|pptx|xlsx|html|zip|png|jpg|jpeg|heic)\b|"
    r"scan|read|write|create|move|copy|delete|search|find|open|close|quit|launch|visit|convert|backup|archive|"
    r"weather|forecast|news|stock|price|exchange\s+rate|currency|crypto|bitcoin|ethereum|gold|silver|nasdaq|time\s+in|latest|download|"
    r"regex|regexp|replace|match|merge|split|extract|slide|excel|spreadsheet|bookmark|clipboard|remember|rename|"
    r"tabs?|history|safari|current\s+(?:tab|page)|file|folder|directory|script|fetch|lookup|website|url|link|"
    r"スキャン|読み込|読んで|閲覧|作成|新規|書き込|保存|移動|コピー|削除|整理|圧縮|展開|解凍|変換|バックアップ|"
    r"結合|分割|抽出|文字認識|正規表現|置換|一括|リネーム|タグ|タブ|閲覧履歴|履歴|ブックマーク|クリップボード|覚え|記憶|"
    r"天気|気温|予報|ニュース|為替|両替|換算|レート|株価|株式|日経|ダウ|ナスダック|金価格|銀価格|ビットコイン|イーサリアム|仮想通貨|暗号資産|今何時|何時|現在時刻|現地時間|時差|"
    r"検索|調べ|探して|開いて|開く|閉じて|閉じる|終了|起動|ダウンロード|デスクトップ|書類|ドキュメント|ピクチャ|ムービー|ファイル|フォルダ|ディレクトリ|サイト|ページ|動画|チャンネル|アプリ",
    re.I,
)

# 精细化工具分组：显著降低每轮传给 7B 模型的 tool schema token 数（加速 2~3x）
CORE_TOOL_NAMES = (
    "search_web", "fetch_web", "open_url",
    "read_file", "search_text", "load_tools",
)

# 按领域划分的按需工具包（供 load_tools 动态懒加载，彻底避免把 40 个工具一次性塞给 7B 模型）
TOOL_PACKS = {
    "files": [
        "scan_folder", "read_file", "write_file", "move_file", "copy_file",
        "delete_file", "search_text", "spotlight_search", "regex_replace",
        "create_archive", "extract_archive", "backup_folder",
    ],
    "documents": [
        "read_pdf", "read_word", "read_rtf", "read_slides", "read_excel",
        "ocr_image", "pdf_tools", "convert_file", "process_image",
    ],
    "safari": [
        "browser_tabs", "browser_history", "open_url", "open_tab",
        "add_bookmark", "list_bookmarks", "open_bookmark", "delete_bookmark",
    ],
    "web": ["search_web", "fetch_web", "open_url", "download_file"],
    "video": ["search_video", "search_creator", "lookup_creator", "fetch_web", "open_url"],
    "system": ["open_app", "close_app", "read_clipboard", "write_clipboard", "remember"],
}

TOOL_GROUPS = {
    "file_read": ["scan_folder", "read_file", "search_text"],
    "spotlight": ["spotlight_search", "search_text"],
    "file_write": ["write_file", "move_file", "copy_file", "delete_file", "regex_replace"],
    "doc_read": ["read_pdf", "read_word", "read_rtf", "read_slides", "read_excel"],
    "ocr": ["ocr_image", "read_pdf"],
    "pdf_ops": ["pdf_tools", "read_pdf"],
    "archive": ["create_archive", "extract_archive"],
    "convert": ["convert_file"],
    "image": ["process_image", "ocr_image"],
    "backup": ["backup_folder"],
    "clipboard": ["read_clipboard", "write_clipboard"],
    "memory": ["remember"],
    "web_search": ["search_web", "fetch_web", "open_url"],
    "download": ["download_file", "fetch_web"],
    "browser_ctl": ["browser_tabs", "browser_history", "fetch_web", "add_bookmark"],
    "video": ["search_video", "search_creator", "lookup_creator", "fetch_web", "open_url"],
    "bookmark": ["add_bookmark", "list_bookmarks", "open_bookmark", "delete_bookmark", "open_tab", "open_url"],
    "app": ["open_app", "close_app"],
}

TOOL_GROUP_RE = {
    "file_read": re.compile(
        r"扫描|读取|阅读|查看|找一下|找个|找一个|查找|搜索|搜|正则|匹配|文件|目录|文件夹|脚本|代码|桌面|下载|文档|"
        r"スキャン|読み込|読んで|ファイル|フォルダ|ディレクトリ|デスクトップ|ダウンロード|書類|ドキュメント|正規表現|"
        r"\.(?:txt|md|py|sh|js|ts|json|csv|yaml|yml|log|conf|c|cpp|h|rs)\b|scan|read|find|file|folder|script|regex|regexp",
        re.I,
    ),
    "spotlight": re.compile(
        r"spotlight|mdfind|全盘|电脑里|本机|mac上|上周|最近.{0,6}(?:改|修改|编辑|新建|文件|pdf|ppt|文档)|"
        r"スポットライト|Mac全体|最近.{0,6}(?:更新|変更|編集|作成)|"
        r"天内|昨天.{0,6}文件|recent\s+(?:files?|pdfs?|docs?)|search\s+(?:mac|disk|spotlight)",
        re.I,
    ),
    "file_write": re.compile(
        r"创建|新建|写入|保存|修改|替换|批量|移动|移到|重命名|改名|复制|拷贝|删除|移除|整理|归档|"
        r"作成|新規|書き込|保存|変更|置換|一括|移動|リネーム|名前変更|コピー|削除|整理|"
        r"write|create|move|copy|delete|rename|replace",
        re.I,
    ),
    "doc_read": re.compile(
        r"pdf|word|docx|doc|rtf|ppt|pptx|excel|xlsx|课件|幻灯片|表格|合同|报告|简历|スライド|資料|表計算|slide|spreadsheet",
        re.I,
    ),
    "ocr": re.compile(
        r"ocr|识别.{0,6}(?:文字|字|文本)|提取.{0,6}文字|扫描件|扫描版|截图.{0,6}文字|图片.{0,6}文字|"
        r"文字認識|テキスト抽出|画像.{0,6}文字|スクショ.{0,6}文字|スキャン|recognize\s+text",
        re.I,
    ),
    "pdf_ops": re.compile(
        r"合并.{0,8}pdf|拆分.{0,8}pdf|提取.{0,6}页|合成.{0,6}pdf|图片.{0,6}pdf|pdf.{0,6}(?:合并|拆分|几页|页数|信息)|"
        r"pdf.{0,8}(?:結合|分割|抽出|ページ数|情報)|(?:結合|分割).{0,6}pdf|"
        r"merge\s+pdf|split\s+pdf|extract\s+pages?|images?_to_pdf|pdf\s+info",
        re.I,
    ),
    "archive": re.compile(r"打包|压缩|解压|归档|圧縮|展開|解凍|アーカイブ|archive|zip", re.I),
    "convert": re.compile(r"转换|转化|转成|转为|导出.{0,6}pdf|変換|書き出し|convert", re.I),
    "image": re.compile(r"图片|照片|截图|缩小|缩放|画像|写真|スクショ|リサイズ|縮小|resize|sips|jpg|jpeg|png|heic|webp|tiff", re.I),
    "backup": re.compile(r"备份|バックアップ|backup", re.I),
    "clipboard": re.compile(r"剪贴板|粘贴板|クリップボード|clipboard", re.I),
    "memory": re.compile(r"记住|记一下|偏好|以后记得|覚えて|記憶して|メモして|remember", re.I),
    "web_search": re.compile(
        r"网页|网站|官网|浏览器|上网|联网|检索|搜索|搜一下|搜|查一下|查查|查询|访问|脚本|找一下|找个|找一个|"
        r"天气|气温|几度|预报|下雨|台风|空气质量|新闻|热搜|头条|汇率|兑换|换算|货币|港币|美元|日元|欧元|英镑|股价|股票|金价|黄金|银价|白银|油价|原油|比特币|以太坊|加密货币|大盘|指数|纳斯达克|纳指|标普|恒生|上证|现在几点|几点了|当地时间|世界时间|时差|比分|赛程|最新|"
        r"検索|調べ|探して|開いて|開く|サイト|ウェブ|ページ|天気|気温|予報|ニュース|為替|両替|換算|レート|株価|株式|日経|ダウ|ナスダック|金価格|銀価格|ビットコイン|イーサリアム|仮想通貨|暗号資産|今何時|何時|現在時刻|現地時間|時差|ヤフー|アマゾン|楽天|ウィキペディア|グーグル|ギットハブ|"
        r"网址|链接|打开|百度|必应|谷歌|知乎|微博|抖音|淘宝|京东|github|google|bing|baidu|duckduckgo|brave|"
        r"zhihu|weibo|pixiv|twitter|reddit|deepseek|chatgpt|steam|"
        r"https?://|www\.|\b[a-z0-9\-]+\.(?:com|cn|org|net|io|edu|gov|dev|ai|jp)\b|"
        r"search|open|fetch|website|url|link|weather|forecast|news|stock|price|currency|crypto|bitcoin|ethereum|gold|silver|nasdaq|time\s+in|latest",
        re.I,
    ),
    "download": re.compile(r"下载|下到本地|保存到桌面|保存到下载|ダウンロード|download", re.I),
    "browser_ctl": re.compile(
        r"标签页|当前页|当前网页|正在看.{0,6}(?:网页|页面)|浏览历史|访问历史|历史记录|昨天看过|之前看过|"
        r"重复.{0,4}标签|切到.{0,6}标签|切换.{0,6}标签|关掉.{0,6}标签|关闭.{0,6}标签|"
        r"タブ|現在の(?:タブ|ページ)|今の(?:タブ|ページ)|開いている(?:タブ|ページ)|閲覧履歴|履歴|重複.{0,4}タブ|"
        r"current\s+(?:tab|page)|active\s+tab|browser\s+history|safari\s+history|duplicate\s+tabs?|\btabs?\b",
        re.I,
    ),
    "video": re.compile(
        r"视频|播放|频道|博主|UP主|主页|首页|空间|油管|b站|哔哩哔哩|動画|再生|チャンネル|ユーチューブ|ニコニコ|youtube|bilibili|lookup|video|channel",
        re.I,
    ),
    "bookmark": re.compile(r"收藏|书签|新标签|标签页|ブックマーク|お気に入り|タブ|bookmark|tab", re.I),
    "app": re.compile(
        r"应用|软件|程序|关闭|退出|打开|アプリ|起動|終了|閉じて|開いて|サファリ|メモ|ターミナル|ファインダー|クローム|ライン|"
        r"Safari|Chrome|微信|WeChat|VSCode|网易云|Photoshop|QQ|Outlook|Word|Excel|PPT|app",
        re.I,
    ),
}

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
    "サファリ": "Safari",
    "クローム": "Google Chrome",
    "ターミナル": "Terminal",
    "ファインダー": "Finder",
    "メモ": "Notes",
    "メール": "Mail",
    "ミュージック": "Music",
    "ライン": "LINE",
    "line": "LINE",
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
