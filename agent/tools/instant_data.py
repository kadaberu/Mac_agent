"""Real-time instant data providers (weather, FX, stocks/indices, precious metals, crypto, world time).

Zero external pip dependencies — uses public JSON/quote endpoints via the caller's `_fetch_html`
(automatically inheriting proxy detection and TTL caching) plus stdlib `zoneinfo`.
"""

import datetime as _dt
import json
import re
import urllib.parse
from zoneinfo import ZoneInfo

# ---------- 1. World Clock (Zero-network stdlib zoneinfo) ----------

_CITY_TIMEZONES = {
    "北京": ("北京", "Asia/Shanghai"),
    "上海": ("上海", "Asia/Shanghai"),
    "深圳": ("深圳", "Asia/Shanghai"),
    "广州": ("广州", "Asia/Shanghai"),
    "中国": ("北京", "Asia/Shanghai"),
    "香港": ("香港", "Asia/Hong_Kong"),
    "台北": ("台北", "Asia/Taipei"),
    "台湾": ("台北", "Asia/Taipei"),
    "东京": ("东京", "Asia/Tokyo"),
    "大阪": ("大阪", "Asia/Tokyo"),
    "日本": ("东京", "Asia/Tokyo"),
    "首尔": ("首尔", "Asia/Seoul"),
    "韩国": ("首尔", "Asia/Seoul"),
    "新加坡": ("新加坡", "Asia/Singapore"),
    "曼谷": ("曼谷", "Asia/Bangkok"),
    "吉隆坡": ("吉隆坡", "Asia/Kuala_Lumpur"),
    "悉尼": ("悉尼", "Australia/Sydney"),
    "墨尔本": ("墨尔本", "Australia/Melbourne"),
    "奥克兰": ("奥克兰", "Pacific/Auckland"),
    "伦敦": ("伦敦", "Europe/London"),
    "英国": ("伦敦", "Europe/London"),
    "巴黎": ("巴黎", "Europe/Paris"),
    "法国": ("巴黎", "Europe/Paris"),
    "柏林": ("柏林", "Europe/Berlin"),
    "德国": ("柏林", "Europe/Berlin"),
    "苏黎世": ("苏黎世", "Europe/Zurich"),
    "莫斯科": ("莫斯科", "Europe/Moscow"),
    "迪拜": ("迪拜", "Asia/Dubai"),
    "纽约": ("纽约", "America/New_York"),
    "美东": ("纽约", "America/New_York"),
    "华盛顿": ("华盛顿", "America/New_York"),
    "波士顿": ("波士顿", "America/New_York"),
    "芝加哥": ("芝加哥", "America/Chicago"),
    "洛杉矶": ("洛杉矶", "America/Los_Angeles"),
    "旧金山": ("旧金山", "America/Los_Angeles"),
    "硅谷": ("旧金山", "America/Los_Angeles"),
    "西雅图": ("西雅图", "America/Los_Angeles"),
    "美西": ("洛杉矶", "America/Los_Angeles"),
    "温哥华": ("温哥华", "America/Vancouver"),
    "多伦多": ("多伦多", "America/Toronto"),
    "beijing": ("Beijing", "Asia/Shanghai"),
    "shanghai": ("Shanghai", "Asia/Shanghai"),
    "hong kong": ("Hong Kong", "Asia/Hong_Kong"),
    "taipei": ("Taipei", "Asia/Taipei"),
    "tokyo": ("Tokyo", "Asia/Tokyo"),
    "seoul": ("Seoul", "Asia/Seoul"),
    "singapore": ("Singapore", "Asia/Singapore"),
    "sydney": ("Sydney", "Australia/Sydney"),
    "london": ("London", "Europe/London"),
    "paris": ("Paris", "Europe/Paris"),
    "berlin": ("Berlin", "Europe/Berlin"),
    "dubai": ("Dubai", "Asia/Dubai"),
    "new york": ("New York", "America/New_York"),
    "los angeles": ("Los Angeles", "America/Los_Angeles"),
    "san francisco": ("San Francisco", "America/Los_Angeles"),
    "seattle": ("Seattle", "America/Los_Angeles"),
    "chicago": ("Chicago", "America/Chicago"),
    "toronto": ("Toronto", "America/Toronto"),
    "vancouver": ("Vancouver", "America/Vancouver"),
    "utc": ("UTC", "UTC"),
    "gmt": ("GMT", "UTC"),
    "東京": ("東京", "Asia/Tokyo"),
    "京都": ("京都", "Asia/Tokyo"),
    "札幌": ("札幌", "Asia/Tokyo"),
    "福岡": ("福岡", "Asia/Tokyo"),
    "名古屋": ("名古屋", "Asia/Tokyo"),
    "横浜": ("横浜", "Asia/Tokyo"),
    "ニューヨーク": ("ニューヨーク", "America/New_York"),
    "ロンドン": ("ロンドン", "Europe/London"),
    "パリ": ("パリ", "Europe/Paris"),
    "ベルリン": ("ベルリン", "Europe/Berlin"),
    "ソウル": ("ソウル", "Asia/Seoul"),
    "シンガポール": ("シンガポール", "Asia/Singapore"),
    "シドニー": ("シドニー", "Australia/Sydney"),
    "ロサンゼルス": ("ロサンゼルス", "America/Los_Angeles"),
    "サンフランシスコ": ("サンフランシスコ", "America/Los_Angeles"),
    "シアトル": ("シアトル", "America/Los_Angeles"),
    "バンクーバー": ("バンクーバー", "America/Vancouver"),
    "トロント": ("トロント", "America/Toronto"),
    "ドバイ": ("ドバイ", "Asia/Dubai"),
}

