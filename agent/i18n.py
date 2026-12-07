"""Trilingual (English / Chinese / Japanese) language detection and UI message catalog."""

import re

SUPPORTED_LANGS = ("auto", "en", "zh", "ja")

_KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_JA_KANJI_RE = re.compile(
    r"天気|為替|検索|書類|株価|日経|円|駅|両替|換算|設定|翻訳|履歴|削除|保存|新規|現在時刻|現地時間|"
    r"[気検円駅広転絵図読売買払届戻]"
)
_ZH_SIMP_RE = re.compile(r"[气检开书为这们么个现时户网视评图语说请帮查找打关]")

_LANG_ALIASES = {
    "auto": "auto", "自动": "auto", "自動": "auto",
    "en": "en", "en-us": "en", "en-gb": "en", "english": "en", "英文": "en", "英语": "en", "英語": "en",
    "zh": "zh", "zh-cn": "zh", "zh-hans": "zh", "zh-tw": "zh", "cn": "zh", "chinese": "zh", "中文": "zh", "汉语": "zh", "中国語": "zh",
    "ja": "ja", "ja-jp": "ja", "jp": "ja", "japanese": "ja", "日语": "ja", "日文": "ja", "日本語": "ja",
}


def normalize_lang(raw, default="auto"):
    key = (raw or "").strip().lower().replace("_", "-")
    if key in _LANG_ALIASES:
        return _LANG_ALIASES[key]
    return default


def detect_lang(text, pref="auto"):
    """Detect turn language ('en' / 'zh' / 'ja'), honoring explicit user override when set."""
    if pref in ("en", "zh", "ja"):
        return pref
    s = (text or "").strip()
    if not s:
        return "en"
    if _KANA_RE.search(s):
        return "ja"
    if _CJK_RE.search(s):
        if _JA_KANJI_RE.search(s) and not _ZH_SIMP_RE.search(s):
            return "ja"
        return "zh"
    return "en"


def lang_system_hint(lang):
    if lang == "ja":
        return "ユーザーの入力は日本語です。必ず自然な日本語のみで回答してください（中国語や英語に切り替えないでください）。"
    if lang == "zh":
        return "用户本条消息是中文，请全程用中文回复。"
    return "The user's message is in English. Reply in English only; never switch to Chinese or Japanese."


