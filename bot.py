"""AI 914 — Telegram-бот: чат с ИИ и выбором модели, домашка, фото, файлы, тексты, картинки,
презентации/документы/таблицы, поиск игр и приложений, память, личный кабинет, лимиты, админ-панель.
Нейросети — через Groq (бесплатно); ChatGPT/Claude/Gemini — по желанию через OpenRouter."""
import asyncio
import base64
import html
import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (BotCommand, BufferedInputFile, CallbackQuery, FSInputFile,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)
from aiogram.utils.chat_action import ChatActionSender
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

import helpers as H
import f_chat
import f_create
import f_profile
import f_study
import f_tools
import nav

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ai914")

# ====================== НАСТРОЙКИ ======================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
GROQ_KEY = os.getenv("GROQ_API_KEY", "")
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")  # необязательно: ChatGPT, Claude и др. (платно)
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")          # бесплатно: Google AI Studio
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")      # DeepSeek напрямую (нужен баланс на платформе)
HF_TOKEN = os.getenv("HF_TOKEN", "")                  # Hugging Face: генерация картинок
TAVILY_KEY = os.getenv("TAVILY_API_KEY", "")          # необязательно: поиск в интернете (есть и без ключа)
VT_KEY = os.getenv("VIRUSTOTAL_API_KEY", "")          # необязательно: проверка ссылок
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "60"))        # запросов на человека в сутки
TZ_HOURS = int(os.getenv("TZ_HOURS", "3"))               # сутки считаются по этому часовому поясу (3 = Москва)
COOLDOWN = float(os.getenv("COOLDOWN", "1.5"))           # антиспам: пауза между сообщениями, сек
MAX_CONCURRENT = int(os.getenv("MAX_CONCURRENT", "4"))   # одновременных запросов к нейросетям
HISTORY_N = int(os.getenv("HISTORY_N", "12"))            # сколько прошлых сообщений помнит диалог
DB_PATH = os.getenv("DB_PATH", "ai914.db")
FILE_CHARS = int(os.getenv("FILE_CHARS", "12000"))
VISION_MODEL = os.getenv("VISION_MODEL", "")
FAST_MODEL = os.getenv("FAST_MODEL", "")
STT_MODEL = os.getenv("STT_MODEL", "whisper-large-v3-turbo")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "0"))
BASE = os.path.dirname(os.path.abspath(__file__))
BANNER = next((p for p in (os.path.join(BASE, "assets", n) for n in ("banner.jpg", "logo.jpg"))
               if os.path.exists(p)), "")

# Модели подбираются автоматически при запуске из списков провайдеров (см. refresh_models).
# ключ -> (провайдер, id модели, название)
AVAILABLE: dict[str, tuple[str, str, str]] = {}
DEFAULT_MODEL = ""
EXTRA_RAW = [i for i in os.getenv("EXTRA_MODELS", "").split(";") if i]   # ключ|провайдер|id|Название
FAST_LIST: list[tuple[str, str]] = []     # (провайдер, id) быстрые модели для служебных задач
VISION_LIST: list[str] = []               # модели Groq, понимающие фото
REASONERS: list[str] = []                 # ключи моделей для «глубокого мышления»
VISION_HINTS = ("llama-4", "scout", "maverick", "vision", "-vl", "muse-spark", "qwen3.8", "pixtral")
if VISION_MODEL:
    VISION_LIST.append(VISION_MODEL)
PLAN_LIMITS = {"free": DAILY_LIMIT}  # задел под подписку: позже добавить "pro": 1000
RATE: dict[str, dict] = {}           # последние заголовки лимитов Groq (для админа)

# ====================== ВРЕМЯ ======================
TZ = timezone(timedelta(hours=TZ_HOURS))


def now() -> datetime:
    return datetime.now(TZ)


def today() -> str:
    return now().date().isoformat()