_TIME_QUERY_RE = re.compile(
    r"几点|当地时间|现在时间|世界时间|时差|今何時|何時|現在時刻|現地時間|時刻|時差|"
    r"\b(?:current\s+time|time\s+in|what\s+time)\b",
    re.I,
)


def _query_lang(query):
    """Detect whether an instant-data query is Japanese, Chinese, or English."""
    if _JA_SCRIPT_RE.search(query):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", query):
        return "zh"
    return "en"


def _try_world_time(query):
    if not _TIME_QUERY_RE.search(query):
        return None
    low = query.lower()
    lang = _query_lang(query)
    for key in sorted(_CITY_TIMEZONES, key=len, reverse=True):
        if key in low:
            label, tz_name = _CITY_TIMEZONES[key]
            now = _dt.datetime.now(ZoneInfo(tz_name))
            utc_off = f"UTC{now.strftime('%z')[:3]}:{now.strftime('%z')[3:]}"
            if lang == "ja":
                return f"現在時刻（{label} / {tz_name}）：{now.strftime('%Y-%m-%d %H:%M:%S')}（{utc_off}、{now.strftime('%A')}）"
            if lang == "en":
                return f"Current time ({label} / {tz_name}): {now.strftime('%Y-%m-%d %H:%M:%S')} ({utc_off}, {now.strftime('%A')})"
            return (
                f"实时世界时间（{label} / {tz_name}）："
                f"{now.strftime('%Y-%m-%d %H:%M:%S')}（{utc_off}，{now.strftime('%A')}）"
            )
    return None


# ---------- 2. Real-Time Currency Conversion (open.er-api.com) ----------

_CURRENCY_ALIASES = {
    "人民币": "CNY", "rmb": "CNY", "cny": "CNY", "元人民币": "CNY", "人民元": "CNY",
    "美元": "USD", "美金": "USD", "美刀": "USD", "usd": "USD", "米ドル": "USD", "ドル": "USD",
    "港币": "HKD", "港元": "HKD", "hkd": "HKD", "香港ドル": "HKD",
    "新加坡元": "SGD", "新币": "SGD", "新元": "SGD", "坡币": "SGD", "sgd": "SGD", "シンガポールドル": "SGD",
    "日元": "JPY", "日币": "JPY", "jpy": "JPY", "日本円": "JPY", "円": "JPY",
    "欧元": "EUR", "eur": "EUR", "ユーロ": "EUR",
    "英镑": "GBP", "gbp": "GBP", "英ポンド": "GBP", "ポンド": "GBP",
    "新台币": "TWD", "台币": "TWD", "twd": "TWD", "台湾ドル": "TWD",
    "韩元": "KRW", "韩币": "KRW", "krw": "KRW", "韓国ウォン": "KRW", "ウォン": "KRW",
    "澳元": "AUD", "澳币": "AUD", "aud": "AUD", "豪ドル": "AUD", "オーストラリアドル": "AUD",
    "加元": "CAD", "加币": "CAD", "cad": "CAD", "カナダドル": "CAD",
    "瑞士法郎": "CHF", "瑞郎": "CHF", "chf": "CHF", "スイスフラン": "CHF",
    "新西兰元": "NZD", "纽币": "NZD", "nzd": "NZD", "ニュージーランドドル": "NZD",
    "泰铢": "THB", "thb": "THB", "タイバーツ": "THB", "バーツ": "THB",
    "马来西亚林吉特": "MYR", "林吉特": "MYR", "马币": "MYR", "myr": "MYR", "リンギット": "MYR",
    "澳门元": "MOP", "澳门币": "MOP", "mop": "MOP",
    "越南盾": "VND", "vnd": "VND", "ベトナムドン": "VND",
    "印度卢比": "INR", "卢比": "INR", "inr": "INR", "インドルピー": "INR",
    "卢布": "RUB", "俄罗斯卢布": "RUB", "rub": "RUB", "ルーブル": "RUB",
    "迪拉姆": "AED", "aed": "AED", "ディルハム": "AED",
    "菲律宾比索": "PHP", "比索": "PHP", "php": "PHP", "ペソ": "PHP",
    "印尼盾": "IDR", "idr": "IDR", "ルピア": "IDR",
}

