"""Real-time instant data providers (weather, FX, stocks/indices, precious metals, crypto, world time).

Zero external pip dependencies — uses public JSON/quote endpoints via the caller's `_fetch_html`
(automatically inheriting proxy detection and TTL caching) plus stdlib `zoneinfo`.
"""

import datetime as _dt
import json
import re
import urllib.parse
from zoneinfo import ZoneInfo


def _alias_map(groups):
    mapping = {}
    for value, aliases in groups:
        for alias in aliases:
            mapping[alias] = value
    return mapping


def _term_pattern(terms, *, alnum_boundary=False):
    parts = []
    for term in sorted(terms, key=len, reverse=True):
        esc = re.escape(term)
        if term.isascii():
            boundary = "[a-zA-Z0-9]" if alnum_boundary else "[a-zA-Z]"
            parts.append(rf"(?<!{boundary}){esc}(?!{boundary})")
        else:
            parts.append(esc)
    return re.compile("|".join(parts), re.I)


def _has_term(text, terms, *, alnum_boundary=False):
    low = (text or "").lower()
    words = set(re.findall(r"[a-z0-9&]+" if alnum_boundary else r"[a-z&]+", low))
    for term in terms:
        if term.isascii() and " " not in term:
            if term in words:
                return True
        elif term in low:
            return True
    return False


def _fetch_json(fetch_fn, url, timeout=8, **kwargs):
    raw = fetch_fn(url, timeout=timeout, **kwargs)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


_JA_MARKERS = ("為替", "円", "株価", "天気", "今何時", "現在時刻", "金価格", "銀価格")


def _query_lang(query):
    """Detect whether an instant-data query is Japanese, Chinese, or English."""
    if re.search(r"[\u3040-\u30ff]", query) or any(m in query for m in _JA_MARKERS):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", query):
        return "zh"
    return "en"


def _source_suffix(lang, source, updated="", time_labels=("更新时间", "updated", "更新")):
    if lang == "ja":
        return f"（{time_labels[2]}: {updated}、出典: {source}）" if updated else f"（出典: {source}）"
    if lang == "en":
        return f" ({time_labels[1]}: {updated}, source: {source})" if updated else f" (source: {source})"
    return f"（{time_labels[0]}：{updated}，来源：{source}）" if updated else f"（来源：{source}）"


