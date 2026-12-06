"""Интернет (поиск с источниками, пересказ и проверка ссылок), инструменты (калькулятор, конвертер, погода,
QR, пароли), развлечения, заметки, напоминания и таймеры, ежедневная награда, сравнение файлов."""
import ast
import asyncio
import html
import ipaddress
import math
import operator
import random
import re
import secrets
import socket
import string
import time
from datetime import timedelta
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import aiohttp
from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

router = Router()
B = None
UA = {"User-Agent": "Mozilla/5.0 (compatible; AI914Bot/1.0)"}


def setup(bot_module):
    global B
    B = bot_module
    B.TEXT_HOOKS.append(text_hook)
    B.DOC_HOOKS.append(doc_hook)
    B.BG_HOOKS.append(remind_loop)


# ====================== ПОИСК В ИНТЕРНЕТЕ ======================
async def web_search(query: str, n: int = 5) -> list[dict]:
    headers = {"Content-Type": "application/json"}
    if B.TAVILY_KEY:
        headers["Authorization"] = f"Bearer {B.TAVILY_KEY}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"  # бесплатный режим без ключа (с ограничениями)
    try:
        async with B.http.post("https://api.tavily.com/search", headers=headers, timeout=aiohttp.ClientTimeout(total=30),
                               json={"query": query, "max_results": n, "search_depth": "basic"}) as r:
            if r.status == 200:
                items = [{"title": x.get("title", ""), "url": x.get("url", ""), "content": (x.get("content") or "")[:700]}
                         for x in (await r.json()).get("results", [])]
                if items:
                    return items
            else:
                B.log.warning("tavily %s", r.status)
    except Exception:
        B.log.warning("tavily failed", exc_info=True)
    return await ddg_search(query, n)


async def ddg_search(query: str, n: int) -> list[dict]:
    try:
        async with B.http.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=UA,
                               timeout=aiohttp.ClientTimeout(total=25)) as r:
            page = await r.text()
    except Exception:
        return []
    out = []
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
                         page, re.S):
        url = html.unescape(m.group(1))
        if "uddg=" in url:
            url = unquote(parse_qs(urlparse(url).query).get("uddg", [url])[0])
        strip = lambda s: html.unescape(re.sub(r"<.*?>", "", s)).strip()  # noqa: E731
        out.append({"title": strip(m.group(2)), "url": url, "content": strip(m.group(3))})
        if len(out) >= n:
            break
    return out


async def search_and_answer(message, uid: int, question: str, mk=None):
    if not B.take_quota(uid, "search"):
        return await message.answer(B.limit_text())
    u = B.get_user(uid)
    async with B.ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        results = await web_search(question)
        if not results:
            return await message.answer("🌐 Поиск сейчас не отвечает. Попробуй позже или задай вопрос в обычном режиме.")
        ctx = "\n\n".join(f"[{i}] {r['title']}\n{r['content']}" for i, r in enumerate(results, 1))
        system = ("Ты отвечаешь на вопрос по результатам веб-поиска. Опирайся ТОЛЬКО на источники ниже, ссылайся на них "
                  "номерами [1], [2]. Если в источниках нет ответа — так и скажи. Не выдумывай. Кратко и по делу.")
        ans = await B.ask(u, [{"role": "system", "content": B.build_system(u, system)},
                              {"role": "user", "content": f"Вопрос: {question}\n\nИсточники:\n{ctx}"}], mk=mk)
    srcs = "\n".join(f"[{i}] [{r['title'][:70] or r['url']}]({r['url']})" for i, r in enumerate(results, 1))
    from f_chat import chat_after
    await B.send_long(message, f"{ans}\n\n**Источники:**\n{srcs}", chat_after(u))
    await B.after_answer(message, uid)


# ====================== ССЫЛКИ ======================
def _blocked_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast or a.is_unspecified