_CURRENCY_LABELS = {
    "CNY": "人民币", "USD": "美元", "HKD": "港币", "SGD": "新加坡元",
    "JPY": "日元", "EUR": "欧元", "GBP": "英镑", "TWD": "新台币",
    "KRW": "韩元", "AUD": "澳元", "CAD": "加元", "CHF": "瑞士法郎",
    "NZD": "新西兰元", "THB": "泰铢", "MYR": "马来西亚林吉特", "MOP": "澳门元",
    "VND": "越南盾", "INR": "印度卢比", "RUB": "卢布", "AED": "迪拉姆",
    "PHP": "菲律宾比索", "IDR": "印尼盾",
}

_CUR_TOKEN_RE = re.compile(
    "|".join(
        rf"(?<![a-zA-Z]){re.escape(k)}(?![a-zA-Z])" if k.isascii() else re.escape(k)
        for k in sorted(_CURRENCY_ALIASES, key=len, reverse=True)
    ),
    re.I,
)
_FX_HINT_RE = re.compile(
    r"汇率|兑换|换算|折合|等于|能换|可换|换|兑|為替|レート|換算|両替|いくら|何円|"
    r"\b(?:to|in|rate|exchange|convert)\b",
    re.I,
)
_JA_SCRIPT_RE = re.compile(r"[\u3040-\u30ff]|為替|円|株価|天気|今何時|現在時刻|金価格|銀価格")


def _try_currency(query, fetch_fn):
    matches = list(_CUR_TOKEN_RE.finditer(query))
    codes = []
    for m in matches:
        code = _CURRENCY_ALIASES.get(m.group(0).lower())
        if code and code not in codes:
            codes.append(code)
    if len(codes) < 2 and not (len(codes) == 1 and re.search(r"汇率|為替|レート|exchange\s+rate", query, re.I)):
        return None
    if len(codes) == 1:
        src = codes[0]
        lang = _query_lang(query)
        if lang == "ja":
            dst = "JPY" if src != "JPY" else "USD"
        elif lang == "en":
            dst = "USD" if src != "USD" else "EUR"
        else:
            dst = "CNY" if src != "CNY" else "USD"
    else:
        if not _FX_HINT_RE.search(query) and not re.search(r"\d", query):
            return None
        src, dst = codes[0], codes[1]

    # Extract amount preceding first currency token (or anywhere in query)
    amount = 1.0
    first_pos = matches[0].start()
    num_before = re.findall(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|千|亿|億)?", query[:first_pos])
    if not num_before:
        num_before = re.findall(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|千|亿|億)?", query)
    if num_before:
        raw_num, unit = num_before[-1]
        try:
            amount = float(raw_num.replace(",", ""))
            if unit == "千":
                amount *= 1_000
            elif unit == "万":
                amount *= 10_000
            elif unit in ("亿", "億"):
                amount *= 100_000_000
        except ValueError:
            amount = 1.0

    raw = fetch_fn(f"https://open.er-api.com/v6/latest/{src}", timeout=8)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    rate = (data.get("rates") or {}).get(dst)
    if not isinstance(rate, (int, float)):
        return None
    converted = amount * rate
    updated = (data.get("time_last_update_utc") or "").replace(" +0000", " UTC")
    amt_str = f"{amount:g}" if amount == int(amount) else f"{amount:,.4f}".rstrip("0").rstrip(".")
    lang = _query_lang(query)
    if lang == "ja":
        return (
            f"リアルタイム為替換算：{amt_str} {src} ≈ {converted:,.2f} {dst}、"
            f"参考レート 1 {src} = {rate:.4f} {dst}"
            + (f"（更新: {updated}、出典: open.er-api.com）" if updated else "（出典: open.er-api.com）")
        )
    if lang == "en":
        return (
            f"Live FX conversion: {amt_str} {src} ≈ {converted:,.2f} {dst}, "
            f"reference rate 1 {src} = {rate:.4f} {dst}"
            + (f" (updated: {updated}, source: open.er-api.com)" if updated else " (source: open.er-api.com)")
        )
    src_lbl = _CURRENCY_LABELS.get(src, src)
    dst_lbl = _CURRENCY_LABELS.get(dst, dst)
    return (
        f"实时汇率换算：{amt_str} {src}（{src_lbl}）≈ {converted:,.2f} {dst}（{dst_lbl}），"
        f"当前参考汇率 1 {src} = {rate:.4f} {dst}"
        + (f"（更新时间：{updated}，来源：open.er-api.com）" if updated else "（来源：open.er-api.com）")
    )