def _strip_noise(text, cjk_terms, en_words):
    cleaned = text or ""
    for term in sorted(cjk_terms, key=len, reverse=True):
        cleaned = cleaned.replace(term, " ")
    cleaned = re.sub(r"未来\d*天", " ", cleaned)
    cleaned = re.sub(r"现在几点了?", " ", cleaned)
    cleaned = re.sub(
        r"\b(?:" + "|".join(re.escape(w) for w in sorted(en_words, key=len, reverse=True)) + r")\b",
        " ",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"[?？!！,，。、:：\-_/]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


# ---------- 1. World Clock (Zero-network stdlib zoneinfo) ----------

_CITY_TIMEZONES = _alias_map([
    (("北京", "Asia/Shanghai"), ("北京", "中国")),
    (("上海", "Asia/Shanghai"), ("上海",)),
    (("深圳", "Asia/Shanghai"), ("深圳",)),
    (("广州", "Asia/Shanghai"), ("广州",)),
    (("香港", "Asia/Hong_Kong"), ("香港",)),
    (("台北", "Asia/Taipei"), ("台北", "台湾")),
    (("东京", "Asia/Tokyo"), ("东京", "日本")),
    (("大阪", "Asia/Tokyo"), ("大阪",)),
    (("首尔", "Asia/Seoul"), ("首尔", "韩国")),
    (("新加坡", "Asia/Singapore"), ("新加坡",)),
    (("曼谷", "Asia/Bangkok"), ("曼谷",)),
    (("吉隆坡", "Asia/Kuala_Lumpur"), ("吉隆坡",)),
    (("悉尼", "Asia/Sydney"), ("悉尼",)),
    (("墨尔本", "Asia/Melbourne"), ("墨尔本",)),
    (("奥克兰", "Pacific/Auckland"), ("奥克兰",)),
    (("伦敦", "Europe/London"), ("伦敦", "英国")),
    (("巴黎", "Europe/Paris"), ("巴黎", "法国")),
    (("柏林", "Europe/Berlin"), ("柏林", "德国")),
    (("苏黎世", "Europe/Zurich"), ("苏黎世",)),
    (("莫斯科", "Europe/Moscow"), ("莫斯科",)),
    (("迪拜", "Asia/Dubai"), ("迪拜",)),
    (("纽约", "America/New_York"), ("纽约", "美东")),
    (("华盛顿", "America/New_York"), ("华盛顿",)),
    (("波士顿", "America/New_York"), ("波士顿",)),
    (("芝加哥", "America/Chicago"), ("芝加哥",)),
    (("洛杉矶", "America/Los_Angeles"), ("洛杉矶", "美西")),
    (("旧金山", "America/Los_Angeles"), ("旧金山", "硅谷")),
    (("西雅图", "America/Los_Angeles"), ("西雅图",)),
    (("温哥华", "America/Vancouver"), ("温哥华",)),
    (("多伦多", "America/Toronto"), ("多伦多",)),
    (("Beijing", "Asia/Shanghai"), ("beijing",)),
    (("Shanghai", "Asia/Shanghai"), ("shanghai",)),
    (("Hong Kong", "Asia/Hong_Kong"), ("hong kong",)),
    (("Taipei", "Asia/Taipei"), ("taipei",)),
    (("Tokyo", "Asia/Tokyo"), ("tokyo",)),
    (("Seoul", "Asia/Seoul"), ("seoul",)),
    (("Singapore", "Asia/Singapore"), ("singapore",)),
    (("Sydney", "Asia/Sydney"), ("sydney",)),
    (("London", "Europe/London"), ("london",)),
    (("Paris", "Europe/Paris"), ("paris",)),
    (("Berlin", "Europe/Berlin"), ("berlin",)),
    (("Dubai", "Asia/Dubai"), ("dubai",)),
    (("New York", "America/New_York"), ("new york",)),
    (("Los Angeles", "America/Los_Angeles"), ("los angeles",)),
    (("San Francisco", "America/Los_Angeles"), ("san francisco",)),
    (("Seattle", "America/Los_Angeles"), ("seattle",)),
    (("Chicago", "America/Chicago"), ("chicago",)),
    (("Toronto", "America/Toronto"), ("toronto",)),
    (("Vancouver", "America/Vancouver"), ("vancouver",)),
    (("UTC", "UTC"), ("utc",)),
    (("GMT", "UTC"), ("gmt",)),
    (("東京", "Asia/Tokyo"), ("東京",)),
    (("京都", "Asia/Tokyo"), ("京都",)),
    (("札幌", "Asia/Tokyo"), ("札幌",)),
    (("福岡", "Asia/Tokyo"), ("福岡",)),
    (("名古屋", "Asia/Tokyo"), ("名古屋",)),
    (("横浜", "Asia/Tokyo"), ("横浜",)),
    (("ニューヨーク", "America/New_York"), ("ニューヨーク",)),
    (("ロンドン", "Europe/London"), ("ロンドン",)),
    (("パリ", "Europe/Paris"), ("パリ",)),
    (("ベルリン", "Europe/Berlin"), ("ベルリン",)),
    (("ソウル", "Asia/Seoul"), ("ソウル",)),
    (("シンガポール", "Asia/Singapore"), ("シンガポール",)),
    (("シドニー", "Asia/Sydney"), ("シドニー",)),
    (("ロサンゼルス", "America/Los_Angeles"), ("ロサンゼルス",)),
    (("サンフランシスコ", "America/Los_Angeles"), ("サンフランシスコ",)),
    (("シアトル", "America/Los_Angeles"), ("シアトル",)),
    (("バンクーバー", "America/Vancouver"), ("バンクーバー",)),
    (("トロント", "America/Toronto"), ("トロント",)),
    (("ドバイ", "Asia/Dubai"), ("ドバイ",)),
])

_TIME_TERMS = (
    "几点", "当地时间", "现在时间", "世界时间", "时差",
    "今何時", "何時", "現在時刻", "現地時間", "時刻", "時差",
    "current time", "time in", "what time",
)


def _try_world_time(query):
    if not _has_term(query, _TIME_TERMS):
        return None
    low = query.lower()
    lang = _query_lang(query)
    for key in sorted(_CITY_TIMEZONES, key=len, reverse=True):
        if key in low:
            label, tz_name = _CITY_TIMEZONES[key]
            now = _dt.datetime.now(ZoneInfo(tz_name))
            z = now.strftime("%z")
            utc_off = f"UTC{z[:3]}:{z[3:]}"
            ts = now.strftime("%Y-%m-%d %H:%M:%S")
            day = now.strftime("%A")
            if lang == "ja":
                return f"現在時刻（{label} / {tz_name}）：{ts}（{utc_off}、{day}）"
            if lang == "en":
                return f"Current time ({label} / {tz_name}): {ts} ({utc_off}, {day})"
            return f"实时世界时间（{label} / {tz_name}）：{ts}（{utc_off}，{day}）"
    return None


# ---------- 2. Real-Time Currency Conversion (open.er-api.com) ----------

_CURRENCY_INFO = (
    ("CNY", "人民币", ("人民币", "rmb", "cny", "元人民币", "人民元")),
    ("USD", "美元", ("美元", "美金", "美刀", "usd", "米ドル", "ドル")),
    ("HKD", "港币", ("港币", "港元", "hkd", "香港ドル")),
    ("SGD", "新加坡元", ("新加坡元", "新币", "新元", "坡币", "sgd", "シンガポールドル")),
    ("JPY", "日元", ("日元", "日币", "jpy", "日本円", "円")),
    ("EUR", "欧元", ("欧元", "eur", "ユーロ")),
    ("GBP", "英镑", ("英镑", "gbp", "英ポンド", "ポンド")),
    ("TWD", "新台币", ("新台币", "台币", "twd", "台湾ドル")),
    ("KRW", "韩元", ("韩元", "韩币", "krw", "韓国ウォン", "ウォン")),
    ("AUD", "澳元", ("澳元", "澳币", "aud", "豪ドル", "オーストラリアドル")),
    ("CAD", "加元", ("加元", "加币", "cad", "カナダドル")),
    ("CHF", "瑞士法郎", ("瑞士法郎", "瑞郎", "chf", "スイスフラン")),
    ("NZD", "新西兰元", ("新西兰元", "纽币", "nzd", "ニュージーランドドル")),
    ("THB", "泰铢", ("泰铢", "thb", "タイバーツ", "バーツ")),
    ("MYR", "马来西亚林吉特", ("马来西亚林吉特", "林吉特", "马币", "myr", "リンギット")),
    ("MOP", "澳门元", ("澳门元", "澳门币", "mop")),
    ("VND", "越南盾", ("越南盾", "vnd", "ベトナムドン")),
    ("INR", "印度卢比", ("印度卢比", "卢比", "inr", "インドルピー")),
    ("RUB", "俄罗斯卢布", ("卢布", "俄罗斯卢布", "rub", "ルーブル")),
    ("AED", "迪拉姆", ("迪拉姆", "aed", "ディルハム")),
    ("PHP", "菲律宾比索", ("菲律宾比索", "比索", "php", "ペソ")),
    ("IDR", "印尼盾", ("印尼盾", "idr", "ルピア")),
)
_CURRENCY_ALIASES = _alias_map([(code, aliases) for code, _, aliases in _CURRENCY_INFO])
_CURRENCY_LABELS = {code: label for code, label, _ in _CURRENCY_INFO}
_CUR_TOKEN_RE = _term_pattern(_CURRENCY_ALIASES)
_FX_HINT_TERMS = (
    "汇率", "兑换", "换算", "折合", "等于", "能换", "可换", "换", "兑",
    "為替", "レート", "換算", "両替", "いくら", "何円",
    "to", "in", "rate", "exchange", "convert",
)
_FX_RATE_ONLY_TERMS = ("汇率", "為替", "レート", "exchange rate")


def _try_currency(query, fetch_fn):
    matches = list(_CUR_TOKEN_RE.finditer(query))
    codes = list(dict.fromkeys(
        code for m in matches if (code := _CURRENCY_ALIASES.get(m.group(0).lower()))
    ))
    if len(codes) < 2 and not (len(codes) == 1 and _has_term(query, _FX_RATE_ONLY_TERMS)):
        return None
    lang = _query_lang(query)
    if len(codes) == 1:
        src = codes[0]
        default_dst = {"ja": "JPY", "en": "USD"}.get(lang, "CNY")
        fallback_dst = "EUR" if lang == "en" else "USD"
        dst = default_dst if src != default_dst else fallback_dst
    else:
        if not _has_term(query, _FX_HINT_TERMS) and not re.search(r"\d", query):
            return None
        src, dst = codes[0], codes[1]

    amount = 1.0
    first_pos = matches[0].start()
    num_hits = re.findall(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|千|亿|億)?", query[:first_pos]) or re.findall(
        r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|千|亿|億)?", query
    )
    if num_hits:
        raw_num, unit = num_hits[-1]
        try:
            scale = {"千": 1_000, "万": 10_000, "亿": 100_000_000, "億": 100_000_000}.get(unit, 1)
            amount = float(raw_num.replace(",", "")) * scale
        except ValueError:
            amount = 1.0

    data = _fetch_json(fetch_fn, f"https://open.er-api.com/v6/latest/{src}")
    rate = ((data or {}).get("rates") or {}).get(dst) if isinstance(data, dict) else None
    if not isinstance(rate, (int, float)):
        return None
    converted = amount * rate
    updated = (data.get("time_last_update_utc") or "").replace(" +0000", " UTC")
    amt_str = f"{amount:g}" if amount == int(amount) else f"{amount:,.4f}".rstrip("0").rstrip(".")
    tail = _source_suffix(lang, "open.er-api.com", updated)
    if lang == "ja":
        return f"リアルタイム為替換算：{amt_str} {src} ≈ {converted:,.2f} {dst}、参考レート 1 {src} = {rate:.4f} {dst}{tail}"
    if lang == "en":
        return f"Live FX conversion: {amt_str} {src} ≈ {converted:,.2f} {dst}, reference rate 1 {src} = {rate:.4f} {dst}{tail}"
    src_lbl, dst_lbl = _CURRENCY_LABELS.get(src, src), _CURRENCY_LABELS.get(dst, dst)
    return (
        f"实时汇率换算：{amt_str} {src}（{src_lbl}）≈ {converted:,.2f} {dst}（{dst_lbl}），"
        f"当前参考汇率 1 {src} = {rate:.4f} {dst}{tail}"
    )