async def _check_url(url: str) -> str:
    """Защита от SSRF: только http(s) и только публичные адреса."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Нужна обычная ссылка http:// или https://")
    host = p.hostname
    try:
        ipaddress.ip_address(host)
        infos = [host]
    except ValueError:
        res = await asyncio.get_running_loop().getaddrinfo(host, p.port or 443, type=socket.SOCK_STREAM)
        infos = [r[4][0] for r in res]
    if not infos or any(_blocked_ip(i) for i in infos):
        raise ValueError("Эта ссылка ведёт на закрытый адрес — открывать её небезопасно.")
    return url


async def fetch_page(url: str, limit: int = 1_500_000) -> tuple[str, str]:
    """Возвращает (итоговый адрес, текст страницы). До 4 переходов, каждый проверяется."""
    for _ in range(4):
        await _check_url(url)
        async with B.http.get(url, headers=UA, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                url = urljoin(url, r.headers["Location"])
                continue
            if r.status != 200:
                raise ValueError(f"Сайт ответил кодом {r.status}")
            if not (r.headers.get("content-type", "text/html").startswith(("text/", "application/xhtml"))):
                raise ValueError("Это не веб-страница с текстом.")
            raw = await r.content.read(limit)
            page = raw.decode(r.charset or "utf-8", errors="replace")
            break
    else:
        raise ValueError("Слишком много переадресаций.")
    page = re.sub(r"(?is)<(script|style|noscript|svg|head).*?>.*?</\1>", " ", page)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))
    return url, re.sub(r"\s+", " ", text).strip()


def find_url(text: str) -> str | None:
    m = re.search(r"https?://[^\s<>\"']+|(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s]*)?", text, re.I)
    if not m:
        return None
    u = m.group(0).rstrip(".,)")
    return u if u.startswith("http") else "https://" + u


async def do_link_summary(message, uid: int, text: str):
    url = find_url(text)
    if not url:
        return await message.answer("🔗 Пришли ссылку на страницу, например https://example.com/статья")
    try:
        final, page = await fetch_page(url)
    except ValueError as e:
        return await message.answer(f"🔗 {html.escape(str(e))}")
    except Exception:
        return await message.answer("🔗 Не получилось открыть страницу. Возможно, сайт закрыт для ботов.")
    if len(page) < 200:
        return await message.answer("🔗 На странице почти нет текста (возможно, она грузится скриптами).")
    await B.do_chat(message, uid, f"Страница {final}:\n\"\"\"\n{page[:10000]}\n\"\"\"\n\nПерескажи кратко: главное, "
                    "ключевые факты и выводы.", "Ты пересказываешь веб-страницу. Опирайся только на текст страницы.",
                    kind="link")


SUSP_TLD = (".zip", ".mov", ".xyz", ".top", ".click", ".gq", ".tk", ".ml", ".cf", ".work", ".country", ".kim", ".loan")
SHORTENERS = ("bit.ly", "t.co", "tinyurl.com", "goo.gl", "is.gd", "cutt.ly", "clck.ru", "vk.cc", "ow.ly", "rb.gy")
BAIT = ("login", "verify", "secure", "account", "update", "wallet", "free", "gift", "bonus", "prize", "support")


async def vt_check(url: str) -> str | None:
    if not B.VT_KEY:
        return None
    h = {"x-apikey": B.VT_KEY}
    try:
        async with B.http.post("https://www.virustotal.com/api/v3/urls", data={"url": url}, headers=h,
                               timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status != 200:
                return None
            aid = (await r.json())["data"]["id"]
        for _ in range(4):
            await asyncio.sleep(3)
            async with B.http.get(f"https://www.virustotal.com/api/v3/analyses/{aid}", headers=h) as r:
                d = (await r.json())["data"]["attributes"]
                if d.get("status") == "completed":
                    s = d["stats"]
                    return (f"VirusTotal: вредоносных — {s.get('malicious', 0)}, подозрительных — "
                            f"{s.get('suspicious', 0)}, чистых — {s.get('harmless', 0)}")
    except Exception:
        B.log.warning("virustotal failed", exc_info=True)
    return None


async def do_link_safety(message, uid: int, text: str):
    url = find_url(text)
    if not url:
        return await message.answer("🛡 Пришли ссылку, которую нужно проверить.")
    if not B.take_quota(uid, "safe"):
        return await message.answer(B.limit_text())
    flags, final = [], url
    try:
        final, _ = await fetch_page(url, limit=20000)
    except ValueError as e:
        flags.append(("bad", str(e)))
    except Exception:
        flags.append(("warn", "сайт не открылся (мог быть удалён или закрыт для ботов)"))
    p = urlparse(final)
    host = (p.hostname or "").lower()
    if p.scheme != "https":
        flags.append(("warn", "нет шифрования (http, а не https)"))
    if re.fullmatch(r"[\d.]+", host):
        flags.append(("bad", "вместо названия сайта — IP-адрес"))
    if "xn--" in host:
        flags.append(("warn", "адрес с «punycode» — может маскировать похожие буквы"))
    if host.endswith(SUSP_TLD):
        flags.append(("warn", "доменная зона, которую часто используют мошенники"))
    if host.count(".") >= 4:
        flags.append(("warn", "слишком много поддоменов"))
    if "@" in final:
        flags.append(("bad", "в ссылке есть «@» — настоящий адрес может быть скрыт"))
    if host in SHORTENERS or url != final and urlparse(url).hostname in SHORTENERS:
        flags.append(("warn", "сокращённая ссылка — скрывает конечный адрес"))
    if sum(w in host for w in BAIT) >= 1 and host.count("-") >= 1:
        flags.append(("warn", "в адресе слова вроде «login/secure/bonus» с дефисами — типичная приманка"))
    vt = await vt_check(final)
    bad = sum(1 for k, _ in flags if k == "bad")
    if vt and re.search(r"вредоносных — [1-9]", vt):
        bad += 1
    level = "🔴 <b>Опасно — лучше не открывать</b>" if bad else (
        "🟡 <b>Осторожно</b>" if flags else "🟢 <b>Явных признаков опасности не найдено</b>")
    body = "\n".join(f"{'🔴' if k == 'bad' else '🟡'} {html.escape(t)}" for k, t in flags) or "Подозрительных примет в адресе нет."
    await message.answer(f"🛡 <b>Проверка ссылки</b>\n{html.escape(final[:200])}\n\n{level}\n{body}"
                         + (f"\n\n{html.escape(vt)}" if vt else "")
                         + "\n\n<i>Это приблизительная проверка по признакам адреса, а не гарантия безопасности. "
                           "Не вводи пароли и данные карт на незнакомых сайтах.</i>",
                         reply_markup=B.kb([B.HOME]), disable_web_page_preview=True)


# ====================== КАЛЬКУЛЯТОР ======================
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "log": math.log10, "ln": math.log,
          "abs": abs, "round": round, "exp": math.exp, "fact": math.factorial}
_CONST = {"pi": math.pi, "e": math.e}


def safe_eval(expr: str) -> float:
    expr = expr.lower().replace("×", "*").replace("÷", "/").replace("^", "**").replace(",", ".").replace("√", "sqrt")
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*от\s*(\d+(?:\.\d+)?)", r"(\2*\1/100)", expr)

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 1000:
                raise ValueError("слишком большая степень")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Name) and n.id in _CONST:
            return _CONST[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and len(n.args) <= 2:
            return _FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError("не понимаю выражение")

    return ev(ast.parse(expr.strip(), mode="eval").body)


def fmt_num(x: float) -> str:
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e15:
        x = int(x)
    return f"{x:,}".replace(",", " ") if isinstance(x, int) else f"{x:.10g}"


# ====================== КОНВЕРТЕР ======================
UNITS = {  # название: (категория, множитель к базе)
    "м": ("len", 1), "метр": ("len", 1), "мил": ("len", 1609.344), "миллиметр": ("len", .001),
    "сантиметр": ("len", .01), "килограмм": ("mass", 1), "миллилитр": ("vol", .001), "секунд": ("time", 1), "км": ("len", 1000), "километр": ("len", 1000), "см": ("len", .01),
    "мм": ("len", .001), "миля": ("len", 1609.344), "миль": ("len", 1609.344), "фут": ("len", .3048),
    "дюйм": ("len", .0254), "ярд": ("len", .9144),
    "кг": ("mass", 1), "г": ("mass", .001), "грамм": ("mass", .001), "т": ("mass", 1000), "тонн": ("mass", 1000),
    "фунт": ("mass", .45359237), "унци": ("mass", .0283495),
    "л": ("vol", 1), "литр": ("vol", 1), "мл": ("vol", .001), "галлон": ("vol", 3.785411784),
    "сек": ("time", 1), "с": ("time", 1), "мин": ("time", 60), "час": ("time", 3600), "ч": ("time", 3600),
    "сут": ("time", 86400), "день": ("time", 86400), "дн": ("time", 86400),
    "м/с": ("spd", 1), "км/ч": ("spd", 1 / 3.6), "миля/ч": ("spd", .44704), "узел": ("spd", .514444),
    "байт": ("data", 1), "кб": ("data", 1024), "мб": ("data", 1024 ** 2), "гб": ("data", 1024 ** 3),
    "тб": ("data", 1024 ** 4),
}
TEMP = {"c": "c", "°c": "c", "цельси": "c", "f": "f", "°f": "f", "фаренгейт": "f", "k": "k", "кельвин": "k", "к": "k"}
CUR = {"usd": "USD", "$": "USD", "доллар": "USD", "eur": "EUR", "€": "EUR", "евро": "EUR", "rub": "RUB", "₽": "RUB",
       "руб": "RUB", "cny": "CNY", "юан": "CNY", "gbp": "GBP", "kzt": "KZT", "тенге": "KZT", "uah": "UAH",
       "гривн": "UAH", "byn": "BYN", "try": "TRY", "лир": "TRY", "jpy": "JPY", "иен": "JPY", "chf": "CHF", "pln": "PLN"}


def _find(table: dict, word: str):
    w = word.lower().strip(".")
    if w in table:
        return table[w]
    for k in sorted(table, key=len, reverse=True):
        if len(k) >= 3 and w.startswith(k):
            return table[k]
    return None


async def do_convert(message, text: str):
    m = re.match(r"^\s*([-+]?\d+(?:[.,]\d+)?)\s*([^\s\d]+)\s*(?:в|to|->|=|→|на|in)\s*([^\s\d]+)\s*$", text.strip(), re.I)
    if not m:
        return await message.answer("🔄 Напиши так: <code>5 км в мили</code>, <code>100 usd в rub</code>, "
                                    "<code>30 c в f</code>, <code>2 гб в мб</code>.")
    val, a, b = float(m.group(1).replace(",", ".")), m.group(2), m.group(3)
    ta, tb = TEMP.get(a.lower()) or _find(TEMP, a), TEMP.get(b.lower()) or _find(TEMP, b)
    if ta and tb:
        c = val if ta == "c" else (val - 32) * 5 / 9 if ta == "f" else val - 273.15
        res = c if tb == "c" else c * 9 / 5 + 32 if tb == "f" else c + 273.15
        return await message.answer(f"🌡 {fmt_num(val)} {a} = <b>{fmt_num(round(res, 2))} {b}</b>", reply_markup=B.kb([B.HOME]))
    ua, ub = _find(UNITS, a), _find(UNITS, b)
    if ua and ub:
        if ua[0] != ub[0]:
            return await message.answer("🤔 Эти единицы нельзя сравнить (разные величины).")
        res = val * ua[1] / ub[1]
        return await message.answer(f"📏 {fmt_num(val)} {a} = <b>{fmt_num(round(res, 6))} {b}</b>", reply_markup=B.kb([B.HOME]))
    ca, cb = _find(CUR, a), _find(CUR, b)
    if ca and cb:
        try:
            async with B.http.get(f"https://open.er-api.com/v6/latest/{ca}", timeout=aiohttp.ClientTimeout(total=15)) as r:
                rate = (await r.json())["rates"][cb]
        except Exception:
            return await message.answer("💱 Курсы валют сейчас недоступны. Попробуй позже.")
        return await message.answer(f"💱 {fmt_num(val)} {ca} = <b>{fmt_num(round(val * rate, 2))} {cb}</b>\n"
                                    f"<i>Курс ориентировочный, обновляется раз в сутки.</i>", reply_markup=B.kb([B.HOME]))
    await message.answer("🤷 Не знаю таких единиц. Примеры: км, м, кг, г, л, мин, час, гб, c/f, usd, eur, rub.")


# ====================== ПОГОДА ======================
WCODE = {0: "☀️ ясно", 1: "🌤 в основном ясно", 2: "⛅ переменная облачность", 3: "☁️ пасмурно", 45: "🌫 туман",
         48: "🌫 изморозь", 51: "🌦 морось", 53: "🌦 морось", 55: "🌧 сильная морось", 61: "🌧 небольшой дождь",
         63: "🌧 дождь", 65: "🌧 сильный дождь", 71: "🌨 небольшой снег", 73: "🌨 снег", 75: "❄️ сильный снег",
         80: "🌦 ливни", 81: "🌧 сильные ливни", 82: "⛈ очень сильные ливни", 95: "⛈ гроза", 96: "⛈ гроза с градом"}


async def do_weather(message, city: str):
    try:
        async with B.http.get("https://geocoding-api.open-meteo.com/v1/search", timeout=aiohttp.ClientTimeout(total=15),
                              params={"name": city.strip()[:60], "count": 1, "language": "ru"}) as r:
            geo = (await r.json()).get("results") or []
        if not geo:
            return await message.answer("🌦 Не нашёл такой город. Попробуй написать иначе.")
        g = geo[0]
        async with B.http.get("https://api.open-meteo.com/v1/forecast", timeout=aiohttp.ClientTimeout(total=15), params={
                "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto", "forecast_days": 3,
                "current": "temperature_2m,apparent_temperature,wind_speed_10m,weather_code",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max"}) as r:
            d = await r.json()
    except Exception:
        return await message.answer("🌦 Сервис погоды сейчас недоступен. Попробуй позже.")
    c, dd = d["current"], d["daily"]
    lines = [f"🌦 <b>{html.escape(g['name'])}</b>, {html.escape(g.get('country', ''))}",
             f"Сейчас: <b>{c['temperature_2m']:.0f}°</b> (ощущается {c['apparent_temperature']:.0f}°), "
             f"{WCODE.get(c['weather_code'], '')}, ветер {c['wind_speed_10m']:.0f} км/ч", "", "<b>Ближайшие дни:</b>"]
    for i, day in enumerate(dd["time"]):
        lines.append(f"• {day[5:]}: {dd['temperature_2m_min'][i]:.0f}…{dd['temperature_2m_max'][i]:.0f}°, "
                     f"осадки {dd['precipitation_probability_max'][i] or 0}%")
    await message.answer("\n".join(lines), reply_markup=B.kb([B.HOME]))


# ====================== НАПОМИНАНИЯ ======================
UNIT_SEC = {"с": 1, "сек": 1, "м": 60, "мин": 60, "ч": 3600, "час": 3600, "д": 86400, "дн": 86400, "ден": 86400,
            "нед": 604800}


def parse_duration(text: str) -> int:
    total = 0
    for n, u in re.findall(r"(\d+)\s*(нед|сек|мин|час|ден|дн|[смчд])\w*", text.lower()):
        total += int(n) * UNIT_SEC[u]
    return total


def parse_when(text: str):
    """«через 10 минут …», «завтра в 18:30 …», «в 9:00 …» -> (unix-время, текст напоминания) или None."""
    low = text.lower()
    now = B.now()
    due, span = None, None
    m = re.search(r"через\s+((?:\d+\s*[а-я]+\s*)+)", low)
    if m and parse_duration(m.group(1)):
        due, span = time.time() + parse_duration(m.group(1)), m.span()
    else:
        m = re.search(r"(?:(сегодня|завтра|послезавтра)\s+)?в\s*(\d{1,2})(?:[:.](\d{2}))?(?:\s*(?:час\w*|ч))?", low)
        if m:
            h, mi = int(m.group(2)), int(m.group(3) or 0)
            if h < 24 and mi < 60:
                t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
                day = m.group(1)
                if day == "завтра":
                    t += timedelta(days=1)
                elif day == "послезавтра":
                    t += timedelta(days=2)
                elif t <= now:
                    t += timedelta(days=1)
                due, span = t.timestamp(), m.span()
    if due is None:
        return None
    rest = (text[:span[0]] + " " + text[span[1]:]).strip()
    rest = re.sub(r"^(?:напомни(?:ть)?(?:\s+мне)?)\s*(?:о|об|что|про)?\s*", "", rest, flags=re.I).strip(" ,.-")
    return due, rest or "Напоминание"


def when_str(ts: int) -> str:
    return B.datetime.fromtimestamp(ts, B.TZ).strftime("%d.%m %H:%M")


async def remind_loop(bot):
    rows = B.db.execute("SELECT * FROM reminders WHERE done=0 AND due<=?", (int(time.time()),)).fetchall()
    for r in rows:
        B.db.execute("UPDATE reminders SET done=1 WHERE id=?", (r["id"],))
        B.db.commit()
        await B.quiet(bot.send_message(r["uid"], f"⏰ <b>Напоминание</b>\n{html.escape(r['text'])}",
                                       reply_markup=B.kb([B.HOME])))


# ====================== ХУКИ ВВОДА ======================
def pw(length: int, symbols: bool) -> str:
    alphabet = string.ascii_letters + string.digits + ("!@#$%^&*-_=+" if symbols else "")
    while True:
        p = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in p) and any(c.isupper() for c in p) and any(c.isdigit() for c in p):
            return p


async def text_hook(message, uid, u, text) -> bool:
    mode = u["mode"]
    simple = {"tl:calc", "tl:conv", "tl:weather", "tl:qr", "tl:choice", "pl:note", "pl:rem", "pl:timer"}
    heavy = {"tl:search": lambda: search_and_answer(message, uid, text),
             "tl:link": lambda: do_link_summary(message, uid, text),
             "tl:safe": lambda: do_link_safety(message, uid, text)}
    if mode in heavy:
        await B.run_job(message, uid, heavy[mode], B.STATUS["chat"])
        return True
    if mode not in simple:
        return False
    if mode == "tl:calc":
        try:
            res = safe_eval(text)
            await message.answer(f"🧮 <code>{html.escape(text.strip()[:80])}</code> = <b>{fmt_num(res)}</b>",
                                 reply_markup=B.kb([B.HOME]))
        except ZeroDivisionError:
            await message.answer("🧮 На ноль делить нельзя 🙂")
        except Exception:
            await message.answer("🧮 Не понял выражение. Пример: <code>(15+27)*3/2</code>, <code>sqrt(144)</code>, "
                                 "<code>15% от 2000</code>, <code>2^10</code>.")
    elif mode == "tl:conv":
        await do_convert(message, text)
    elif mode == "tl:weather":
        await do_weather(message, text)
    elif mode == "tl:qr":
        try:
            async with B.http.get("https://api.qrserver.com/v1/create-qr-code/", timeout=aiohttp.ClientTimeout(total=20),
                                  params={"size": "600x600", "margin": 20, "data": text[:900]}) as r:
                if r.status != 200:
                    raise RuntimeError(r.status)
                data = await r.read()
            await message.answer_photo(BufferedInputFile(data, "qr.png"), caption="🔳 Готово! Наведи камеру, чтобы проверить.",
                                       reply_markup=B.kb([B.HOME]))
        except Exception:
            await message.answer("🔳 Сервис QR сейчас недоступен. Попробуй позже.")
    elif mode == "tl:choice":
        opts = [x.strip() for x in re.split(r"[,;\n]|\sили\s", text) if x.strip()]
        if len(opts) < 2:
            await message.answer("🎰 Перечисли варианты через запятую: <code>пицца, суши, роллы</code>")
        else:
            await message.answer(f"🎰 Выбираю… <b>{html.escape(random.choice(opts))}</b>", reply_markup=B.kb([B.HOME]))
    elif mode == "pl:note":
        n = B.db.execute("SELECT COUNT(*) FROM notes WHERE uid=?", (uid,)).fetchone()[0]
        if n >= 50:
            return await message.answer("🗒 Заметок уже 50 — удали лишние.", reply_markup=B.kb([B.btn("🗒 Мои заметки", "pl:notes")]))
        B.db.execute("INSERT INTO notes(uid,text,ts) VALUES(?,?,?)", (uid, text[:1000], B.today()))
        B.db.commit()
        await message.answer("🗒 Заметка сохранена. Пришли ещё одну или открой список.",
                             reply_markup=B.kb([B.btn("🗒 Мои заметки", "pl:notes"), B.HOME]))
    elif mode == "pl:rem":
        res = parse_when(text)
        if not res:
            return await message.answer("⏰ Не понял время. Примеры:\n• <code>через 30 минут выпить воду</code>\n"
                                        "• <code>завтра в 8:00 сдать реферат</code>\n• <code>в 18:30 тренировка</code>")
        due, what = res
        B.db.execute("INSERT INTO reminders(uid,due,text) VALUES(?,?,?)", (uid, int(due), what[:300]))
        B.db.commit()
        await message.answer(f"⏰ Напомню <b>{when_str(int(due))}</b>:\n{html.escape(what)}",
                             reply_markup=B.kb([B.btn("📋 Мои напоминания", "pl:list"), B.HOME]))
    elif mode == "pl:timer":
        sec = parse_duration(text)
        if not sec or sec > 7 * 86400:
            return await message.answer("⏱ Напиши длительность: <code>5 минут</code>, <code>1 ч 30 мин</code>, <code>45 сек</code>.")
        B.db.execute("INSERT INTO reminders(uid,due,text) VALUES(?,?,?)", (uid, int(time.time() + sec), "⏱ Таймер закончился!"))
        B.db.commit()
        await message.answer(f"⏱ Таймер запущен: <b>{sec // 3600} ч {sec % 3600 // 60} мин {sec % 60} с</b>",
                             reply_markup=B.kb([B.HOME]))
    return True


CMP: dict[int, list] = {}


async def doc_hook(message, uid, u, name, text) -> bool:
    if u["mode"] != "tl:cmp":
        return False
    lst = CMP.setdefault(uid, [])
    lst.append((name, text[:7000]))
    if len(lst) < 2:
        await message.answer(f"📑 Файл 1 принят: «{html.escape(name)}». Пришли второй файл.")
        return True
    (n1, t1), (n2, t2) = lst[:2]
    CMP.pop(uid, None)
    await B.run_job(message, uid, lambda: B.do_chat(
        message, uid, f"Файл 1 «{n1}»:\n\"\"\"{t1}\"\"\"\n\nФайл 2 «{n2}»:\n\"\"\"{t2}\"\"\"",
        "Сравни два документа: что общего, чем отличаются, что добавлено/удалено/изменено, какие выводы. "
        "Структурно и кратко.", kind="compare"), B.STATUS["file"])
    return True


# ====================== КНОПКИ ======================
START = {  # режим -> (подсказка)
    "search": "🔎 <b>Поиск с источниками</b>\nНапиши вопрос — найду в интернете и отвечу со ссылками на источники.",
    "link": "🔗 <b>Пересказ ссылки</b>\nПришли ссылку на статью или страницу — перескажу главное.",
    "safe": "🛡 <b>Проверка ссылки</b>\nПришли ссылку — оценю адрес по признакам мошенничества. Это приблизительная проверка.",
    "calc": "🧮 <b>Калькулятор</b>\nНапиши пример: <code>(15+27)*3/2</code>, <code>sqrt(144)</code>, <code>15% от 2000</code>.",
    "conv": "🔄 <b>Конвертер</b>\nЕдиницы и валюты: <code>5 км в мили</code>, <code>100 usd в rub</code>, <code>30 c в f</code>.",
    "weather": "🌦 <b>Погода</b>\nНапиши город — покажу погоду на 3 дня.",
    "qr": "🔳 <b>QR-код</b>\nНапиши текст или ссылку — пришлю QR-код. (Текст передаётся сервису qrserver.com.)",
    "choice": "🎰 <b>Случайный выбор</b>\nПеречисли варианты через запятую — выберу за тебя.",
    "cmp": "📑 <b>Сравнение файлов</b>\nПришли подряд два файла (PDF, DOCX, TXT…) — сравню их.",
}
SIGNS = ["Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева", "Весы", "Скорпион", "Стрелец", "Козерог", "Водолей", "Рыбы"]
BALL = ["Бесспорно", "Предрешено", "Никаких сомнений", "Определённо да", "Можешь быть уверен", "Скорее всего да",
        "Хорошие перспективы", "Знаки говорят — да", "Пока не ясно, спроси позже", "Лучше не рассказывать сейчас",
        "Сконцентрируйся и спроси снова", "Даже не думай", "Мой ответ — нет", "Весьма сомнительно", "Перспективы не очень"]


def notes_view(uid: int) -> tuple:
    rows = B.db.execute("SELECT id,text FROM notes WHERE uid=? ORDER BY id DESC LIMIT 15", (uid,)).fetchall()
    body = "\n".join(f"{i}. {html.escape(r['text'][:150])}" for i, r in enumerate(rows, 1)) or "Пока пусто."
    nums = [B.btn(f"🗑 {i}", f"pl:ndel:{r['id']}") for i, r in enumerate(rows, 1)]
    kbd = [nums[i:i + 5] for i in range(0, len(nums), 5)] + [[B.btn("➕ Добавить", "pl:note"), B.HOME]]
    return f"🗒 <b>Мои заметки</b>\n\n{body}", B.InlineKeyboardMarkup(inline_keyboard=kbd)


def rem_view(uid: int) -> tuple:
    rows = B.db.execute("SELECT id,due,text FROM reminders WHERE uid=? AND done=0 ORDER BY due LIMIT 15", (uid,)).fetchall()
    body = "\n".join(f"{i}. {when_str(r['due'])} — {html.escape(r['text'][:100])}" for i, r in enumerate(rows, 1)) or "Нет активных."
    nums = [B.btn(f"🗑 {i}", f"pl:rdel:{r['id']}") for i, r in enumerate(rows, 1)]
    kbd = [nums[i:i + 5] for i in range(0, len(nums), 5)] + [[B.btn("➕ Новое", "pl:rem"), B.HOME]]
    return f"📋 <b>Напоминания</b>\n\n{body}", B.InlineKeyboardMarkup(inline_keyboard=kbd)


async def claim_reward(uid: int) -> str:
    u = B.get_user(uid)
    today, yesterday = B.today(), (B.now().date() - timedelta(days=1)).isoformat()
    if u["last_reward"] == today:
        return (f"🎁 Награда за сегодня уже получена. Серия: <b>{u['streak']}</b> дн.\n"
                f"Приходи завтра — бонус растёт с каждым днём подряд!")
    streak = u["streak"] + 1 if u["last_reward"] == yesterday else 1
    amount = min(3 + streak, 15)
    cur = u["bonus"] if u["bonus_day"] == today else 0
    B.set_user(uid, streak=streak, last_reward=today, bonus=cur + amount, bonus_day=today)
    return (f"🎁 <b>Награда получена!</b>\n+<b>{amount}</b> запросов на сегодня\n"
            f"🔥 Серия: <b>{streak}</b> дн. подряд\n<i>Бонус действует до конца суток, дальше растёт с серией (макс. +15).</i>")


@router.callback_query(F.data.startswith(("tl:", "fn:", "pl:")))
async def on_tools(cq: CallbackQuery):
    uid = cq.from_user.id
    B.get_user(uid, cq.from_user.full_name)
    pre, act, *rest = cq.data.split(":")
    msg = cq.message
    await cq.answer()
    back = B.kb([B.HOME])
    if pre == "tl":
        if act in START:
            B.set_mode(uid, f"tl:{act}")
            return await msg.answer(START[act], reply_markup=back)
        if act == "pwd":
            return await msg.answer("🔐 <b>Генератор паролей</b>\nВыбери длину. Пароль создаётся случайно и нигде не хранится.",
                                    reply_markup=B.kb([B.btn("🔮 12", "tl:pw:12:0"), B.btn("🔮 16", "tl:pw:16:0"),
                                                       B.btn("🔮 24", "tl:pw:24:0")],
                                                      [B.btn("💜 12 + символы", "tl:pw:12:1"), B.btn("💜 16 + символы", "tl:pw:16:1"),
                                                       B.btn("💜 24 + символы", "tl:pw:24:1")], [B.HOME]))
        if act == "pw":
            p = pw(int(rest[0]), rest[1] == "1")
            return await msg.answer(f"🔐 <code>{html.escape(p)}</code>\n<i>Нажми на пароль, чтобы скопировать.</i>",
                                    reply_markup=B.kb([B.btn("🔁 Другой", f"tl:pw:{rest[0]}:{rest[1]}"), B.HOME]))
    if pre == "pl":
        if act in ("note", "rem", "timer"):
            B.set_mode(uid, f"pl:{act}")
            hint = {"note": "🗒 <b>Новая заметка</b>\nПришли текст — сохраню.",
                    "rem": "⏰ <b>Напоминание</b>\nНапиши, когда и о чём:\n• <code>через 30 минут выпить воду</code>\n"
                           "• <code>завтра в 8:00 сдать реферат</code>\n• <code>в 18:30 тренировка</code>\n"
                           f"Часовой пояс: UTC{B.TZ_HOURS:+d}.",
                    "timer": "⏱ <b>Таймер</b>\nНапиши длительность: <code>5 минут</code>, <code>1 ч 30 мин</code>."}[act]
            return await msg.answer(hint, reply_markup=back)
        if act == "notes":
            return await B.show(cq, notes_view(uid))
        if act == "list":
            return await B.show(cq, rem_view(uid))
        if act == "ndel":
            B.db.execute("DELETE FROM notes WHERE id=? AND uid=?", (int(rest[0]), uid))
            B.db.commit()
            return await B.show(cq, notes_view(uid))
        if act == "rdel":
            B.db.execute("UPDATE reminders SET done=1 WHERE id=? AND uid=?", (int(rest[0]), uid))
            B.db.commit()
            return await B.show(cq, rem_view(uid))
        if act == "reward":
            return await msg.answer(await claim_reward(uid), reply_markup=back)
    if pre == "fn":
        if act == "coin":
            return await msg.answer(f"🪙 <b>{random.choice(['Орёл', 'Решка'])}</b>", reply_markup=B.kb([B.btn("🔁 Ещё", "fn:coin"), B.HOME]))
        if act == "dice":
            await msg.answer_dice(emoji="🎲")
            return await msg.answer("🎲 Бросай ещё!", reply_markup=B.kb([B.btn("🔁 Ещё", "fn:dice"), B.HOME]))
        if act == "ball":
            return await msg.answer(f"🎱 Загадай вопрос и нажми кнопку…\n\n🔮 <b>{random.choice(BALL)}</b>",
                                    reply_markup=B.kb([B.btn("🔁 Спросить снова", "fn:ball"), B.HOME]))
        if act == "choice":
            B.set_mode(uid, "tl:choice")
            return await msg.answer(START["choice"], reply_markup=back)
        if act == "horo":
            rows = [[B.btn("🔮 " + s, f"fn:sign:{i}") for i, s in enumerate(SIGNS) if i // 3 == r] for r in range(4)]
            return await msg.answer("🔮 <b>Гороскоп</b>\nВыбери знак. Это развлечение, а не прогноз.",
                                    reply_markup=B.kb(*rows, [B.HOME]))
        quick = {
            "sign": lambda: ("Составь шуточный гороскоп на сегодня для знака «%s»: любовь, работа/учёба, совет дня. "
                             "Весело, добро, 80–120 слов. В конце пометка, что это для развлечения." % SIGNS[int(rest[0]) % 12]),
            "joke": lambda: "Расскажи свежую смешную шутку или короткий анекдот. Без пошлости и оскорблений.",
            "fact": lambda: f"Расскажи один интересный проверяемый факт (случайная тема, номер {random.randint(1, 10**6)}), 2–3 предложения.",
            "quote": lambda: "Дай одну известную цитату великого человека с автором и одной строкой — почему она важна. Если не уверен в авторстве — не называй.",
        }
        if act in quick:
            prompt = quick[act]()
            return await B.run_job(msg, uid, lambda: B.do_chat(msg, uid, prompt, "Отвечай коротко и живо.", save=False, temp=1.0,
                                                               markup=B.kb([B.btn("🔁 Ещё", f"fn:{act}" + (f":{rest[0]}" if rest else "")), B.HOME]),
                                                               kind="fun"), B.STATUS["chat"])
        if act == "quiz":
            from f_study import start_quiz
            return await B.run_job(msg, uid, lambda: start_quiz(msg, uid, "общие знания: интересные вопросы из разных областей",
                                                                B.pget(uid, "hw_cls", 9), "", 5, "quiz"), B.STATUS["chat"])