# ---------- 3. Precious Metals: Gold & Silver (api.gold-api.com) ----------

_GOLD_RE = re.compile(
    r"金价|黄金价格|黄金行情|国际金价|现货黄金|今日黄金|黄金多少钱|"
    r"金価格|金相場|ゴールド価格|ゴールド相場|今日の金|\b(?:gold\s+price|xau(?:usd)?)\b",
    re.I,
)
_SILVER_RE = re.compile(
    r"银价|白银价格|白银行情|现货白银|白银多少钱|"
    r"銀価格|銀相場|シルバー価格|\b(?:silver\s+price|xag(?:usd)?)\b",
    re.I,
)


def _try_precious_metal(query, fetch_fn):
    is_gold = bool(_GOLD_RE.search(query))
    is_silver = bool(_SILVER_RE.search(query))
    if not (is_gold or is_silver):
        return None
    lang = _query_lang(query)
    sym = "XAU" if is_gold else "XAG"
    cn_name = "国际现货黄金（XAU）" if is_gold else "国际现货白银（XAG）"
    ja_name = "国際スポット金（XAU）" if is_gold else "国際スポット銀（XAG）"
    en_name = "Spot Gold (XAU)" if is_gold else "Spot Silver (XAG)"
    raw = fetch_fn(f"https://api.gold-api.com/price/{sym}", timeout=8)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        price_oz = float(data["price"])
    except Exception:
        return None
    # Convert USD/troy oz (31.1035 g) to JPY/g for Japanese, CNY/g for Chinese, or USD/g for English
    local_part = ""
    if lang == "en":
        local_part = f" (~${price_oz / 31.1034768:,.2f} USD/g)"
    else:
        fx_raw = fetch_fn("https://open.er-api.com/v6/latest/USD", timeout=6)
        if fx_raw:
            try:
                rates = json.loads(fx_raw).get("rates") or {}
                usd_cny = float(rates.get("CNY") or 0)
                usd_jpy = float(rates.get("JPY") or 0)
                if lang == "ja":
                    if usd_jpy > 0:
                        local_part = f"（約 ¥{price_oz * usd_jpy / 31.1034768:,.0f} 円/g）"
                else:
                    if usd_cny > 0:
                        local_part = f"（约合 ¥{price_oz * usd_cny / 31.1034768:.2f} 元/克）"
            except Exception:
                pass
    updated = data.get("updatedAt") or ""
    if lang == "ja":
        return (
            f"リアルタイム貴金属価格：{ja_name} 現在 ${price_oz:,.2f} USD/トロイオンス{local_part}"
            + (f"（更新: {updated}、出典: gold-api.com）" if updated else "（出典: gold-api.com）")
        )
    if lang == "en":
        return (
            f"Live precious metal quote: {en_name} ${price_oz:,.2f} USD/troy oz{local_part}"
            + (f" (updated: {updated}, source: gold-api.com)" if updated else " (source: gold-api.com)")
        )
    return (
        f"实时贵金属行情：{cn_name}当前价格 ${price_oz:,.2f} 美元/盎司{local_part}"
        + (f"（更新时间：{updated}，来源：gold-api.com）" if updated else "（来源：gold-api.com）")
    )


# ---------- 4. Cryptocurrency (CoinGecko + Binance fallback) ----------