# ---------- 3. Precious Metals: Gold & Silver (api.gold-api.com) ----------

_GOLD_TERMS = ("金价", "黄金价格", "黄金行情", "国际金价", "现货黄金", "今日黄金", "黄金多少钱",
               "金価格", "金相場", "ゴールド価格", "ゴールド相場", "今日の金", "gold price", "xau", "xauusd")
_SILVER_TERMS = ("银价", "白银价格", "白银行情", "现货白银", "白银多少钱",
                 "銀価格", "銀相場", "シルバー価格", "silver price", "xag", "xagusd")


def _try_precious_metal(query, fetch_fn):
    is_gold = _has_term(query, _GOLD_TERMS)
    is_silver = _has_term(query, _SILVER_TERMS)
    if not (is_gold or is_silver):
        return None
    lang = _query_lang(query)
    sym = "XAU" if is_gold else "XAG"
    data = _fetch_json(fetch_fn, f"https://api.gold-api.com/price/{sym}")
    try:
        price_oz = float(data["price"])
    except Exception:
        return None
    local_part = ""
    if lang == "en":
        local_part = f" (~${price_oz / 31.1034768:,.2f} USD/g)"
    else:
        fx_data = _fetch_json(fetch_fn, "https://open.er-api.com/v6/latest/USD", timeout=6)
        if isinstance(fx_data, dict):
            try:
                rates = fx_data.get("rates") or {}
                if lang == "ja" and float(rates.get("JPY") or 0) > 0:
                    local_part = f"（約 ¥{price_oz * float(rates['JPY']) / 31.1034768:,.0f} 円/g）"
                elif lang != "ja" and float(rates.get("CNY") or 0) > 0:
                    local_part = f"（约合 ¥{price_oz * float(rates['CNY']) / 31.1034768:.2f} 元/克）"
            except Exception:
                pass
    tail = _source_suffix(lang, "gold-api.com", data.get("updatedAt") or "")
    if lang == "ja":
        name = "国際スポット金（XAU）" if is_gold else "国際スポット銀（XAG）"
        return f"リアルタイム貴金属価格：{name} 現在 ${price_oz:,.2f} USD/トロイオンス{local_part}{tail}"
    if lang == "en":
        name = "Spot Gold (XAU)" if is_gold else "Spot Silver (XAG)"
        return f"Live precious metal quote: {name} ${price_oz:,.2f} USD/troy oz{local_part}{tail}"
    name = "国际现货黄金（XAU）" if is_gold else "国际现货白银（XAG）"
    return f"实时贵金属行情：{name}当前价格 ${price_oz:,.2f} 美元/盎司{local_part}{tail}"