def reset_in() -> str:
    nxt = (now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    s = int((nxt - now()).total_seconds())
    return f"{s // 3600} ч {(s % 3600) // 60} мин"


# ====================== БАЗА ДАННЫХ ======================
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, role TEXT, content TEXT);
CREATE INDEX IF NOT EXISTS h_uid ON history(uid);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, fact TEXT);
CREATE TABLE IF NOT EXISTS stats(day TEXT, kind TEXT, n INTEGER DEFAULT 0, PRIMARY KEY(day, kind));
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, text TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, due INTEGER,
    text TEXT, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS solutions(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, subject TEXT,
    task TEXT, answer TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS mistakes(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, subject TEXT,
    q TEXT, correct TEXT, why TEXT);
""")
USER_COLS = {
    "model": "TEXT DEFAULT 'llama'", "style": "TEXT DEFAULT 'normal'", "lang": "TEXT DEFAULT 'ru'",
    "plan": "TEXT DEFAULT 'free'", "mode": "TEXT DEFAULT 'chat'", "mem_on": "INTEGER DEFAULT 1",
    "day": "TEXT DEFAULT ''", "used": "INTEGER DEFAULT 0", "total": "INTEGER DEFAULT 0",
    "file_name": "TEXT DEFAULT ''", "file_text": "TEXT DEFAULT ''", "last_text": "TEXT DEFAULT ''",
    "subject": "TEXT DEFAULT ''", "notify": "INTEGER DEFAULT 0", "joined": "TEXT DEFAULT ''",
    "prefs": "TEXT DEFAULT '{}'", "bonus": "INTEGER DEFAULT 0", "bonus_day": "TEXT DEFAULT ''",
    "streak": "INTEGER DEFAULT 0", "last_reward": "TEXT DEFAULT ''",
}
_have = {r["name"] for r in db.execute("PRAGMA table_info(users)")}
for _c, _t in USER_COLS.items():
    if _c not in _have:
        db.execute(f"ALTER TABLE users ADD COLUMN {_c} {_t}")
db.commit()


def get_user(uid: int, name: str = "") -> sqlite3.Row:
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        db.execute("INSERT INTO users(id,name,joined) VALUES(?,?,?)", (uid, name, today()))
        db.commit()
        row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    elif name and row["name"] != name:  # имя в Telegram могло измениться
        db.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
        db.commit()
        row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return row


def pget(uid: int, key: str, default=None):
    """Личные настройки пользователя (класс, тема, характер и т. д.) хранятся одним JSON."""
    try:
        return json.loads(get_user(uid)["prefs"] or "{}").get(key, default)
    except ValueError:
        return default


def pset(uid: int, **kw):
    try:
        d = json.loads(get_user(uid)["prefs"] or "{}")
    except ValueError:
        d = {}
    d.update(kw)
    set_user(uid, prefs=json.dumps(d, ensure_ascii=False))


def set_user(uid: int, **kw):
    cols = ", ".join(f"{k}=?" for k in kw)  # ключи — только из нашего кода
    db.execute(f"UPDATE users SET {cols} WHERE id=?", (*kw.values(), uid))
    db.commit()


def set_mode(uid: int, mode: str):
    if get_user(uid)["mode"] != mode:
        db.execute("DELETE FROM history WHERE uid=?", (uid,))
    set_user(uid, mode=mode)


def track(kind: str):
    db.execute("INSERT INTO stats(day,kind,n) VALUES(?,?,1) ON CONFLICT(day,kind) DO UPDATE SET n=n+1",
               (today(), kind))
    db.commit()


def add_hist(uid: int, role: str, content: str):
    db.execute("INSERT INTO history(uid,role,content) VALUES(?,?,?)", (uid, role, content[:6000]))
    db.execute("DELETE FROM history WHERE uid=? AND id NOT IN "
               "(SELECT id FROM history WHERE uid=? ORDER BY id DESC LIMIT 30)", (uid, uid))
    db.commit()


def get_hist(uid: int, n: int | None = None) -> list[dict]:
    rows = db.execute("SELECT role,content FROM history WHERE uid=? ORDER BY id DESC LIMIT ?",
                      (uid, n or HISTORY_N)).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def get_facts(uid: int) -> list[sqlite3.Row]:
    return db.execute("SELECT id,fact FROM memories WHERE uid=? ORDER BY id", (uid,)).fetchall()


def add_fact(uid: int, fact: str):
    if fact.lower() in {r["fact"].lower() for r in get_facts(uid)}:
        return
    db.execute("INSERT INTO memories(uid,fact) VALUES(?,?)", (uid, fact[:200]))
    db.execute("DELETE FROM memories WHERE uid=? AND id NOT IN "
               "(SELECT id FROM memories WHERE uid=? ORDER BY id DESC LIMIT 40)", (uid, uid))
    db.commit()


# ====================== ЛИМИТЫ ======================
def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


def limit_for(u) -> int:
    extra = u["bonus"] if u["bonus_day"] == today() else 0   # награда за серию действует в тот же день
    return PLAN_LIMITS.get(u["plan"], DAILY_LIMIT) + extra


def used_today(u) -> int:
    return u["used"] if u["day"] == today() else 0


def remaining(u) -> int:
    return max(0, limit_for(u) - used_today(u))


def take_quota(uid: int, kind: str = "chat") -> bool:
    u = get_user(uid)
    if is_admin(uid):
        set_user(uid, total=u["total"] + 1)
    else:
        used = used_today(u)
        if used >= limit_for(u):
            set_user(uid, notify=1)  # напишем, когда лимит восстановится
            return False
        set_user(uid, day=today(), used=used + 1, total=u["total"] + 1)
    track(kind)
    return True


def limit_text() -> str:
    return (f"😴 <b>Лимит на сегодня исчерпан</b> ({DAILY_LIMIT} запросов).\n🎁 Забери ежедневную награду в «Планах» — это даёт бонус.\n"
            f"⏳ Восстановится через <b>{reset_in()}</b>, и я напишу тебе об этом.")


LAST_MSG: dict[int, float] = {}


def flood(uid: int) -> bool:
    if is_admin(uid):
        return False
    t = time.monotonic()
    if t - LAST_MSG.get(uid, 0) < COOLDOWN:
        return True
    LAST_MSG[uid] = t
    return False


# ====================== НЕЙРОСЕТИ ======================
class LLMError(Exception):
    def __init__(self, user_msg: str, kind: str = "other"):
        super().__init__(user_msg)
        self.user_msg, self.kind = user_msg, kind


LLM_SEM = asyncio.Semaphore(MAX_CONCURRENT)


class LLM:
    def __init__(self, name: str, base: str, key: str, session: aiohttp.ClientSession):
        self.name, self.base, self.s = name, base, session
        self.h = {"Authorization": f"Bearer {key}"}

    async def models(self) -> set[str]:
        async with self.s.get(f"{self.base}/models", headers=self.h) as r:
            return {m["id"] for m in (await r.json()).get("data", [])}

    async def chat(self, model: str, messages: list, temperature: float = 0.6,
                   max_tokens: int = 2048, json_mode: bool = False, deep: bool = False) -> str:
        base = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        extra: dict = {}
        if json_mode:
            extra["response_format"] = {"type": "json_object"}
        if self.name == "groq":
            if "gpt-oss" in model:
                extra["reasoning_effort"] = "high" if deep else "low"
            elif "qwen3" in model or "deepseek-r1" in model:
                extra["reasoning_format"] = "hidden"
        payload = {**base, **extra}
        for attempt in range(3):
            async with LLM_SEM:
                async with self.s.post(f"{self.base}/chat/completions", json=payload, headers=self.h) as r:
                    status, body = r.status, None
                    if status == 200:
                        data = await r.json()
                        RATE[self.name] = {k: v for k, v in r.headers.items() if k.lower().startswith("x-ratelimit")}
                        return H.strip_think(data["choices"][0]["message"].get("content") or "")
                    body = (await r.text())[:400]
                    retry_after = r.headers.get("retry-after", "3")
            log.warning("%s %s: %s", self.name, status, body)
            if status == 429:
                try:
                    wait = float(retry_after)
                except ValueError:
                    wait = 3
                if attempt < 2 and wait <= 8:
                    await asyncio.sleep(wait + 0.5)
                    continue
                raise LLMError("⏳ ИИ сейчас перегружен (лимиты API). Попробуй через минуту.", "rate")
            if status == 413:
                raise LLMError("📏 Слишком большой запрос. Попробуй короче или другой файл.", "toolarge")
            if status == 400 and extra and "model" not in body.lower()[:120]:
                payload, extra = base, {}  # часть параметров модель не поддерживает — пробуем без них
                continue
            if status in (400, 404) and "model" in body.lower():
                raise LLMError("🤖 Эта модель сейчас недоступна. Выбери другую.", "model")
            if status in (401, 403):
                raise LLMError("🔑 Проблема с ключом API. Сообщи администратору.", "auth")
            raise LLMError("⚠️ Ошибка нейросети. Попробуй ещё раз чуть позже.")
        raise LLMError("⚠️ Ошибка нейросети.")

    async def transcribe(self, audio: bytes) -> str:
        form = aiohttp.FormData()
        form.add_field("file", audio, filename="voice.ogg", content_type="audio/ogg")
        form.add_field("model", STT_MODEL)
        async with self.s.post(f"{self.base}/audio/transcriptions", data=form, headers=self.h) as r:
            if r.status != 200:
                log.warning("STT %s: %s", r.status, (await r.text())[:300])
                raise LLMError("🎙 Не удалось распознать голос. Попробуй написать текстом.")
            return ((await r.json()).get("text") or "").strip()


PROV: dict[str, LLM] = {}
http: aiohttp.ClientSession


def groq() -> LLM:
    return PROV["groq"]


SKIP_WORDS = ("whisper", "guard", "tts", "orpheus", "compound", "safeguard", "embed", "image", "audio",
              "live", "robotics", "imagen", "veo", "aqa", "transcribe", "moderation", "playai")
FAMILIES = [  # (подстрока в id, семейство, красивое имя)
    ("gpt-oss", "gptoss", "GPT-OSS"), ("llama", "llama", "Llama"), ("qwen", "qwen", "Qwen"),
    ("deepseek", "deepseek", "DeepSeek"), ("kimi", "kimi", "Kimi"), ("gemini", "gemini", "Gemini"),
    ("gemma", "gemma", "Gemma"), ("mistral", "mistral", "Mistral"), ("muse", "muse", "Muse"),
]


def family_of(model_id: str) -> tuple[str, str]:
    low = model_id.lower()
    for sub, fam, nice in FAMILIES:
        if sub in low:
            return fam, nice
    return "other", "Модель"


def model_key(prov: str, mid: str) -> str:
    return f"{prov[0]}{zlib.crc32(mid.encode()):x}"  # короткий и стабильный ключ для кнопок


def model_label(prov: str, mid: str) -> str:
    fam, nice = family_of(mid)
    tail = mid.split("/")[-1]
    tail = tail.replace("models/", "")
    label = f"{nice} · {tail}" if fam != "other" else tail
    return label[:38] + (" ⚡" if is_small(mid) else "")


def is_small(mid: str) -> bool:
    return bool(re.search(r"(?<![\d.])(1b|3b|7b|8b|9b|12b|14b|17b|20b)(?!\d)|instant|flash-lite|lite", mid.lower()))


def size_hint(mid: str) -> int:
    m = re.search(r"(\d+)b", mid.lower())
    return int(m.group(1)) if m else 50


async def refresh_models() -> str:
    """Подбор моделей: берём то, что реально отдаёт провайдер сейчас (названия у Groq часто меняются)."""
    global AVAILABLE, VISION_LIST, FAST_LIST, REASONERS, DEFAULT_MODEL
    found: dict[str, tuple[str, str, str]] = {}
    fast: list[tuple[str, str]] = []
    errors = []
    for name, prov in PROV.items():
        try:
            ids = sorted(await prov.models())
        except Exception as e:
            log.exception("Список моделей %s не получен", name)
            errors.append(name)
            continue
        ids = [i.replace("models/", "") if name == "gemini" else i for i in ids]
        ids = [i for i in ids if not any(w in i.lower() for w in SKIP_WORDS)]
        if name == "gemini":  # у Google много версий: оставляем свежие flash/pro без экспериментальных
            ids = [i for i in ids if i.startswith("gemini") and not any(x in i for x in ("preview-", "exp", "-001", "-002", "thinking"))]
            ids.sort(key=lambda i: [int(x) for x in re.findall(r"\d+", i)][:3], reverse=True)
            picked = []
            for kind in ("flash", "pro"):
                picked += [i for i in ids if kind in i and "lite" not in i][:1]
            ids = picked or ids[:2]
        if name == "deepseek":
            ids = [i for i in ids if i.startswith("deepseek")]
        for mid in ids:
            found[model_key(name, mid)] = (name, mid, model_label(name, mid))
    if OPENROUTER_KEY and "openrouter" in PROV:
        for k, mid, label in (("or_gpt", "openai/gpt-4o-mini", "ChatGPT (OpenRouter)"),
                              ("or_claude", "anthropic/claude-3.5-haiku", "Claude (OpenRouter)")):
            found[k] = ("openrouter", mid, label)
    for item in EXTRA_RAW:
        p = item.split("|")
        if len(p) == 4:
            found[p[0].strip()] = (p[1].strip(), p[2].strip(), p[3].strip())
    # служебные списки строим по ВСЕМ моделям Groq (быстрые для мелких задач, зрячие для фото)
    groq_ids = [v[1] for v in found.values() if v[0] == "groq"]
    ordered = sorted(groq_ids, key=lambda i: (not is_small(i), size_hint(i)))
    if FAST_MODEL:
        ordered.insert(0, FAST_MODEL)
    FAST_LIST = [("groq", i) for i in ordered] + [(v[0], v[1]) for v in found.values()
                                                   if v[0] == "gemini" and is_small(v[1])] or FAST_LIST
    vis = [i for i in groq_ids if any(h in i.lower() for h in VISION_HINTS)]
    if VISION_MODEL and VISION_MODEL not in vis:
        vis.insert(0, VISION_MODEL)
    VISION_LIST = vis or VISION_LIST
    # пользователю показываем только лучшие модели каждого семейства
    best = curate(found)
    if best:
        AVAILABLE = best
    REASONERS = sorted((k for k, v in AVAILABLE.items() if family_of(v[1])[0] in ("gptoss", "deepseek", "qwen")
                        or "pro" in v[1] or "reason" in v[1]), key=lambda k: rank(AVAILABLE[k][1]))
    DEFAULT_MODEL = min(AVAILABLE, key=lambda k: rank(AVAILABLE[k][1])) if AVAILABLE else ""
    log.info("Модели (показаны): %s | быстрые: %s | vision: %s | ошибки: %s", [v[1] for v in AVAILABLE.values()],
             FAST_LIST[:3], VISION_LIST, errors)
    return "\n".join(f"• {v[2]} — {v[1]}" for v in AVAILABLE.values()) or "Нет моделей (проверь ключи API)."


def quality(mid: str) -> int:
    low = mid.lower()
    if "maverick" in low:
        return 120
    if "scout" in low:
        return 60
    if "pro" in low and "gemini" in low:
        return 200
    if "reasoner" in low:
        return 150
    return size_hint(mid)


PREFER = ("gpt-oss", "deepseek", "gemini", "qwen", "llama", "kimi")   # порядок надёжности для умолчания и запасных


def rank(mid: str) -> tuple:
    low = mid.lower()
    fam = next((i for i, p in enumerate(PREFER) if p in low), len(PREFER))
    if "gemini" in low and "pro" in low:
        fam = 0.5      # pro-версия Gemini — одна из сильнейших
    return (fam, -quality(mid))


def curate(found: dict) -> dict:
    """Оставляет по одной лучшей модели на семейство (крупнейшую), без мелких «быстрых» версий."""
    by_fam: dict[tuple, tuple] = {}
    for k, v in found.items():
        if v[0] == "openrouter" or k in {x.split("|")[0].strip() for x in EXTRA_RAW}:
            by_fam[(k,)] = (k, v)          # вручную добавленные — оставляем как есть
            continue
        fam = (v[0], family_of(v[1])[0], "pro" if "pro" in v[1] and v[0] == "gemini" else "")
        if fam not in by_fam or quality(v[1]) > quality(by_fam[fam][1][1]):
            by_fam[fam] = (k, v)
    picked = {k: v for k, v in by_fam.values() if quality(v[1]) >= 30 or v[0] == "gemini"}
    picked = picked or {k: v for k, v in by_fam.values()}
    ordered = sorted(picked.items(), key=lambda kv: rank(kv[1][1]))
    return {k: (v[0], v[1], model_label(v[0], v[1]).replace(" ⚡", "")) for k, v in ordered[:6]}


def pick_model(u, mk: str | None = None) -> tuple[str, str, str]:
    if not AVAILABLE:
        raise LLMError("🤖 Нейросети пока не подключились. Попробуй через минуту.", "model")
    return (AVAILABLE.get(mk or "") or AVAILABLE.get(u["model"]) or AVAILABLE.get(DEFAULT_MODEL)
            or next(iter(AVAILABLE.values())))


async def ask(u, messages: list, mk: str | None = None, deep: bool = False, **kw) -> str:
    """Запрос к выбранной модели; при сбое (модель пропала, лимит, ошибка) автоматически пробуем другие —
    сначала остальные лучшие модели, затем быстрые запасные. Пользователь не видит перебоев."""
    first = pick_model(u, mk)
    chain = [first] + [v for v in AVAILABLE.values() if v[:2] != first[:2]] + \
            [(p, m, m) for p, m in FAST_LIST if (p, m) != first[:2] and (p, m) not in {x[:2] for x in AVAILABLE.values()}]
    last: LLMError | None = None
    for prov, model_id, _ in chain[:7]:
        if prov not in PROV:
            continue
        try:
            return await PROV[prov].chat(model_id, messages, deep=deep, **kw)
        except LLMError as e:
            last = e
            log.warning("модель %s не ответила (%s), пробую следующую", model_id, e.kind)
            if e.kind == "toolarge":
                raise
    raise last or LLMError("🤖 Нейросети пока не подключились. Попробуй через минуту.", "model")


async def fast_chat(messages: list, **kw) -> str:
    """Служебные задачи (перефраз, память, подбор приложений): перебираем быстрые модели по очереди."""
    last = None
    for prov, mid in FAST_LIST or [(p, v) for p, v in [(x[0], x[1]) for x in AVAILABLE.values()]]:
        if prov not in PROV:
            continue
        try:
            return await PROV[prov].chat(mid, messages, **kw)
        except LLMError as e:
            last = e
            if e.kind == "toolarge":
                raise
    raise last or LLMError("🤖 Нейросети пока не подключились. Попробуй через минуту.", "model")


# ====================== ПРОМПТЫ ======================
TEXT_KINDS = {
    "post": ("📝 Пост", "Напиши тему и площадку (Telegram, Instagram, VK…) — сделаю готовый пост.",
             "Ты копирайтер. Пиши цепляющие посты для соцсетей, с эмодзи и хэштегами, готовые к публикации."),
    "desc": ("🛍 Описание", "Напиши, что описать (товар, услугу, канал, профиль) и для кого.",
             "Ты копирайтер. Пиши привлекательные, честные описания без воды."),
    "script": ("🎬 Сценарий", "Напиши идею: формат (ролик, сценка, подкаст), длительность и тон.",
               "Ты сценарист. Пиши сценарии с репликами, ремарками и структурой по сценам."),
    "essay": ("📖 Сочинение", "Напиши тему, класс и примерный объём.",
              "Ты учитель литературы. Пиши сочинения с планом, тезисами, аргументами и выводом."),
    "translate": ("🌐 Перевод", "Пришли текст и укажи язык. Без уточнения: с русского на английский, "
                                 "с других — на русский.",
                  "Ты профессиональный переводчик. Переводи точно, сохраняя стиль. Выводи только перевод."),
    "fix": ("✏️ Исправить ошибки", "Пришли текст — исправлю орфографию, пунктуацию и стиль.",
            "Ты редактор. Исправь ошибки и улучшь читаемость, не меняя смысл. Сначала выведи исправленный "
            "текст, затем коротко перечисли главные правки."),
    "ideas": ("💡 Идеи", "Напиши, для чего нужны идеи (название, подарок, бизнес, тема).",
              "Ты генератор идей. Дай 10 разнообразных идей с короткими пояснениями."),
    "simple": ("🧒 Объясни просто", "Напиши тему или вставь сложный текст — объясню простыми словами.",
               "Ты объясняешь сложное простыми словами, с примерами из жизни и без жаргона."),
}

MEM_PROMPT = ("Из сообщения пользователя вытащи устойчивые факты о нём, полезные для будущих разговоров "
              "(имя, город, профессия, учёба, интересы, предпочтения). Не сохраняй здоровье, деньги, пароли, "
              "номера документов, политику, религию, интимное и разовые просьбы. "
              'Верни JSON: {"facts": ["коротко, от третьего лица"]} или {"facts": []}.')

TEXT_HOOKS: list = []     # async (message, uid, u, text) -> bool   — модули перехватывают тексты своих режимов
PHOTO_HOOKS: list = []    # async (message, uid, u) -> bool
DOC_HOOKS: list = []      # async (message, uid, u, name, text) -> bool
SYSTEM_HOOKS: list = []   # (u) -> str   — добавки к системному промпту (характер и т. п.)
BG_HOOKS: list = []       # async (bot) -> None  — раз в минуту (напоминания)


def build_system(u, extra: str = "") -> str:
    style = {"short": "Отвечай кратко.", "normal": "Отвечай ясно и по делу.",
             "long": "Отвечай подробно, с примерами."}.get(u["style"], "")
    lang = ("Отвечай на русском, если пользователь не пишет на другом языке."
            if u["lang"] == "ru" else "Reply in English unless the user writes in another language.")
    title = pick_model(u)[2] if AVAILABLE else "нейросети"
    s = (f"Ты — AI 914, дружелюбный ИИ-ассистент в Telegram. {style} {lang} "
         "Форматируй простым Markdown: **жирный**, списки, ```код```. Без таблиц и LaTeX. "
         f"Если спросят, какая ты модель, скажи: работаю на {title}; не выдавай себя за другую модель.")
    for hook in SYSTEM_HOOKS:
        add = hook(u)
        if add:
            s += " " + add
    if extra:
        s += " " + extra
    facts = get_facts(u["id"]) if u["mem_on"] else []
    if facts:
        s += "\nЧто известно о пользователе (используй только если уместно):\n- " + "\n- ".join(f["fact"] for f in facts)
    return s


# ====================== ОТПРАВКА И КНОПКИ ======================
def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


HOME = btn("🏠 Меню", "m:home")
CANCEL_KB = kb([btn("❌ Отмена", "x:cancel")])


def after_kb(mode: str) -> InlineKeyboardMarkup:
    rows = [[btn("🔁 Повторить", "x:again"), HOME]]
    if mode == "files":
        rows.insert(0, [btn("📄 Скачать в Word", "f:docx")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_long(message: Message, text: str, reply_markup=None):
    parts = H.split_text(text)
    for i, part in enumerate(parts):
        markup = reply_markup if i == len(parts) - 1 else None
        try:
            await message.answer(H.md_to_html(part), disable_web_page_preview=True, reply_markup=markup)
        except Exception:  # сломанная разметка — шлём как есть
            await message.answer(part, parse_mode=None, reply_markup=markup)


async def show(cq: CallbackQuery, view: tuple):
    """Редактирует текстовое сообщение, а если нельзя (фото) — шлёт новое."""
    try:
        await cq.message.edit_text(view[0], reply_markup=view[1])
    except Exception:
        await cq.message.answer(view[0], reply_markup=view[1])


async def quiet(coro):
    try:
        await coro
    except Exception:
        pass


WELCOME = ("<b>AI 914</b>\n\n"
           "Твой персональный ИИ-ассистент с памятью, генерацией и многими полезными функциями.\n"
           "В каждом разделе есть подсказка, что там внутри. Заполни «Анкету» в Кабинете — тогда ответы будут точнее.\n\n"
           "Выбери, что хочешь сделать:")
_banner_id: str | None = None


def menu_kb() -> InlineKeyboardMarkup:
    return kb(
        [btn("Чат с ИИ", "n:chat"), btn("Учёба", "n:study")],
        [btn("Создание", "n:create"), btn("Файлы и фото", "m:files")],
        [btn("Интернет", "n:web"), btn("Инструменты", "n:tools")],
        [btn("Развлечения", "n:fun"), btn("Планы", "n:plans")],
        [btn("Работа", "n:work"), btn("Память", "m:mem")],
        [btn("Кабинет", "m:prof"), btn("Настройки", "m:set")])


async def send_welcome(message: Message):
    global _banner_id
    try:
        if _banner_id:
            await message.answer_photo(_banner_id, caption=WELCOME, reply_markup=menu_kb())
        elif BANNER:
            m = await message.answer_photo(FSInputFile(BANNER), caption=WELCOME, reply_markup=menu_kb())
            _banner_id = m.photo[-1].file_id
        else:
            await message.answer(WELCOME, reply_markup=menu_kb())
    except Exception:
        log.exception("welcome")
        await message.answer(WELCOME, reply_markup=menu_kb())


# ---------- экраны ----------
def texts_view() -> tuple:
    btns = [btn(v[0], f"tx:{k}") for k, v in TEXT_KINDS.items()]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)] + [[HOME]]
    return "✍️ <b>Тексты и идеи</b>\nВыбери, что нужно написать:", InlineKeyboardMarkup(inline_keyboard=rows)


def settings_view(u) -> tuple:
    cur = u["model"] if u["model"] in AVAILABLE else DEFAULT_MODEL
    rows = [[btn(("✅ " if k == cur else "") + v[2], f"set:model:{k}")] for k, v in AVAILABLE.items()]
    rows.append([btn(("✅ " if u["style"] == k else "") + t, f"set:style:{k}")
                 for k, t in (("short", "Кратко"), ("normal", "Обычно"), ("long", "Подробно"))])
    rows.append([btn(("✅ " if u["lang"] == k else "") + t, f"set:lang:{k}")
                 for k, t in (("ru", "🇷🇺 Русский"), ("en", "🇬🇧 English"))])
    rows.append([btn("🧠 Память: " + ("вкл ✅" if u["mem_on"] else "выкл"), f"set:mem:{0 if u['mem_on'] else 1}")])
    rows.append([HOME])
    return f"⚙️ <b>Настройки</b>\nМодель (доступно: {len(AVAILABLE)}), стиль ответов, язык и память.", InlineKeyboardMarkup(inline_keyboard=rows)


def limits_text(u) -> str:
    if is_admin(u["id"]):
        body = "♾ У тебя нет ограничений (админ)."
    else:
        used, lim = used_today(u), limit_for(u)
        filled = round(10 * used / lim) if lim else 10
        body = (f"{'█' * filled}{'░' * (10 - filled)}\n"
                f"Использовано: <b>{used}</b> из <b>{lim}</b>\nОсталось: <b>{remaining(u)}</b>\n"
                f"⏳ Сброс через: <b>{reset_in()}</b>")
    return f"📊 <b>Лимиты и использование</b>\n\n{body}\n\n📈 Всего запросов: <b>{u['total']}</b>"


def profile_view(u) -> tuple:
    facts = len(get_facts(u["id"]))
    style = {"short": "кратко", "normal": "обычно", "long": "подробно"}.get(u["style"], "")
    nick = pget(u["id"], "nick") or u["name"] or "—"
    age = pget(u["id"], "age")
    text = (f"👤 <b>Мой профиль</b>\n\n🆔 <code>{u['id']}</code>\n📛 Обращение: <b>{html.escape(str(nick))}</b>"
            f"{f' · возраст: <b>{age}</b>' if age else ''}\n"
            f"🎫 Тариф: <b>{'Free' if u['plan'] == 'free' else html.escape(u['plan'])}</b>\n"
            f"🤖 Модель: <b>{html.escape(pick_model(u)[2])}</b>\n🎛 Стиль: {style} · язык: {u['lang']}\n"
            f"🧠 Память: {'вкл' if u['mem_on'] else 'выкл'} ({facts} фактов)\n"
            f"📅 С нами с: {u['joined'] or '—'}\n\n" + limits_text(u).split("\n\n", 1)[1])
    rows = [[btn("Анкета (имя, возраст, интересы)", "pf:home")],
            [btn("Лимиты", "m:lim"), btn("История", "h:show")],
            [btn("Память", "m:mem"), btn("Настройки", "m:set")],
            [btn("Награда дня", "pl:reward"), btn("Отзыв", "m:fb")]]
    if is_admin(u["id"]):
        rows.append([btn("🛠 Админка", "ad:home")])
    return text, kb(*rows, [HOME])


def hist_view(uid: int) -> tuple:
    items = get_hist(uid, 8)
    if not items:
        body = "История пуста."
    else:
        body = "\n\n".join(("🙂 " if i["role"] == "user" else "🤖 ") + html.escape(i["content"][:160]) +
                           ("…" if len(i["content"]) > 160 else "") for i in items)
    return (f"📜 <b>История диалога</b> (последние сообщения)\n\n{body}",
            kb([btn("🧹 Очистить историю", "h:clear")], [btn("👤 Профиль", "m:prof"), HOME]))


def mem_view(uid: int) -> tuple:
    u, facts = get_user(uid), get_facts(uid)
    lines = [f"{i}. {html.escape(f['fact'])}" for i, f in enumerate(facts, 1)] or ["Пока ничего не запомнил."]
    text = ("🧠 <b>Память</b>\nЗапоминаю важное о тебе, чтобы отвечать точнее. "
            "Добавить вручную: «запомни: …».\n\n" + "\n".join(lines))
    nums = [btn(f"🗑 {i}", f"mem:del:{f['id']}") for i, f in enumerate(facts, 1)]
    rows = [nums[i:i + 5] for i in range(0, len(nums), 5)]
    if facts:
        rows.append([btn("🗑 Очистить всё", "mem:clear")])
    rows.append([btn("Память: " + ("вкл ✅" if u["mem_on"] else "выкл"), "mem:tog"), HOME])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def admin_view() -> tuple:
    return ("🛠 <b>Админ-панель</b>",
            kb([btn("📊 Статистика", "ad:stats"), btn("🔄 Проверить модели", "ad:models")],
               [btn("📡 Лимиты API", "ad:rate"), btn("📣 Рассылка", "ad:bc")], [HOME]))


MODE_TEXT = {
    "files": "📁 <b>Файлы и фото</b>\nПришли файл (PDF, DOCX, XLSX, PPTX, TXT, CSV) или фото. Перескажу, найду нужное "
             "и отвечу на вопросы. В подписи к файлу можно сразу написать вопрос.",
    "apps": "🔍 <b>Игры и приложения</b>\nНапиши, что ищешь: «трекер привычек», «игры-головоломки», «учить английский». "
            "Покажу варианты, дам совет и ссылку на Google Play.",
}
STATUS = {"chat": "💭 Думаю…", "img": "🎨 Рисую…", "doc": "📝 Собираю файл…", "vision": "👀 Смотрю на фото…",
          "file": "📖 Читаю файл…", "apps": "🔍 Ищу…"}


# ====================== ЗАПУСК ЗАДАЧ (отмена, защита от дублей) ======================
TASKS: dict[int, asyncio.Task] = {}


_LAST_ALERT: dict[str, float] = {}


async def notify_admins(bot: Bot, text: str):
    """Сообщение администраторам об ошибке (не чаще раза в 10 минут на один и тот же текст)."""
    key = text[:60]
    if time.time() - _LAST_ALERT.get(key, 0) < 600:
        return
    _LAST_ALERT[key] = time.time()
    for a in ADMIN_IDS:
        await quiet(bot.send_message(a, f"⚠️ {html.escape(text)}"))


async def run_job(message: Message, uid: int, factory, label: str = STATUS["chat"]):
    if uid in TASKS:
        return await message.answer("⏳ Я ещё занят прошлым запросом. Подожди немного или нажми «Отмена».")
    status = await message.answer(label, reply_markup=CANCEL_KB)
    task = asyncio.create_task(factory())
    TASKS[uid] = task
    try:
        await task
    except asyncio.CancelledError:
        if not task.cancelled():
            raise
        return await quiet(status.edit_text("❌ Отменено.", reply_markup=None))
    except LLMError as e:
        return await quiet(status.edit_text(e.user_msg, reply_markup=None))
    except Exception as e:
        log.exception("job failed")
        await notify_admins(message.bot, f"Ошибка у пользователя {uid}: {type(e).__name__}: {str(e)[:300]}")
        return await quiet(status.edit_text("⚠️ Что-то пошло не так. Попробуй ещё раз.", reply_markup=None))
    finally:
        TASKS.pop(uid, None)
    await quiet(status.delete())


async def after_answer(message: Message, uid: int):
    if is_admin(uid):
        return
    rem = remaining(get_user(uid))
    if 0 < rem <= 3:
        await message.answer(f"ℹ️ Осталось запросов сегодня: <b>{rem}</b>")
    elif rem == 0:
        await message.answer(limit_text())


# ====================== ФУНКЦИИ ======================
async def extract_memory(uid: int, text: str):
    try:
        out = await fast_chat([{"role": "system", "content": MEM_PROMPT},
                              {"role": "user", "content": text}],
                             temperature=0, max_tokens=200, json_mode=True)
        for f in H.parse_json(out).get("facts", []):
            if isinstance(f, str) and 3 < len(f.strip()) <= 140:
                add_fact(uid, f.strip())
    except Exception:
        log.debug("memory extraction failed", exc_info=True)


_bg: set = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def do_chat(message: Message, uid: int, text: str, extra: str = "", *, mk: str | None = None,
                  deep: bool = False, temp: float = 0.6, markup=None, kind: str = "chat",
                  save: bool = True, max_tokens: int = 2048) -> str:
    if not take_quota(uid, kind):
        await message.answer(limit_text())
        return ""
    u = get_user(uid)
    msgs = [{"role": "system", "content": build_system(u, extra)}, *get_hist(uid), {"role": "user", "content": text}]
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await ask(u, msgs, mk=mk, deep=deep, temperature=temp, max_tokens=max_tokens)
    if not ans:
        await message.answer("🤔 Получился пустой ответ. Попробуй переформулировать.")
        return ""
    if save:
        add_hist(uid, "user", text)
        add_hist(uid, "assistant", ans)
    await send_long(message, ans, markup or after_kb(u["mode"]))
    await after_answer(message, uid)
    if u["mem_on"] and u["mode"] == "chat" and len(text) >= 15 and save:
        spawn(extract_memory(uid, text))
    return ans


async def vision_text(uid: int, image_b64: str, prompt: str, extra: str = "", max_tokens: int = 3000) -> str:
    """Отправляет фото в модель, умеющую видеть; если одна пропала — пробует следующую."""
    u = get_user(uid)
    content = [{"type": "text", "text": f"{build_system(u, extra)}\n\nЗадание: {prompt}"},
               {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}]
    cands = [("groq", m) for m in VISION_LIST]
    cands += [(v[0], v[1]) for v in AVAILABLE.values() if v[0] == "gemini"]  # Gemini тоже видит фото
    if not cands:
        raise LLMError("👀 Сейчас нет модели, которая умеет читать фото. Опиши задание текстом "
                       "или добавь GEMINI_API_KEY (бесплатно).", "model")
    last = None
    for prov, model in cands:
        if prov not in PROV:
            continue
        try:
            return await PROV[prov].chat(model, [{"role": "user", "content": content}], max_tokens=max_tokens)
        except LLMError as e:
            last = e
            if e.kind == "toolarge":
                raise
    raise last or LLMError("👀 Не получилось разобрать фото.", "model")


async def do_vision(message: Message, uid: int, image_b64: str, prompt: str, extra: str, markup=None):
    if not take_quota(uid, "vision"):
        return await message.answer(limit_text())
    u = get_user(uid)
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await vision_text(uid, image_b64, prompt, extra)
    add_hist(uid, "user", f"[фото] {prompt}")
    add_hist(uid, "assistant", ans or "")
    await send_long(message, ans or "Не получилось разобрать фото. Пришли его чётче.", markup or after_kb(u["mode"]))
    await after_answer(message, uid)


async def do_apps(message: Message, uid: int, query: str):
    if not take_quota(uid, "apps"):
        return await message.answer(limit_text())
    u = get_user(uid)
    term = query
    try:
        term = await fast_chat([
            {"role": "system", "content": "Turn the request into a 2-4 word app store search query in the "
                                          "language of the request. Output only the query."},
            {"role": "user", "content": query}], temperature=0, max_tokens=30) or query
    except LLMError:
        pass
    term = term.strip().strip('"«»')[:80]
    async with http.get("https://itunes.apple.com/search", timeout=aiohttp.ClientTimeout(total=20),
                        params={"term": term, "entity": "software", "country": "ru", "limit": 6}) as r:
        data = await r.json(content_type=None) if r.status == 200 else {}
    apps = data.get("results", [])
    lines = [f"🔍 <b>{html.escape(term)}</b>\n\n📱 <b>iPhone (App Store):</b>"]
    for a in apps:
        rating = f"⭐ {a['averageUserRating']:.1f} · " if a.get("averageUserRating") else ""
        lines.append(f"• <a href=\"{html.escape(a['trackViewUrl'], quote=True)}\">{html.escape(a['trackName'])}</a>"
                     f" — {rating}{html.escape(a.get('formattedPrice', ''))} · {html.escape(a.get('primaryGenreName', ''))}")
    if not apps:
        lines.append("ничего не нашёл")
    lines.append(f"\n🤖 <b>Android:</b> <a href=\"https://play.google.com/store/search?q={quote(term)}&c=apps\">"
                 "открыть поиск в Google Play</a>")
    if apps:  # описание и помощь с выбором
        brief = "\n".join(f"- {a['trackName']}: {a.get('averageUserRating', 0):.1f}★, "
                          f"{a.get('formattedPrice', '')}; {(a.get('description') or '')[:200]}" for a in apps[:5])
        try:
            tip = await fast_chat([
                {"role": "system", "content": "Ты помогаешь выбрать приложение. По запросу и списку выбери 1–2 "
                                              "лучших и объясни выбор в 2–3 коротких предложениях на русском."},
                {"role": "user", "content": f"Запрос: {query}\n{brief}"}], max_tokens=250)
            if tip:
                lines.append(f"\n💡 <b>Совет:</b> {html.escape(tip)}")
        except LLMError:
            pass
    await message.answer("\n".join(lines), disable_web_page_preview=True, reply_markup=after_kb("apps"))
    await after_answer(message, uid)


async def do_file_question(message: Message, uid: int, question: str):
    u = get_user(uid)
    if not u["file_text"]:
        return await message.answer("📁 Сначала пришли файл (PDF, DOCX, XLSX, PPTX, TXT, CSV) или фото.")
    if not take_quota(uid, "file"):
        return await message.answer(limit_text())
    ctx = H.pick_context(u["file_text"], question, FILE_CHARS)
    task = question or "Сделай краткое содержание: главные мысли, ключевые цифры и выводы."
    extra = "Ты анализируешь файл пользователя. Отвечай по его содержимому; если ответа в файле нет — так и скажи."
    msgs = [{"role": "system", "content": build_system(u, extra)}, *get_hist(uid, 6),
            {"role": "user", "content": f"Файл «{u['file_name']}» (фрагменты):\n\"\"\"\n{ctx}\n\"\"\"\n\nЗадание: {task}"}]
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await ask(u, msgs)
    add_hist(uid, "user", f"[про файл {u['file_name']}] {task}")
    add_hist(uid, "assistant", ans)
    await send_long(message, ans or "Не нашёл ответа в файле.", after_kb("files"))
    await after_answer(message, uid)


async def do_feedback(message: Message, uid: int, text: str):
    u = get_user(uid)
    set_mode(uid, "chat")
    if not ADMIN_IDS:
        return await message.answer("💌 Спасибо! (Получатель отзывов пока не настроен.)")
    for admin in ADMIN_IDS:
        await quiet(message.bot.send_message(
            admin, f"💌 <b>Отзыв</b> от {html.escape(u['name'] or '')} (<code>{uid}</code>):\n{html.escape(text[:3500])}"))
    await message.answer("💌 Спасибо! Отзыв отправлен.", reply_markup=kb([HOME]))


PENDING_BC: dict[int, str] = {}


async def dispatch_text(message: Message, text: str, uid: int | None = None, name: str = ""):
    uid = uid or message.from_user.id
    u = get_user(uid, name or message.from_user.full_name)
    mode = u["mode"]
    m = re.match(r"^\s*(?:запомни|remember)\s*[:,—-]?\s*(.{3,200})$", text, re.I | re.S)
    if m and mode not in ("feedback", "bc"):
        if not u["mem_on"]:
            return await message.answer("🧠 Память выключена. Включи её в ⚙️ Настройках.")
        add_fact(uid, m.group(1).strip())
        return await message.answer("🧠 Запомнил!", reply_markup=kb([btn("🧠 Память", "m:mem"), HOME]))
    if mode == "feedback":
        return await do_feedback(message, uid, text)
    if mode == "bc" and is_admin(uid):
        PENDING_BC[uid] = text
        return await message.answer(f"📣 Отправить всем пользователям?\n\n{html.escape(text[:1500])}",
                                    reply_markup=kb([btn("✅ Отправить", "ad:send"), btn("❌ Отмена", "ad:cancel")]))
    set_user(uid, last_text=text)
    for hook in TEXT_HOOKS:  # модули (чат, учёба, создание, инструменты) берут свои режимы
        if await hook(message, uid, u, text):
            return
    if mode == "apps":
        factory, label = (lambda: do_apps(message, uid, text)), STATUS["apps"]
    elif mode == "files":
        factory, label = (lambda: do_file_question(message, uid, text)), STATUS["file"]
    elif mode.startswith("text:") and mode[5:] in TEXT_KINDS:
        extra = TEXT_KINDS[mode[5:]][2]
        factory, label = (lambda: do_chat(message, uid, text, extra)), STATUS["chat"]
    else:
        factory, label = (lambda: do_chat(message, uid, text)), STATUS["chat"]
    await run_job(message, uid, factory, label)


# ====================== ХЕНДЛЕРЫ ======================
router = Router()
SLOW = "Слишком часто. Подожди секунду и повтори."


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message):
    get_user(message.from_user.id, message.from_user.full_name)
    set_mode(message.from_user.id, "chat")
    await send_welcome(message)


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "ℹ️ <b>Что я умею</b>\nПросто напиши вопрос, пришли фото задания, файл или голосовое. "
        "В /menu — разделы с подсказками: чат, учёба (классы 5–11), создание, интернет, инструменты, "
        "развлечения, планы, работа.\n\n"
        "/menu — главное меню\n/profile — профиль\n/model — выбрать нейросеть\n/limits — лимиты\n"
        "/memory — память\n/history — история диалога\n/cancel — отменить запрос\n/feedback — написать нам")


@router.message(Command("profile"))
async def cmd_profile(message: Message):
    await send_view(message, profile_view(get_user(message.from_user.id, message.from_user.full_name)))


@router.message(Command("model"))
async def cmd_model(message: Message):
    set_mode(message.from_user.id, "chat")
    await message.answer("🤖 Выбор нейросети — в разделе «Чат с ИИ».", reply_markup=kb([btn("Открыть", "n:chat")], [HOME]))


@router.message(Command("limits"))
async def cmd_limits(message: Message):
    await message.answer(limits_text(get_user(message.from_user.id, message.from_user.full_name)),
                         reply_markup=kb([HOME]))


@router.message(Command("memory"))
async def cmd_memory(message: Message):
    await send_view(message, mem_view(message.from_user.id))


@router.message(Command("history"))
async def cmd_history(message: Message):
    await send_view(message, hist_view(message.from_user.id))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message):
    t = TASKS.get(message.from_user.id)
    if t:
        t.cancel()
    else:
        await message.answer("Сейчас нечего отменять.")


@router.message(Command("feedback"))
async def cmd_feedback(message: Message):
    set_mode(message.from_user.id, "feedback")
    await message.answer("💌 Напиши отзыв, идею или сообщение об ошибке — я передам администратору.")


@router.message(Command("admin"))
@router.message(Command("stats"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("🔒 Только для администратора. Свой ID см. в /profile и "
                                    "добавь его в переменную ADMIN_IDS.")
    await send_view(message, admin_view())


async def send_view(message: Message, view: tuple):
    await message.answer(view[0], reply_markup=view[1])


@router.callback_query(F.data.startswith("m:"))
async def on_menu(cq: CallbackQuery):
    key, uid = cq.data[2:], cq.from_user.id
    u = get_user(uid, cq.from_user.full_name)
    await cq.answer()
    msg = cq.message
    if key == "home":
        set_mode(uid, "chat")
        return await msg.answer(WELCOME, reply_markup=menu_kb())
    if key in MODE_TEXT:
        set_mode(uid, key)
        return await msg.answer(MODE_TEXT[key], reply_markup=kb([HOME]))
    if key == "texts":
        return await send_view(msg, texts_view())
    if key == "mem":
        return await send_view(msg, mem_view(uid))
    if key == "prof":
        return await send_view(msg, profile_view(u))
    if key == "lim":
        return await msg.answer(limits_text(u), reply_markup=kb([HOME]))
    if key == "set":
        return await send_view(msg, settings_view(u))
    if key == "fb":
        set_mode(uid, "feedback")
        return await msg.answer("💌 Напиши отзыв, идею или сообщение об ошибке — я передам администратору.")
    if key == "sub":
        return await msg.answer(
            f"👑 <b>Подписка</b>\nСейчас всё бесплатно: до {DAILY_LIMIT} запросов в день. "
            "Подписка с большими лимитами появится позже.", reply_markup=kb([HOME]))


@router.callback_query(F.data.startswith("tx:"))
async def on_text_kind(cq: CallbackQuery):
    kind = cq.data[3:]
    await cq.answer()
    if kind in TEXT_KINDS:
        set_mode(cq.from_user.id, f"text:{kind}")
        label, hint, _ = TEXT_KINDS[kind]
        await cq.message.answer(f"<b>{label}</b>\n{hint}", reply_markup=kb([btn("✍️ Другое", "m:texts"), HOME]))


@router.callback_query(F.data.startswith("set:"))
async def on_settings(cq: CallbackQuery):
    _, field, val = cq.data.split(":", 2)
    uid = cq.from_user.id
    get_user(uid)
    if field == "model" and val in AVAILABLE:
        set_user(uid, model=val)
    elif field == "style" and val in ("short", "normal", "long"):
        set_user(uid, style=val)
    elif field == "lang" and val in ("ru", "en"):
        set_user(uid, lang=val)
    elif field == "mem" and val in ("0", "1"):
        set_user(uid, mem_on=int(val))
    await cq.answer("Сохранено")
    await show(cq, settings_view(get_user(uid)))


@router.callback_query(F.data.startswith("mem:"))
async def on_memory(cq: CallbackQuery):
    parts, uid = cq.data.split(":"), cq.from_user.id
    if parts[1] == "del":
        db.execute("DELETE FROM memories WHERE id=? AND uid=?", (int(parts[2]), uid))
        db.commit()
    elif parts[1] == "clear":
        db.execute("DELETE FROM memories WHERE uid=?", (uid,))
        db.commit()
    elif parts[1] == "tog":
        set_user(uid, mem_on=0 if get_user(uid)["mem_on"] else 1)
    await cq.answer("Готово")
    await show(cq, mem_view(uid))


@router.callback_query(F.data.startswith("h:"))
async def on_history(cq: CallbackQuery):
    uid = cq.from_user.id
    if cq.data == "h:clear":
        db.execute("DELETE FROM history WHERE uid=?", (uid,))
        db.commit()
        await cq.answer("История очищена")
    else:
        await cq.answer()
    await show(cq, hist_view(uid))


@router.callback_query(F.data == "x:cancel")
async def on_cancel(cq: CallbackQuery):
    t = TASKS.get(cq.from_user.id)
    await cq.answer("Отменяю…" if t else "Уже готово")
    if t:
        t.cancel()


@router.callback_query(F.data == "x:again")
async def on_again(cq: CallbackQuery):
    uid = cq.from_user.id
    u = get_user(uid, cq.from_user.full_name)
    await cq.answer()
    if not u["last_text"]:
        return await cq.message.answer("Нечего повторять — напиши запрос.")
    if flood(uid):
        return await cq.message.answer(SLOW)
    await dispatch_text(cq.message, u["last_text"], uid, cq.from_user.full_name)


@router.callback_query(F.data == "f:sum")
async def on_file_summary(cq: CallbackQuery):
    uid = cq.from_user.id
    await cq.answer()
    await run_job(cq.message, uid, lambda: do_file_question(cq.message, uid, ""), STATUS["file"])


@router.callback_query(F.data == "f:docx")
async def on_file_docx(cq: CallbackQuery):
    uid = cq.from_user.id
    await cq.answer()
    last = [h for h in get_hist(uid, 4) if h["role"] == "assistant"]
    if not last:
        return await cq.message.answer("Пока нечего сохранять.")
    u = get_user(uid)
    blob = await asyncio.to_thread(H.docx_from_text, u["file_name"] or "Результат", last[-1]["content"])
    await cq.message.answer_document(BufferedInputFile(blob, H.safe_name(u["file_name"] or "Результат", "docx")),
                                     caption="📄 Готово!")


# ---------- админ ----------
@router.callback_query(F.data.startswith("ad:"))
async def on_admin(cq: CallbackQuery):
    uid, key = cq.from_user.id, cq.data[3:]
    if not is_admin(uid):
        return await cq.answer("Нет доступа", show_alert=True)
    await cq.answer()
    back = kb([btn("🛠 Админка", "ad:home"), HOME])
    if key == "home":
        return await show(cq, admin_view())
    if key == "stats":
        c = lambda q, *a: db.execute(q, a).fetchone()[0]  # noqa: E731
        week = (now().date() - timedelta(days=6)).isoformat()
        kinds = db.execute("SELECT kind, SUM(n) s FROM stats WHERE day>=? GROUP BY kind ORDER BY s DESC", (week,))
        text = (f"📊 <b>Статистика</b>\n👥 Пользователей: <b>{c('SELECT COUNT(*) FROM users')}</b>\n"
                f"🟢 Активных сегодня: <b>{c('SELECT COUNT(*) FROM users WHERE day=?', today())}</b>\n"
                f"📨 Запросов сегодня: <b>{c('SELECT COALESCE(SUM(used),0) FROM users WHERE day=?', today())}</b>\n"
                f"📈 Всего запросов: <b>{c('SELECT COALESCE(SUM(total),0) FROM users')}</b>\n\n"
                "За 7 дней по типам:\n" + ("\n".join(f"• {r['kind']}: {r['s']}" for r in kinds) or "—"))
        return await show(cq, (text, back))
    if key == "models":
        listing = await refresh_models()
        return await show(cq, (f"🔄 <b>Доступные модели</b>\n{html.escape(listing)}\n\n"
                               f"👁 Для фото: {html.escape(', '.join(VISION_LIST) or '—')}", back))
    if key == "rate":
        lines = [f"<b>{n}</b>: " + ", ".join(f"{k.replace('x-ratelimit-', '')}={v}" for k, v in d.items())
                 for n, d in RATE.items()] or ["Данных пока нет — сделай запрос."]
        return await show(cq, ("📡 <b>Лимиты API</b>\n" + "\n".join(html.escape(x) for x in lines), back))
    if key == "bc":
        set_mode(uid, "bc")
        return await cq.message.answer("📣 Напиши текст рассылки следующим сообщением.")
    if key == "cancel":
        PENDING_BC.pop(uid, None)
        set_mode(uid, "chat")
        return await show(cq, ("Рассылка отменена.", back))
    if key == "send":
        text = PENDING_BC.pop(uid, "")
        set_mode(uid, "chat")
        if not text:
            return await show(cq, ("Нечего отправлять.", back))
        ok = 0
        for r in db.execute("SELECT id FROM users").fetchall():
            try:
                await cq.bot.send_message(r["id"], text, parse_mode=None)
                ok += 1
            except Exception:
                pass
            await asyncio.sleep(0.05)
        return await show(cq, (f"✅ Отправлено: {ok}", back))


# ---------- сообщения ----------
@router.message(F.photo)
async def on_photo(message: Message):
    uid = message.from_user.id
    if flood(uid):
        return await message.answer(SLOW)
    u = get_user(uid, message.from_user.full_name)
    for hook in PHOTO_HOOKS:  # домашка, презентации, чат и т. д. решают, что делать с фото
        if await hook(message, uid, u):
            return
    caption = message.caption or ""
    prompt = caption or ("Опиши, что на изображении, и выпиши весь текст и данные."
                         if u["mode"] == "files" else "Реши задание с фото и объясни по шагам.")

    async def job():
        buf = await message.bot.download(message.photo[-1])
        await do_vision(message, uid, base64.b64encode(buf.read()).decode(), prompt, "")

    await run_job(message, uid, job, STATUS["vision"])


@router.message(F.document)
async def on_document(message: Message):
    uid = message.from_user.id
    if flood(uid):
        return await message.answer(SLOW)
    doc = message.document
    if (doc.file_size or 0) > 20 * 1024 * 1024:
        return await message.answer("📦 Файл больше 20 МБ — это лимит Telegram для ботов.")
    name = doc.file_name or "file"
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        buf = await message.bot.download(doc)
        try:
            text = await asyncio.to_thread(H.extract_text, name, buf.read())
        except ValueError:
            return await message.answer("🤷 Такой формат не умею. Подойдут: PDF, DOCX, XLSX, PPTX, TXT, CSV.")
        except Exception:
            log.exception("extract")
            return await message.answer("😕 Не смог прочитать файл. Возможно, он повреждён или защищён паролем.")
    if not text:
        return await message.answer("📄 Текста в файле нет (возможно, это скан). Пришли фото страницы — прочитаю.")
    for hook in DOC_HOOKS:
        if await hook(message, uid, get_user(uid), name, text):
            return
    set_mode(uid, "files")
    set_user(uid, file_name=name, file_text=text[:80000])
    if message.caption:
        set_user(uid, last_text=message.caption)
        return await run_job(message, uid, lambda: do_file_question(message, uid, message.caption), STATUS["file"])
    size = f"{len(text):,}".replace(",", " ")
    await message.answer(f"✅ Файл «{html.escape(name)}» принят ({size} символов).\n"
                         "Задай вопрос по нему или нажми кнопку.",
                         reply_markup=kb([btn("Краткое содержание", "f:sum"), btn("Тест по файлу", "f:quiz")],
                                         [btn("Презентация по файлу", "f:ppt"), btn("Таблица по файлу", "f:xlsx")],
                                         [HOME]))


@router.message(F.voice)
async def on_voice(message: Message):
    uid = message.from_user.id
    if flood(uid):
        return await message.answer(SLOW)
    try:
        async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
            buf = await message.bot.download(message.voice)
            text = await groq().transcribe(buf.read())
    except LLMError as e:
        return await message.answer(e.user_msg)
    if not text:
        return await message.answer("🎙 Ничего не расслышал. Попробуй ещё раз.")
    await message.answer(f"🎙 <i>{html.escape(text)}</i>")
    await dispatch_text(message, text)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    if flood(message.from_user.id):
        return await message.answer(SLOW)
    await dispatch_text(message, message.text)


# ====================== ФОНОВЫЕ ЗАДАЧИ ======================
async def notify_restored(bot: Bot):
    """Сообщаем тем, кто упёрся в лимит, что он восстановился."""
    rows = db.execute("SELECT id FROM users WHERE notify=1 AND day!=?", (today(),)).fetchall()
    for r in rows:
        try:
            await bot.send_message(r["id"], "✅ <b>Лимит восстановился!</b> Можно снова писать мне 🚀",
                                   reply_markup=kb([HOME]))
        except Exception:
            pass
        set_user(r["id"], notify=0)
        await asyncio.sleep(0.05)


async def background(bot: Bot):
    ticks = 0
    while True:
        await asyncio.sleep(30)
        ticks += 1
        try:
            for hook in BG_HOOKS:
                await hook(bot)
            if ticks % 2 == 0:
                await notify_restored(bot)
            if ticks % 720 == 0:  # раз в 6 часов проверяем доступность моделей
                await refresh_models()
        except Exception:
            log.exception("background")


async def health(_):
    return web.Response(text="AI 914 ok")


async def main():
    global http
    if not BOT_TOKEN or not GROQ_KEY:
        raise SystemExit("Задай переменные окружения BOT_TOKEN и GROQ_API_KEY (см. README.md)")
    http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90), trust_env=True)
    PROV["groq"] = LLM("groq", "https://api.groq.com/openai/v1", GROQ_KEY, http)
    if OPENROUTER_KEY:
        PROV["openrouter"] = LLM("openrouter", "https://openrouter.ai/api/v1", OPENROUTER_KEY, http)
    if GEMINI_KEY:
        PROV["gemini"] = LLM("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", GEMINI_KEY, http)
    if DEEPSEEK_KEY:
        PROV["deepseek"] = LLM("deepseek", "https://api.deepseek.com", DEEPSEEK_KEY, http)
    await refresh_models()
    me = sys.modules[__name__]
    for mod in (f_chat, f_study, f_create, f_tools, f_profile, nav):
        mod.setup(me)

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    for mod in (f_chat, f_study, f_create, f_tools, f_profile, nav):
        dp.include_router(mod.router)
    dp.include_router(router)
    await bot.set_my_commands([
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="model", description="Выбрать нейросеть"),
        BotCommand(command="profile", description="Мой профиль"),
        BotCommand(command="limits", description="Лимиты"),
        BotCommand(command="memory", description="Память"),
        BotCommand(command="history", description="История диалога"),
        BotCommand(command="cancel", description="Отменить запрос"),
        BotCommand(command="feedback", description="Обратная связь"),
        BotCommand(command="help", description="Помощь")])
    spawn(background(bot))

    app = web.Application()
    app.router.add_get("/", health)
    if WEBHOOK_URL:
        import hashlib
        secret = os.getenv("WEBHOOK_SECRET") or hashlib.sha256(BOT_TOKEN.encode()).hexdigest()[:32]
        path = f"/tg/{secret}"
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=path)
        setup_application(app, dp, bot=bot)
        await bot.set_webhook(WEBHOOK_URL + path, secret_token=secret, drop_pending_updates=True)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", PORT or 8080).start()
        log.info("Webhook режим, порт %s", PORT or 8080)
        await asyncio.Event().wait()
    else:
        if PORT:  # хостингу нужен открытый порт для проверки «жив ли сервис»
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "0.0.0.0", PORT).start()
        await bot.delete_webhook(drop_pending_updates=True)
        log.info("Polling режим")
        while True:  # автоматическое восстановление соединения
            try:
                await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
                break
            except Exception:
                log.exception("Polling упал, перезапуск через 5 с")
                await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