_CRYPTO_MAP = {
    "比特币": ("bitcoin", "BTC", "BTCUSDT"),
    "大饼": ("bitcoin", "BTC", "BTCUSDT"),
    "ビットコイン": ("bitcoin", "BTC", "BTCUSDT"),
    "btc": ("bitcoin", "BTC", "BTCUSDT"),
    "bitcoin": ("bitcoin", "BTC", "BTCUSDT"),
    "以太坊": ("ethereum", "ETH", "ETHUSDT"),
    "以太币": ("ethereum", "ETH", "ETHUSDT"),
    "イーサリアム": ("ethereum", "ETH", "ETHUSDT"),
    "eth": ("ethereum", "ETH", "ETHUSDT"),
    "ethereum": ("ethereum", "ETH", "ETHUSDT"),
    "solana": ("solana", "SOL", "SOLUSDT"),
    "ソラナ": ("solana", "SOL", "SOLUSDT"),
    "sol": ("solana", "SOL", "SOLUSDT"),
    "狗狗币": ("dogecoin", "DOGE", "DOGEUSDT"),
    "ドージコイン": ("dogecoin", "DOGE", "DOGEUSDT"),
    "doge": ("dogecoin", "DOGE", "DOGEUSDT"),
    "dogecoin": ("dogecoin", "DOGE", "DOGEUSDT"),
    "瑞波币": ("ripple", "XRP", "XRPUSDT"),
    "リップル": ("ripple", "XRP", "XRPUSDT"),
    "xrp": ("ripple", "XRP", "XRPUSDT"),
    "币安币": ("binancecoin", "BNB", "BNBUSDT"),
    "bnb": ("binancecoin", "BNB", "BNBUSDT"),
    "ton": ("the-open-network", "TON", "TONUSDT"),
    "sui": ("sui", "SUI", "SUIUSDT"),
    "ada": ("cardano", "ADA", "ADAUSDT"),
    "莱特币": ("litecoin", "LTC", "LTCUSDT"),
    "ライトコイン": ("litecoin", "LTC", "LTCUSDT"),
    "ltc": ("litecoin", "LTC", "LTCUSDT"),
    "usdt": ("tether", "USDT", ""),
    "泰达币": ("tether", "USDT", ""),
    "テザー": ("tether", "USDT", ""),
}

_CRYPTO_TOKEN_RE = re.compile(
    "|".join(
        rf"(?<![a-zA-Z0-9]){re.escape(k)}(?![a-zA-Z0-9])" if k.isascii() else re.escape(k)
        for k in sorted(_CRYPTO_MAP, key=len, reverse=True)
    ),
    re.I,
)
_PRICE_HINT_RE = re.compile(
    r"价格|多少|行情|走势|币价|今天|现在|最新|美元|人民币|"
    r"価格|いくら|相場|現在|今日|最新|円|ドル|仮想通貨|暗号資産|"
    r"\b(?:price|usd|jpy|value|worth|now|today)\b",
    re.I,
)


def _try_crypto(query, fetch_fn):
    m = _CRYPTO_TOKEN_RE.search(query)
    if not m:
        return None
    if not _PRICE_HINT_RE.search(query) and len(query.strip()) > 16:
        return None
    cg_id, ticker, binance_sym = _CRYPTO_MAP[m.group(0).lower()]

    raw = fetch_fn(
        f"https://api.coingecko.com/api/v3/simple/price?ids={cg_id}&vs_currencies=usd,cny,jpy&include_24hr_change=true",
        timeout=8,
    )
    if raw:
        try:
            info = (json.loads(raw) or {}).get(cg_id) or {}
            usd = info.get("usd")
            cny = info.get("cny")
            jpy = info.get("jpy")
            chg = info.get("usd_24h_change")
            if isinstance(usd, (int, float)):
                lang = _query_lang(query)
                if lang == "ja":
                    chg_str = f"、24時間変動 {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                    ext_str = f"（約 ¥{jpy:,.0f} JPY）" if isinstance(jpy, (int, float)) else ""
                    return f"リアルタイム暗号資産価格：{ticker} 現在 ${usd:,.2f} USD{ext_str}{chg_str}（出典: CoinGecko）"
                if lang == "en":
                    chg_str = f", 24h change {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                    return f"Live crypto quote: {ticker} ${usd:,.2f} USD{chg_str} (source: CoinGecko)"
                chg_str = f"，24h 涨跌 {chg:+.2f}%" if isinstance(chg, (int, float)) else ""
                extras = []
                if isinstance(cny, (int, float)):
                    extras.append(f"¥{cny:,.2f} CNY")
                if isinstance(jpy, (int, float)):
                    extras.append(f"¥{jpy:,.0f} JPY")
                ext_str = f"（约 {' / '.join(extras)}）" if extras else ""
                return f"实时加密货币行情：{ticker} 当前价格 ${usd:,.2f} USD{ext_str}{chg_str}（来源：CoinGecko）"
        except Exception:
            pass

    if binance_sym:
        braw = fetch_fn(f"https://api.binance.com/api/v3/ticker/24hr?symbol={binance_sym}", timeout=8)
        if braw:
            try:
                bd = json.loads(braw)
                price = float(bd["lastPrice"])
                pct = float(bd["priceChangePercent"])
                lang = _query_lang(query)
                if lang == "ja":
                    return f"リアルタイム暗号資産価格：{ticker} 現在 ${price:,.2f} USDT、24時間変動 {pct:+.2f}%（出典: Binance）"
                if lang == "en":
                    return f"Live crypto quote: {ticker} ${price:,.2f} USDT, 24h change {pct:+.2f}% (source: Binance)"
                return f"实时加密货币行情：{ticker} 当前价格 ${price:,.2f} USDT，24h 涨跌 {pct:+.2f}%（来源：Binance）"
            except Exception:
                pass
    return None