# ---------- 4. Cryptocurrency (CoinGecko + Binance fallback) ----------

_CRYPTO_MAP = _alias_map([
    (("bitcoin", "BTC", "BTCUSDT"), ("比特币", "大饼", "ビットコイン", "btc", "bitcoin")),
    (("ethereum", "ETH", "ETHUSDT"), ("以太坊", "以太币", "イーサリアム", "eth", "ethereum")),
    (("solana", "SOL", "SOLUSDT"), ("solana", "ソラナ", "sol")),
    (("dogecoin", "DOGE", "DOGEUSDT"), ("狗狗币", "ドージコイン", "doge", "dogecoin")),
    (("ripple", "XRP", "XRPUSDT"), ("瑞波币", "リップル", "xrp")),
    (("binancecoin", "BNB", "BNBUSDT"), ("币安币", "bnb")),
    (("the-open-network", "TON", "TONUSDT"), ("ton",)),
    (("sui", "SUI", "SUIUSDT"), ("sui",)),
    (("cardano", "ADA", "ADAUSDT"), ("ada",)),
    (("litecoin", "LTC", "LTCUSDT"), ("莱特币", "ライトコイン", "ltc")),
    (("tether", "USDT", ""), ("usdt", "泰达币", "テザー")),
])
_CRYPTO_TOKEN_RE = _term_pattern(_CRYPTO_MAP, alnum_boundary=True)
_PRICE_HINT_TERMS = (
    "价格", "多少", "行情", "走势", "币价", "今天", "现在", "最新", "美元", "人民币",
    "価格", "いくら", "相場", "現在", "今日", "最新", "円", "ドル", "仮想通貨", "暗号資産",
    "price", "usd", "jpy", "value", "worth", "now", "today",
)