_MESSAGES = {
    "en": {
        "banner_title": "Local AI assistant (mac-agent)",
        "banner_profile": "Profile: {profile} ({backend})",
        "banner_model": "Model: {model}",
        "banner_root": "Working dir: {root}",
        "banner_lang": "Language: {mode}",
        "banner_hint": "Type /help for commands, exit / quit or Ctrl-D to leave\n",
        "help": (
            "Built-in commands:\n"
            "  /use <name>           Switch active model profile (ollama / claude / deepseek / openai / gemini / ...)\n"
            "  /profile [add|rm]     List, add (saves key to macOS Keychain), or remove API profiles\n"
            "  /model [name]         Show or switch model on the active backend\n"
            "  /root [dir]           Show or change working directory\n"
            "  /lang [auto|en|zh|ja] Show or switch interface/reply language\n"
            "  /clear                Reset conversation context\n"
            "  /memory               Show saved long-term memories\n"
            "  /undo                 Undo last file move, delete, or batch rename\n"
            "  /help                 Show this help"
        ),
        "context_cleared": "Context cleared.",
        "model_current": "Current model: {model}",
        "model_avail": "Available: {models}",
        "model_not_found": "Model not found in Ollama: {arg}\nAvailable: {avail}",
        "model_switched": "Switched model to: {model}",
        "root_current": "Working dir: {root}",
        "root_not_found": "Directory not found: {arg}",
        "root_changed": "Working dir changed to: {root}",
        "memory_empty": "No saved memories yet.",
        "nothing_to_undo": "Nothing to undo.",
        "unknown_cmd": "Unknown command: {cmd} (type /help for commands)",
        "lang_status": "Language mode: {pref} (active: {active}). Options: auto / en / zh / ja",
        "lang_invalid": "Unsupported language: {arg}. Options: auto / en / zh / ja",
        "lang_switched": "Language mode set to: {pref}",
        "plan_header": "\nPlan:",
        "plan_audited": "(All operations are audited)",
        "plan_confirm": "Confirm? [y/N] ",
        "fast_opened": "Opened {target}",
        "fast_closed": "Closed {target}",
        "fast_other_cands": "\nOther candidates:\n",
        "fast_no_bookmarks": "No local bookmarks yet.",
        "fast_bookmarks_hdr": "{n} bookmark(s):\n",
        "fast_clipboard_empty": "Clipboard is empty.",
        "fast_current_tab": "{title}\n{url}",
        "fast_no_tabs": "No open Safari tabs.",
        "fast_tabs_hdr": "{n} Safari tab(s):\n",
        "fast_bookmarked": "Bookmarked {name}: {url}",
        "fast_untitled": "(untitled)",
        "max_rounds": "(Max tool rounds reached; task incomplete. Try a simpler phrasing.)",
        "guard_abort": "(Model kept claiming completion without calling a tool; nothing was executed. Please try again.)",
    },
    "zh": {
        "banner_title": "本地 AI 助手 (mac-agent)",
        "banner_profile": "配置：{profile}（{backend}）",
        "banner_model": "模型：{model}",
        "banner_root": "工作目录：{root}",
        "banner_lang": "语言：{mode}",
        "banner_hint": "输入 /help 查看内置命令，输入 exit / quit / 退出 或 Ctrl-D 离开\n",
        "help": (
            "内置命令：\n"
            "  /use <名称>           一键切换模型配置（ollama / claude / deepseek / openai / gemini / ...）\n"
            "  /profile [add|rm]     查看、添加（Key 加密存 macOS 钥匙串）或删除 API 配置\n"
            "  /model [name]         查看或切换当前后端的模型名称\n"
            "  /root [dir]           查看或切换工作目录\n"
            "  /lang [auto|en|zh|ja] 查看或切换界面/回复语言\n"
            "  /clear                清空当前会话上下文\n"
            "  /memory               查看长期记忆\n"
            "  /undo                 撤销最近一次移动、删除或批量重命名\n"
            "  /help                 显示本帮助"
        ),
        "context_cleared": "会话上下文已清空。",
        "model_current": "当前模型：{model}",
        "model_avail": "可用模型：{models}",
        "model_not_found": "Ollama 中未找到模型：{arg}\n可用模型：{avail}",
        "model_switched": "已切换模型为：{model}",
        "root_current": "当前工作目录：{root}",
        "root_not_found": "目录不存在：{arg}",
        "root_changed": "已切换工作目录为：{root}",
        "memory_empty": "当前还没有长期记忆。",
        "nothing_to_undo": "没有可撤销的操作。",
        "unknown_cmd": "未知命令：{cmd}（输入 /help 查看全部命令）",
        "lang_status": "当前语言模式：{pref}（当前会话：{active}）。可选：auto / en / zh / ja",
        "lang_invalid": "不支持的语言：{arg}。可选：auto / en / zh / ja",
        "lang_switched": "已切换语言模式为：{pref}",
        "plan_header": "\n执行计划：",
        "plan_audited": "（所有写操作均会记录审计日志）",
        "plan_confirm": "确认执行？[y/N] ",
        "fast_opened": "已打开 {target}",
        "fast_closed": "已关闭 {target}",
        "fast_other_cands": "\n其他候选：\n",
        "fast_no_bookmarks": "当前还没有本地书签。",
        "fast_bookmarks_hdr": "共有 {n} 个书签：\n",
        "fast_clipboard_empty": "剪贴板当前为空。",
        "fast_current_tab": "Safari 当前网页：{title}\n{url}",
        "fast_no_tabs": "Safari 当前没有打开的标签页。",
        "fast_tabs_hdr": "Safari 当前共 {n} 个标签页：\n",
        "fast_bookmarked": "已收藏 {name}：{url}",
        "fast_untitled": "(无标题)",
        "max_rounds": "（达到最大工具轮次，任务未完全完成，请尝试换种更简洁的说法。）",
        "guard_abort": "（模型多次声称已完成但未实际调用工具，本次未执行任何操作，请重试。）",
    },
    "ja": {
        "banner_title": "ローカル AI アシスタント (mac-agent)",
        "banner_profile": "プロファイル: {profile} ({backend})",
        "banner_model": "モデル: {model}",
        "banner_root": "作業ディレクトリ: {root}",
        "banner_lang": "言語: {mode}",
        "banner_hint": "/help でコマンド一覧、exit / quit / 終了 または Ctrl-D で終了\n",
        "help": (
            "組み込みコマンド:\n"
            "  /use <name>           プロファイルを即時切替（ollama / claude / deepseek / openai / gemini 等）\n"
            "  /profile [add|rm]     API プロファイルの一覧・追加（macOS キーチェーン保存）・削除\n"
            "  /model [name]         現在のバックエンドのモデル表示・切替\n"
            "  /root [dir]           作業ディレクトリの表示・変更\n"
            "  /lang [auto|en|zh|ja] 表示・応答言語の切替（自動/英/中/日）\n"
            "  /clear                会話コンテキストをリセット\n"
            "  /memory               保存済みの長期メモリを表示\n"
            "  /undo                 直前の移動・削除・一括リネームを元に戻す\n"
            "  /help                 このヘルプを表示"
        ),
        "context_cleared": "会話コンテキストをリセットしました。",
        "model_current": "現在のモデル: {model}",
        "model_avail": "利用可能: {models}",
        "model_not_found": "Ollama にモデルが見つかりません: {arg}\n利用可能: {avail}",
        "model_switched": "モデルを切り替えました: {model}",
        "root_current": "作業ディレクトリ: {root}",
        "root_not_found": "ディレクトリが見つかりません: {arg}",
        "root_changed": "作業ディレクトリを変更しました: {root}",
        "memory_empty": "保存された長期メモリはまだありません。",
        "nothing_to_undo": "元に戻せる操作はありません。",
        "unknown_cmd": "不明なコマンド: {cmd}（/help で一覧を表示）",
        "lang_status": "言語モード: {pref}（現在: {active}）。選択可能: auto / en / zh / ja",
        "lang_invalid": "未対応の言語です: {arg}。選択可能: auto / en / zh / ja",
        "lang_switched": "言語モードを設定しました: {pref}",
        "plan_header": "\n実行プラン:",
        "plan_audited": "（すべての変更操作は監査ログに記録されます）",
        "plan_confirm": "実行しますか？ [y/N] ",
        "fast_opened": "{target} を開きました",
        "fast_closed": "{target} を終了しました",
        "fast_other_cands": "\nその他の候補:\n",
        "fast_no_bookmarks": "ローカルブックマークはまだありません。",
        "fast_bookmarks_hdr": "ブックマーク {n} 件:\n",
        "fast_clipboard_empty": "クリップボードは空です。",
        "fast_current_tab": "Safari 現在のタブ: {title}\n{url}",
        "fast_no_tabs": "開いている Safari タブはありません。",
        "fast_tabs_hdr": "Safari タブ一覧（{n} 件）:\n",
        "fast_bookmarked": "ブックマークに追加しました: {name} ({url})",
        "fast_untitled": "(無題)",
        "max_rounds": "（ツール呼び出しの上限に達しました。より簡潔な表現で再試行してください。）",
        "guard_abort": "（モデルがツールを実行せずに完了と主張し続けたため中断しました。再試行してください。）",
    },
}


def t(key, _lang="en", **kwargs):
    table = _MESSAGES.get(_lang) or _MESSAGES["en"]
    template = table.get(key) or _MESSAGES["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template