# ---------- 5. Global Stocks, ETFs & Market Indices (Tencent Finance qt.gtimg.cn) ----------

_KNOWN_QUOTES = {
    # Major Indices
    "上证指数": "sh000001", "上证": "sh000001", "沪指": "sh000001", "大盘": "sh000001", "a股大盘": "sh000001",
    "深证成指": "sz399001", "深成指": "sz399001",
    "创业板指": "sz399006", "创业板": "sz399006",
    "沪深300": "sh000300", "科创50": "sh000688",
    "恒生指数": "hkHSI", "恒指": "hkHSI", "港股大盘": "hkHSI", "hsi": "hkHSI",
    "恒生科技": "hkHSTECH", "恒生科技指数": "hkHSTECH",
    "纳斯达克": "usIXIC", "纳指": "usIXIC", "nasdaq": "usIXIC", "ixic": "usIXIC",
    "道琼斯": "usDJI", "道指": "usDJI", "dow jones": "usDJI", "dji": "usDJI",
    "标普500": "usINX", "标普": "usINX", "s&p 500": "usINX", "s&p500": "usINX", "sp500": "usINX",
    # Oil ETF reference
    "油价": "usUSO", "原油": "usUSO", "国际油价": "usUSO", "wti": "usUSO", "oil price": "usUSO",
    # Popular US / HK / A-share companies
    "苹果": "usAAPL", "apple": "usAAPL", "aapl": "usAAPL",
    "英伟达": "usNVDA", "nvidia": "usNVDA", "nvda": "usNVDA",
    "特斯拉": "usTSLA", "tesla": "usTSLA", "tsla": "usTSLA",
    "微软": "usMSFT", "microsoft": "usMSFT", "msft": "usMSFT",
    "谷歌": "usGOOGL", "google": "usGOOGL", "alphabet": "usGOOGL", "googl": "usGOOGL",
    "亚马逊": "usAMZN", "amazon": "usAMZN", "amzn": "usAMZN",
    "meta": "usMETA", "脸书": "usMETA",
    "台积电": "usTSM", "tsmc": "usTSM",
    "amd": "usAMD", "英特尔": "usINTC", "intel": "usINTC", "奈飞": "usNFLX", "netflix": "usNFLX",
    "拼多多": "usPDD", "pdd": "usPDD", "京东": "usJD", "百度": "usBIDU", "蔚来": "usNIO",
    "腾讯": "hk00700", "腾讯控股": "hk00700", "tencent": "hk00700",
    "阿里巴巴": "hk09988", "阿里": "hk09988", "alibaba": "usBABA", "baba": "usBABA",
    "美团": "hk03690", "小米": "hk01810", "网易": "hk09999", "比亚迪": "sz002594",
    "茅台": "sh600519", "贵州茅台": "sh600519", "宁德时代": "sz300750", "中国平安": "sh601318",
    "招商银行": "sh600036", "工商银行": "sh601398", "五粮液": "sz000858", "中芯国际": "sh688981",
    # Japanese company/index aliases
    "トヨタ": "usTM", "トヨタ自動車": "usTM", "toyota": "usTM",
    "ソニー": "usSONY", "sony": "usSONY",
    "ホンダ": "usHMC", "honda": "usHMC",
    "アップル": "usAAPL", "エヌビディア": "usNVDA", "テスラ": "usTSLA",
    "マイクロソフト": "usMSFT", "グーグル": "usGOOGL", "アマゾン": "usAMZN",
    "メタ": "usMETA", "ネットフリックス": "usNFLX", "インテル": "usINTC",
    "テンセント": "hk00700", "アリババ": "hk09988",
    "ナスダック": "usIXIC", "ダウ": "usDJI", "ダウ平均": "usDJI",
    "ハンセン指数": "hkHSI", "上海総合": "sh000001", "上海総合指数": "sh000001",
}

_STOCK_HINT_RE = re.compile(
    r"股价|股票|行情|涨跌|市值|收盘|开盘|指数|大盘|油价|原油|a股|港股|美股|"
    r"株価|株式|相場|終値|始値|時価総額|米国株|日本株|"
    r"\b(?:stock|share\s+price|ticker|quote|market\s+cap|index|nasdaq|sp500|s&p)\b",
    re.I,
)
_INDEX_NAMES_RE = re.compile(
    r"上证指数|深证成指|创业板指|沪深300|科创50|恒生指数|恒生科技|纳斯达克|纳指|道琼斯|标普500|"
    r"ナスダック|ダウ平均|ハンセン指数|上海総合|s&p\s*500|nasdaq|dow\s+jones",
    re.I,
)