def _try_crypto(query, fetch_fn):
    m = _CRYPTO_TOKEN_RE.search(query)
    if not m or (not _has_term(query, _PRICE_HINT_TERMS) and len(query.strip()) > 16):
        return None
    cg_id, ticker, binance_sym = _CRYPTO_MAP[m.group(0).lower()]
    lang = _query_lang(query)

    data = _fetch_json(
        fetch_fn,
        f"https://api.coingecko.com/api/v3/simple/price?ids={cg_id}&vs_currencies=usd,cny,jpy&include_24hr_change=true",
    )
    if isinstance(data, dict):
        try:
            info = data.get(cg_id) or {}
            usd, cny, jpy, chg = info.get("usd"), info.get("cny"), info.get("jpy"), info.get("usd_24h_change")
            if isinstance(usd, (int, float)):
                tail = _source_suffix(lang, "CoinGecko")
                if lang == "ja":
                    chg_s = f"、24時間変動 {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                    ext_s = f"（約 ¥{jpy:,.0f} JPY）" if isinstance(jpy, (int, float)) else ""
                    return f"リアルタイム暗号資産価格：{ticker} 現在 ${usd:,.2f} USD{ext_s}{chg_s}{tail}"
                if lang == "en":
                    chg_s = f", 24h change {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                    return f"Live crypto quote: {ticker} ${usd:,.2f} USD{chg_s}{tail}"
                chg_s = f"，24h 涨跌 {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                extras = ([f"¥{cny:,.2f} CNY"] if isinstance(cny, (int, float)) else []) + (
                    [f"¥{jpy:,.0f} JPY"] if isinstance(jpy, (int, float)) else []
                )
                ext_s = f"（约 {' / '.join(extras)}）" if extras else ""
                return f"实时加密货币行情：{ticker} 当前价格 ${usd:,.2f} USD{ext_s}{chg_s}{tail}"
        except Exception:
            pass

    if binance_sym:
        bdata = _fetch_json(fetch_fn, f"https://api.binance.com/api/v3/ticker/24hr?symbol={binance_sym}")
        if isinstance(bdata, dict):
            try:
                price, pct = float(bdata["lastPrice"]), float(bdata["priceChangePercent"])
                tail = _source_suffix(lang, "Binance")
                if lang == "ja":
                    return f"リアルタイム暗号資産価格：{ticker} 現在 ${price:,.2f} USDT、24時間変動 {pct:+.2f}%{tail}"
                if lang == "en":
                    return f"Live crypto quote: {ticker} ${price:,.2f} USDT, 24h change {pct:+.2f}%{tail}"
                return f"实时加密货币行情：{ticker} 当前价格 ${price:,.2f} USDT，24h 涨跌 {pct:+.2f}%{tail}"
            except Exception:
                pass
    return None


# ---------- 5. Global Stocks, ETFs & Market Indices (Tencent Finance qt.gtimg.cn) ----------

_KNOWN_QUOTES = _alias_map([
    ("sh000001", ("上证指数", "上证", "沪指", "大盘", "a股大盘", "上海総合", "上海総合指数")),
    ("sz399001", ("深证成指", "深成指")),
    ("sz399006", ("创业板指", "创业板")),
    ("sh000300", ("沪深300",)),
    ("sh000688", ("科创50",)),
    ("hkHSI", ("恒生指数", "恒指", "港股大盘", "hsi", "ハンセン指数")),
    ("hkHSTECH", ("恒生科技", "恒生科技指数")),
    ("usIXIC", ("纳斯达克", "纳指", "nasdaq", "ixic", "ナスダック")),
    ("usDJI", ("道琼斯", "道指", "dow jones", "dji", "ダウ", "ダウ平均")),
    ("usINX", ("标普500", "标普", "s&p 500", "s&p500", "sp500")),
    ("usUSO", ("油价", "原油", "国际油价", "wti", "oil price")),
    ("usAAPL", ("苹果", "apple", "aapl", "アップル")),
    ("usNVDA", ("英伟达", "nvidia", "nvda", "エヌビディア")),
    ("usTSLA", ("特斯拉", "tesla", "tsla", "テスラ")),
    ("usMSFT", ("微软", "microsoft", "msft", "マイクロソフト")),
    ("usGOOGL", ("谷歌", "google", "alphabet", "googl", "グーグル")),
    ("usAMZN", ("亚马逊", "amazon", "amzn", "アマゾン")),
    ("usMETA", ("meta", "脸书", "メタ")),
    ("usTSM", ("台积电", "tsmc")),
    ("usAMD", ("amd",)),
    ("usINTC", ("英特尔", "intel", "インテル")),
    ("usNFLX", ("奈飞", "netflix", "ネットフリックス")),
    ("usPDD", ("拼多多", "pdd")),
    ("usJD", ("京东",)),
    ("usBIDU", ("百度",)),
    ("usNIO", ("蔚来",)),
    ("hk00700", ("腾讯", "腾讯控股", "tencent", "テンセント")),
    ("hk09988", ("阿里巴巴", "阿里", "アリババ")),
    ("usBABA", ("alibaba", "baba")),
    ("hk03690", ("美团",)),
    ("hk01810", ("小米",)),
    ("hk09999", ("网易",)),
    ("sz002594", ("比亚迪",)),
    ("sh600519", ("茅台", "贵州茅台")),
    ("sz300750", ("宁德时代",)),
    ("sh601318", ("中国平安",)),
    ("sh600036", ("招商银行",)),
    ("sh601398", ("工商银行",)),
    ("sz000858", ("五粮液",)),
    ("sh688981", ("中芯国际",)),
    ("usTM", ("トヨタ", "トヨタ自動車", "toyota")),
    ("usSONY", ("ソニー", "sony")),
    ("usHMC", ("ホンダ", "honda")),
])
_INDEX_CODES = frozenset({"sh000001", "sz399001", "sz399006", "sh000300", "sh000688", "hkHSI", "hkHSTECH", "usIXIC", "usDJI", "usINX"})
_STOCK_HINT_TERMS = (
    "股价", "股票", "行情", "涨跌", "市值", "收盘", "开盘", "指数", "大盘", "油价", "原油", "a股", "港股", "美股",
    "株価", "株式", "相場", "終値", "始値", "時価総額", "米国株", "日本株",
    "stock", "share price", "ticker", "quote", "market cap", "index", "nasdaq", "sp500", "s&p",
    "上证指数", "深证成指", "创业板指", "沪深300", "科创50", "恒生指数", "恒生科技",
    "纳斯达克", "纳指", "道琼斯", "标普500", "ナスダック", "ダウ平均", "ハンセン指数", "上海総合", "s&p 500", "dow jones",
)
_STOCK_STOP_CJK = (
    "现在", "今天", "当前", "目前", "最新", "查一下", "查询", "看看", "请问", "多少钱", "多少", "怎么样", "如何",
    "的", "吗", "呢", "股价", "股票", "行情", "走势", "涨跌", "市值", "价格", "收盘价", "美股", "港股", "a股", "A股",
)
_STOCK_STOP_EN = ("stock", "share", "price", "quote", "ticker", "today", "now", "current", "what", "is", "the")