def _format_gtimg_quote(code, raw, is_ja=False, lang=None):
    if not raw or '="' not in raw:
        return None
    if lang is None:
        lang = "ja" if is_ja else "zh"
    for line in raw.splitlines():
        if '="' not in line:
            continue
        _, val = line.split('="', 1)
        parts = val.rstrip('";').split("~")
        if len(parts) < 35:
            continue
        name = parts[1].strip()
        sym = parts[2].strip()
        cur = parts[3].strip()
        prev = parts[4].strip()
        open_p = parts[5].strip()
        ts = parts[30].strip()
        chg = parts[31].strip()
        pct = parts[32].strip()
        hi = parts[33].strip()
        lo = parts[34].strip()
        if not name or not cur or cur in ("0", "0.00", "0.000"):
            continue
        pt_lbl = "点" if lang == "zh" else " pt"
        unit = ""
        if code.startswith(("sh", "sz", "bj")):
            unit = pt_lbl if code in ("sh000001", "sz399001", "sz399006", "sh000300", "sh000688") else " CNY"
        elif code.startswith("hk"):
            unit = pt_lbl if code in ("hkHSI", "hkHSTECH") else " HKD"
        elif code.startswith("us"):
            unit = pt_lbl if code in ("usIXIC", "usDJI", "usINX") else " USD"
        sign = "+" if chg and not chg.startswith(("-", "+")) and chg not in ("0", "0.00", "0.000") else ""
        if lang == "ja":
            return (
                f"リアルタイム株価・指数：{sym} 現在 {cur}{unit}、前日比 {sign}{chg}（{sign}{pct}%）、"
                f"始値 {open_p} / 前日終値 {prev} / 高値 {hi} / 安値 {lo}"
                + (f"（時刻: {ts}、出典: Tencent Finance）" if ts else "（出典: Tencent Finance）")
            )
        if lang == "en":
            return (
                f"Live market quote: {sym} last {cur}{unit}, change {sign}{chg} ({sign}{pct}%), "
                f"open {open_p} / prev close {prev} / high {hi} / low {lo}"
                + (f" (time: {ts}, source: Tencent Finance)" if ts else " (source: Tencent Finance)")
            )
        return (
            f"实时行情：{name}（{sym}）最新 {cur}{unit}，涨跌 {sign}{chg}（{sign}{pct}%），"
            f"今开 {open_p} / 昨收 {prev} / 最高 {hi} / 最低 {lo}"
            + (f"（行情时间：{ts}，来源：腾讯财经）" if ts else "（来源：腾讯财经）")
        )
    return None


def _resolve_gtimg_code(query, fetch_fn):
    low = query.lower()
    # 1) Direct known company/index lookup
    for key in sorted(_KNOWN_QUOTES, key=len, reverse=True):
        if key.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", low):
                return _KNOWN_QUOTES[key]
        else:
            if key in query:
                return _KNOWN_QUOTES[key]

    # 2) Explicit numeric A-share (6 digits) or HK stock (5 digits)
    m6 = re.search(r"(?<!\d)([036]\d{5})(?!\d)", query)
    if m6:
        digits = m6.group(1)
        prefix = "sh" if digits.startswith("6") else "sz"
        return prefix + digits
    m5 = re.search(r"(?<!\d)(0\d{4})(?!\d)", query)
    if m5:
        return "hk" + m5.group(1)

    # 3) Clean company/ticker term and look up via Tencent Smartbox (covers all A/HK/US stocks!)
    cleaned = re.sub(
        r"现在|今天|当前|目前|最新|查一下|查询|看看|请问|多少|多少钱|怎么样|如何|的|吗|呢|"
        r"股价|股票|行情|走势|涨跌|市值|价格|收盘价|美股|港股|a股|"
        r"\b(?:stock|share|price|quote|ticker|today|now|current|what|is|the)\b",
        " ",
        query,
        flags=re.I,
    )
    cleaned = re.sub(r"[?？!！,，。:：]+", " ", cleaned).strip()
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
        mkt, sym = fields[0].strip().lower(), fields[1].strip()
        if mkt in ("sh", "sz", "bj", "hk"):
            return mkt + sym.split(".")[0]
        if mkt == "us":
            base_sym = sym.split(".")[0].upper()
            if base_sym:
                return "us" + base_sym
    return None