def _format_gtimg_quote(code, raw, is_ja=False, lang=None):
    if not raw or '="' not in raw:
        return None
    lang = ("ja" if is_ja else "zh") if lang is None else lang
    for line in raw.splitlines():
        if '="' not in line:
            continue
        parts = line.split('="', 1)[1].rstrip('";').split("~")
        if len(parts) < 35:
            continue
        name, sym, cur, prev, open_p = (parts[i].strip() for i in (1, 2, 3, 4, 5))
        ts, chg, pct, hi, lo = (parts[i].strip() for i in (30, 31, 32, 33, 34))
        if not name or not cur or cur in ("0", "0.00", "0.000"):
            continue
        pt_lbl = "点" if lang == "zh" else " pt"
        if code in _INDEX_CODES:
            unit = pt_lbl
        elif code.startswith(("sh", "sz", "bj")):
            unit = " CNY"
        elif code.startswith("hk"):
            unit = " HKD"
        elif code.startswith("us"):
            unit = " USD"
        else:
            unit = ""
        sign = "+" if chg and not chg.startswith(("-", "+")) and chg not in ("0", "0.00", "0.000") else ""
        src = "腾讯财经" if lang == "zh" else "Tencent Finance"
        tail = _source_suffix(lang, src, ts, time_labels=("行情时间", "time", "時刻"))
        if lang == "ja":
            return (
                f"リアルタイム株価・指数：{sym} 現在 {cur}{unit}、前日比 {sign}{chg}（{sign}{pct}%）、"
                f"始値 {open_p} / 前日終値 {prev} / 高値 {hi} / 安値 {lo}{tail}"
            )
        if lang == "en":
            return (
                f"Live market quote: {sym} last {cur}{unit}, change {sign}{chg} ({sign}{pct}%), "
                f"open {open_p} / prev close {prev} / high {hi} / low {lo}{tail}"
            )
        return (
            f"实时行情：{name}（{sym}）最新 {cur}{unit}，涨跌 {sign}{chg}（{sign}{pct}%），"
            f"今开 {open_p} / 昨收 {prev} / 最高 {hi} / 最低 {lo}{tail}"
        )
    return None


def _resolve_gtimg_code(query, fetch_fn):
    low = query.lower()
    for key in sorted(_KNOWN_QUOTES, key=len, reverse=True):
        if key.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", low):
                return _KNOWN_QUOTES[key]
        elif key in query:
            return _KNOWN_QUOTES[key]
    m6 = re.search(r"(?<!\d)([036]\d{5})(?!\d)", query)
    if m6:
        digits = m6.group(1)
        return ("sh" if digits.startswith("6") else "sz") + digits
    m5 = re.search(r"(?<!\d)(0\d{4})(?!\d)", query)
    if m5:
        return "hk" + m5.group(1)
    cleaned = _strip_noise(query, _STOCK_STOP_CJK, _STOCK_STOP_EN)
    if not cleaned or len(cleaned) > 24:
        return None
    sb_raw = fetch_fn(
        "https://smartbox.gtimg.cn/s3/?v=2&t=all&c=1&q=" + urllib.parse.quote(cleaned),
        timeout=6,
        use_proxy=False,
    )
    if not sb_raw or '="' not in sb_raw:
        return None
    val = sb_raw.split('="', 1)[1].rstrip('";')
    if not val or val == "N":
        return None
    for entry in val.split("^"):
        fields = entry.split("~")
        if len(fields) < 5:
            continue
        mkt, sym = fields[0].strip().lower(), fields[1].strip().split(".")[0]
        if mkt in ("sh", "sz", "bj", "hk"):
            return mkt + sym
        if mkt == "us" and sym:
            return "us" + sym.upper()
    return None


def _try_stock_or_index(query, fetch_fn):
    if not _has_term(query, _STOCK_HINT_TERMS, alnum_boundary=True):
        return None
    code = _resolve_gtimg_code(query, fetch_fn)
    if not code:
        return None
    raw = fetch_fn(f"https://qt.gtimg.cn/q={code}", timeout=6, use_proxy=False)
    return _format_gtimg_quote(code, raw, lang=_query_lang(query))


# ---------- 6. Real-Time Global Weather (wttr.in) ----------

_WEATHER_TERMS = (
    "天气", "气温", "温度", "几度", "下雨", "降雪", "预报",
    "天気", "気温", "降水確率", "何度", "予報",
    "weather", "forecast", "temperature",
)
_WEATHER_STOP_CJK = (
    "几点了", "几点", "当地时间", "世界时间", "时间", "顺便", "以及", "还有",
    "现在", "今天", "今日", "明天", "明日", "后天", "当前", "目前", "实时", "最近", "这几天", "一周",
    "查一下", "查查", "查询", "看看", "告诉我", "请问", "帮我",
    "怎么样", "如何", "好不好", "冷不冷", "热不热", "会下雨吗", "下雨吗", "多少度", "几度",
    "天气预报", "天气状况", "天气情况", "天气", "气温", "温度", "预报", "的", "掉", "吗", "呢", "啊", "呀",
    "今何時", "何時", "現在時刻", "現地時間", "時刻", "時間", "時差", "あと",
    "金価格", "銀価格", "株価", "為替", "それと", "また",
    "天気予報", "天気状況", "天気", "気温", "最高気温", "最低気温", "降水確率", "何度",
    "現在", "今の", "今", "今日", "明日", "明後日", "教えて", "調べて", "ください",
    "ですか", "ますか", "どう", "は", "の", "と", "について",
)
_WEATHER_STOP_EN = (
    "what's", "whats", "what", "is", "the", "current", "today's", "todays", "today", "tomorrow's", "tomorrows",
    "tomorrow", "now", "time", "clock", "and", "weather", "forecast", "temperature", "in", "for", "at", "like", "how",
)


def _extract_weather_city(query):
    city = _strip_noise(query, _WEATHER_STOP_CJK, _WEATHER_STOP_EN)
    return city if 1 <= len(city) <= 32 else ""


def _try_weather(query, fetch_fn):
    if not _has_term(query, _WEATHER_TERMS):
        return None
    lang = _query_lang(query)
    city = _extract_weather_city(query)
    if not city:
        if lang == "ja":
            return "天気確認：都市名が指定されていないため天気データは未取得です。天気を創作せず、どの都市の天気を知りたいか日本語で一文だけ尋ねてください。"
        if lang == "en":
            return "Weather clarification: no city was specified, so no weather data was fetched. Do not fabricate weather; ask in one sentence which city the user wants to check, without listing links."
        return "实时天气提示：未提供城市名称，未查询到任何天气数据。严禁编造天气，请只用一句话询问用户想查询哪个城市的天气，不要列网站链接。"
    lang_param = lang if lang in ("ja", "zh") else "en"
    data = _fetch_json(fetch_fn, f"https://wttr.in/{urllib.parse.quote(city)}?format=j1&lang={lang_param}")
    if not isinstance(data, dict):
        return None
    try:
        cc = (data.get("current_condition") or [{}])[0]
        temp = cc.get("temp_C")
        if temp is None:
            return None
        feels, hum, wind = cc.get("FeelsLikeC", temp), cc.get("humidity", ""), cc.get("windspeedKmph", "")
        desc_list = (cc.get("weatherDesc") if lang == "en" else (cc.get(f"lang_{lang_param}") or cc.get("lang_zh") or cc.get("weatherDesc"))) or [{}]
        desc = (desc_list[0].get("value") or "").strip() if desc_list else ""
        area_info = (data.get("nearest_area") or [{}])[0]
        area = ((area_info.get("areaName") or [{}])[0].get("value") or "").strip()
        country = ((area_info.get("country") or [{}])[0].get("value") or "").strip()
        loc_detail = f" / {area}, {country}" if area and country else ""
        days = data.get("weather") or []
        labels = ("Today", "Tomorrow") if lang == "en" else ("今日", "明日")
        day_parts = [f"{labels[i]} {days[i].get('mintempC')}°C ~ {days[i].get('maxtempC')}°C" for i in range(min(2, len(days)))]
        tail = _source_suffix(lang, "wttr.in")
        if lang == "en":
            day_str = "; " + ", ".join(day_parts) if day_parts else ""
            return f"Live weather ({city}{loc_detail}): currently {temp}°C (feels like {feels}°C), {desc or 'unknown'}, humidity {hum}%, wind {wind} km/h{day_str}{tail}"
        if lang == "ja":
            day_str = "、" + "、".join(day_parts) if day_parts else ""
            return f"リアルタイム天気（{city}{loc_detail}）：現在 {temp}°C（体感 {feels}°C）、{desc or '不明'}、湿度 {hum}%、風速 {wind} km/h{day_str}{tail}"
        day_str = "；" + "，".join(day_parts) if day_parts else ""
        return f"实时天气（{city}{loc_detail}）：当前 {temp}°C（体感 {feels}°C），{desc or '未知'}，湿度 {hum}%，风速 {wind} km/h{day_str}{tail}"
    except Exception:
        return None


# ---------- Unified Entry Point ----------

def fetch_instant_answer(query, fetch_fn):
    """Attempt to resolve one or more real-time intents directly from structured public data sources."""
    q = (query or "").strip()
    if not q:
        return None
    answers = []
    for provider in (
        lambda: _try_world_time(q),
        lambda: _try_currency(q, fetch_fn),
        lambda: _try_precious_metal(q, fetch_fn),
        lambda: _try_crypto(q, fetch_fn),
        lambda: _try_stock_or_index(q, fetch_fn),
        lambda: _try_weather(q, fetch_fn),
    ):
        try:
            ans = provider()
            if ans and ans not in answers:
                answers.append(ans)
        except Exception:
            continue
    return "\n".join(answers) if answers else None