def _try_stock_or_index(query, fetch_fn):
    if not (_STOCK_HINT_RE.search(query) or _INDEX_NAMES_RE.search(query)):
        return None
    code = _resolve_gtimg_code(query, fetch_fn)
    if not code:
        return None
    raw = fetch_fn(f"https://qt.gtimg.cn/q={code}", timeout=6, use_proxy=False)
    return _format_gtimg_quote(code, raw, lang=_query_lang(query))


# ---------- 6. Real-Time Global Weather (wttr.in) ----------

_WEATHER_RE = re.compile(
    r"天气|气温|温度|几度|下雨|降雪|预报|天気|気温|降水確率|何度|予報|weather|forecast|temperature",
    re.I,
)


def _extract_weather_city(query):
    city = re.sub(
        r"现在几点了?|几点了?|当地时间|世界时间|时间|顺便|以及|还有|"
        r"现在|今天|今日|明天|明日|后天|当前|目前|实时|最近|这几天|一周|未来\d*天|"
        r"查一下|查查|查询|看看|告诉我|请问|帮我|"
        r"怎么样|如何|好不好|冷不冷|热不热|会下雨吗|下雨吗|多少度|几度|"
        r"天气预报|天气状况|天气情况|天气|气温|温度|预报|的|掉|吗|呢|啊|呀|"
        r"今何時|何時|現在時刻|現地時間|時刻|時間|時差|あと|金価格|銀価格|株価|為替|それと|また|"
        r"天気予報|天気状況|天気|気温|最高気温|最低気温|降水確率|何度|"
        r"現在|今の|今|今日|明日|明後日|教えて|調べて|ください|ですか|ますか|どう|は|の|と|について|"
        r"\b(?:what'?s?|is|the|current|today'?s?|tomorrow'?s?|now|time|clock|and|weather|forecast|temperature|in|for|at|like|how)\b",
        " ",
        query,
        flags=re.I,
    )
    city = re.sub(r"[?？!！,，。、:：\-_/]+", " ", city).strip()
    city = re.sub(r"\s+", " ", city)
    return city if 1 <= len(city) <= 32 else ""


def _try_weather(query, fetch_fn):
    if not _WEATHER_RE.search(query):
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
    url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1&lang={lang_param}"
    raw = fetch_fn(url, timeout=8)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        cc = (data.get("current_condition") or [{}])[0]
        temp = cc.get("temp_C")
        if temp is None:
            return None
        feels = cc.get("FeelsLikeC", temp)
        hum = cc.get("humidity", "")
        wind = cc.get("windspeedKmph", "")
        if lang == "en":
            desc_list = cc.get("weatherDesc") or [{}]
        else:
            desc_list = cc.get(f"lang_{lang_param}") or cc.get("lang_zh") or cc.get("weatherDesc") or [{}]
        desc = (desc_list[0].get("value") or "").strip() if desc_list else ""
        area_info = (data.get("nearest_area") or [{}])[0]
        area = ((area_info.get("areaName") or [{}])[0].get("value") or "").strip()
        country = ((area_info.get("country") or [{}])[0].get("value") or "").strip()
        loc_detail = f" / {area}, {country}" if area and country else ""
        days = data.get("weather") or []
        day_parts = []
        if lang == "en":
            if len(days) >= 1:
                day_parts.append(f"Today {days[0].get('mintempC')}°C ~ {days[0].get('maxtempC')}°C")
            if len(days) >= 2:
                day_parts.append(f"Tomorrow {days[1].get('mintempC')}°C ~ {days[1].get('maxtempC')}°C")
            day_str = "; " + ", ".join(day_parts) if day_parts else ""
            return (
                f"Live weather ({city}{loc_detail}): currently {temp}°C (feels like {feels}°C), "
                f"{desc or 'unknown'}, humidity {hum}%, wind {wind} km/h{day_str} (source: wttr.in)"
            )
        if len(days) >= 1:
            day_parts.append(f"今日 {days[0].get('mintempC')}°C ~ {days[0].get('maxtempC')}°C")
        if len(days) >= 2:
            day_parts.append(f"明日 {days[1].get('mintempC')}°C ~ {days[1].get('maxtempC')}°C")
        if lang == "ja":
            day_str = "、" + "、".join(day_parts) if day_parts else ""
            return (
                f"リアルタイム天気（{city}{loc_detail}）：現在 {temp}°C（体感 {feels}°C）、"
                f"{desc or '不明'}、湿度 {hum}%、風速 {wind} km/h{day_str}（出典: wttr.in）"
            )
        day_str = "；" + "，".join(day_parts) if day_parts else ""
        return (
            f"实时天气（{city}{loc_detail}）：当前 {temp}°C（体感 {feels}°C），"
            f"{desc or '未知'}，湿度 {hum}%，风速 {wind} km/h{day_str}（来源：wttr.in）"
        )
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
