"""AI 914 — Telegram-бот: чат с ИИ, домашка по фото, картинки, презентации/документы,
файлы, поиск приложений, память. Нейросети — через Groq (бесплатный тариф)."""
import asyncio
import base64
import hashlib
import html
import json
import logging
import os
import random
import re
import sqlite3
from datetime import date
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
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "60"))       # запросов на человека в сутки
DB_PATH = os.getenv("DB_PATH", "ai914.db")
FILE_CHARS = int(os.getenv("FILE_CHARS", "12000"))      # сколько текста файла уходит в модель за раз
VISION_MODEL = os.getenv("VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct")
FAST_MODEL = os.getenv("FAST_MODEL", "llama-3.1-8b-instant")
STT_MODEL = os.getenv("STT_MODEL", "whisper-large-v3-turbo")
IMAGE_URL = os.getenv(
    "IMAGE_URL",
    "https://image.pollinations.ai/prompt/{prompt}?width=1024&height=1024&nologo=true&seed={seed}")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")  # если задан — работаем через webhook
PORT = int(os.getenv("PORT", "0"))
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logo.jpg")

# ключ -> (id модели в Groq, название). Недоступные при запуске автоматически скрываются.
MODELS = {
    "llama": ("llama-3.3-70b-versatile", "Llama 3.3 70B"),
    "gptoss": ("openai/gpt-oss-120b", "GPT-OSS 120B (OpenAI)"),
    "qwen": ("qwen/qwen3-32b", "Qwen3 32B"),
    "llama4": ("meta-llama/llama-4-maverick-17b-128e-instruct", "Llama 4 Maverick"),
    "deepseek": ("deepseek-r1-distill-llama-70b", "DeepSeek R1 (distill)"),
    "fast": ("llama-3.1-8b-instant", "Llama 3.1 8B (быстрая)"),
}
AVAILABLE = dict(MODELS)
PLAN_LIMITS = {"free": DAILY_LIMIT}  # задел под подписку: позже добавить "pro": 1000 и т.д.

# ====================== БАЗА ДАННЫХ ======================
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT, model TEXT DEFAULT 'llama', style TEXT DEFAULT 'normal',
  lang TEXT DEFAULT 'ru', plan TEXT DEFAULT 'free', mode TEXT DEFAULT 'chat', mem_on INTEGER DEFAULT 1,
  day TEXT DEFAULT '', used INTEGER DEFAULT 0, file_name TEXT DEFAULT '', file_text TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, role TEXT, content TEXT);
CREATE INDEX IF NOT EXISTS h_uid ON history(uid);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, fact TEXT);
""")


def get_user(uid: int, name: str = "") -> sqlite3.Row:
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        db.execute("INSERT INTO users(id,name) VALUES(?,?)", (uid, name))
        db.commit()
        row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return row


def set_user(uid: int, **kw):
    cols = ", ".join(f"{k}=?" for k in kw)  # ключи — только из нашего кода
    db.execute(f"UPDATE users SET {cols} WHERE id=?", (*kw.values(), uid))
    db.commit()


def set_mode(uid: int, mode: str):
    if get_user(uid)["mode"] != mode:
        db.execute("DELETE FROM history WHERE uid=?", (uid,))
    set_user(uid, mode=mode)


def take_quota(uid: int) -> bool:
    if uid in ADMIN_IDS:
        return True
    u, today = get_user(uid), date.today().isoformat()
    used = u["used"] if u["day"] == today else 0
    if used >= PLAN_LIMITS.get(u["plan"], DAILY_LIMIT):
        return False
    set_user(uid, day=today, used=used + 1)
    return True


def add_hist(uid: int, role: str, content: str):
    db.execute("INSERT INTO history(uid,role,content) VALUES(?,?,?)", (uid, role, content[:6000]))
    db.execute("DELETE FROM history WHERE uid=? AND id NOT IN "
               "(SELECT id FROM history WHERE uid=? ORDER BY id DESC LIMIT 16)", (uid, uid))
    db.commit()


def get_hist(uid: int, n: int = 10) -> list[dict]:
    rows = db.execute("SELECT role,content FROM history WHERE uid=? ORDER BY id DESC LIMIT ?", (uid, n)).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def get_facts(uid: int) -> list[str]:
    return [r["fact"] for r in db.execute("SELECT fact FROM memories WHERE uid=? ORDER BY id", (uid,))]


# ====================== GROQ ======================
class LLMError(Exception):
    def __init__(self, user_msg: str):
        super().__init__(user_msg)
        self.user_msg = user_msg


class Groq:
    base = "https://api.groq.com/openai/v1"

    def __init__(self, key: str, session: aiohttp.ClientSession):
        self.s = session
        self.h = {"Authorization": f"Bearer {key}"}

    async def models(self) -> set[str]:
        async with self.s.get(f"{self.base}/models", headers=self.h) as r:
            return {m["id"] for m in (await r.json()).get("data", [])}

    async def chat(self, model: str, messages: list, temperature: float = 0.6,
                   max_tokens: int = 2048, json_mode: bool = False) -> str:
        payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        for attempt in range(2):
            async with self.s.post(f"{self.base}/chat/completions", json=payload, headers=self.h) as r:
                if r.status == 200:
                    data = await r.json()
                    return H.strip_think(data["choices"][0]["message"].get("content") or "")
                body = (await r.text())[:400]
                log.warning("Groq %s: %s", r.status, body)
                if r.status == 429:
                    try:
                        wait = float(r.headers.get("retry-after", "3"))
                    except ValueError:
                        wait = 3
                    if attempt == 0 and wait <= 8:
                        await asyncio.sleep(wait + 0.5)
                        continue
                    raise LLMError("⏳ ИИ сейчас перегружен (лимиты бесплатного API). Попробуй через минуту.")
                if r.status == 413:
                    raise LLMError("📏 Слишком большой запрос. Попробуй короче или другой файл.")
                if r.status in (400, 404) and "model" in body.lower():
                    raise LLMError("🤖 Эта модель сейчас недоступна. Выбери другую в ⚙️ Настройках.")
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


groq: Groq
http: aiohttp.ClientSession
_bg: set = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def refresh_models():
    """Оставляем только модели, которые реально есть в Groq сейчас."""
    global AVAILABLE
    try:
        ids = await groq.models()
    except Exception:
        log.exception("Не удалось получить список моделей Groq — оставляю как есть")
        return
    found = {k: v for k, v in MODELS.items() if v[0] in ids}
    if not found:
        skip = ("whisper", "guard", "tts", "orpheus", "prompt-guard", "compound")
        auto = next((i for i in sorted(ids) if not any(s in i for s in skip)), None)
        found = {"auto": (auto, auto)} if auto else dict(MODELS)
    AVAILABLE = found
    log.info("Модели: %s", [v[0] for v in AVAILABLE.values()])
    for need in (VISION_MODEL, FAST_MODEL):
        if need not in ids:
            log.warning("Модель %s не найдена в Groq — поменяй её в переменных окружения", need)


# ====================== ПРОМПТЫ ======================
HW_SYSTEM = ("Ты — терпеливый репетитор. Математика, физика, химия, русский и английский. "
             "Решай по шагам: 1) что дано и что найти, 2) решение с пояснениями, 3) ответ. "
             "Если пользователь прислал свой ответ — проверь, найди ошибки и объясни. "
             "Формулы пиши обычным текстом (x^2, √, дроби через /), без LaTeX.")

MEM_PROMPT = ("Из сообщения пользователя вытащи устойчивые факты о нём, полезные для будущих разговоров "
              "(имя, город, профессия, учёба, интересы, предпочтения). Не сохраняй здоровье, деньги, пароли, "
              "номера документов, политику, религию, интимное и разовые просьбы. "
              'Верни JSON: {"facts": ["коротко, от третьего лица"]} или {"facts": []}.')


def pick_model(u) -> tuple[str, str]:
    return AVAILABLE.get(u["model"]) or next(iter(AVAILABLE.values()))


def build_system(u, title: str, extra: str = "") -> str:
    style = {"short": "Отвечай кратко.", "normal": "Отвечай ясно и по делу.",
             "long": "Отвечай подробно, с примерами."}[u["style"]]
    lang = ("Отвечай на русском, если пользователь не пишет на другом языке."
            if u["lang"] == "ru" else "Reply in English unless the user writes in another language.")
    s = (f"Ты — AI 914, дружелюбный ИИ-ассистент в Telegram. {style} {lang} "
         "Форматируй простым Markdown: **жирный**, списки, ```код```. Без таблиц и LaTeX. "
         f"Если спросят, какая ты модель, скажи: работаю на {title}; не выдавай себя за другую модель.")
    if extra:
        s += " " + extra
    facts = get_facts(u["id"]) if u["mem_on"] else []
    if facts:
        s += "\nЧто известно о пользователе (используй только если уместно):\n- " + "\n- ".join(facts)
    return s


# ====================== ОТПРАВКА ======================
async def send_long(message: Message, text: str, **kw):
    for part in H.split_text(text):
        try:
            await message.answer(H.md_to_html(part), disable_web_page_preview=True, **kw)
        except Exception:  # сломанная разметка — шлём как есть
            await message.answer(part, parse_mode=None, **kw)
        kw.pop("reply_markup", None)


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


HOME = [btn("🏠 Меню", "m:home")]


def menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [btn("💬 Чат с ИИ", "m:chat"), btn("🎨 Генерация картинок", "m:img")],
        [btn("📊 Презентации и документы", "m:docs"), btn("📁 Файлы и анализ", "m:files")],
        [btn("🔍 Поиск приложений", "m:apps"), btn("🧠 Память", "m:mem")],
        [btn("📚 Домашка по фото", "m:hw"), btn("⚙️ Настройки", "m:set")],
        [btn("👑 Подписка", "m:sub")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


WELCOME = ("<b>Добро пожаловать в AI 914!</b> 👋\n\n"
           "Твой персональный ИИ-ассистент с памятью, генерацией и многими полезными функциями.\n\n"
           "Выбери, что хочешь сделать:")
_logo_id: str | None = None


async def send_welcome(message: Message):
    global _logo_id
    try:
        if _logo_id:
            await message.answer_photo(_logo_id, caption=WELCOME, reply_markup=menu_kb())
        elif os.path.exists(LOGO):
            m = await message.answer_photo(FSInputFile(LOGO), caption=WELCOME, reply_markup=menu_kb())
            _logo_id = m.photo[-1].file_id
        else:
            await message.answer(WELCOME, reply_markup=menu_kb())
    except Exception:
        log.exception("welcome")
        await message.answer(WELCOME, reply_markup=menu_kb())


async def show(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None):
    """Редактирует текстовое сообщение, а если нельзя (фото) — шлёт новое."""
    try:
        await cq.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cq.message.answer(text, reply_markup=kb)


async def send_view(message: Message, view: tuple):
    await message.answer(view[0], reply_markup=view[1])


def limit_text() -> str:
    return (f"😴 На сегодня лимит исчерпан ({DAILY_LIMIT} запросов). Он обнулится завтра. "
            "Подписка с большими лимитами появится позже.")


# ====================== ФУНКЦИИ ======================
async def extract_memory(uid: int, text: str):
    try:
        out = await groq.chat(FAST_MODEL, [{"role": "system", "content": MEM_PROMPT},
                                           {"role": "user", "content": text}],
                              temperature=0, max_tokens=200, json_mode=True)
        facts = [f.strip() for f in H.parse_json(out).get("facts", []) if isinstance(f, str)]
        have = {f.lower() for f in get_facts(uid)}
        for f in facts:
            if 3 < len(f) <= 140 and f.lower() not in have:
                db.execute("INSERT INTO memories(uid,fact) VALUES(?,?)", (uid, f))
        db.execute("DELETE FROM memories WHERE uid=? AND id NOT IN "
                   "(SELECT id FROM memories WHERE uid=? ORDER BY id DESC LIMIT 40)", (uid, uid))
        db.commit()
    except Exception:
        log.debug("memory extraction failed", exc_info=True)


async def do_chat(message: Message, u, text: str, extra: str = ""):
    uid = u["id"]
    if not take_quota(uid):
        return await message.answer(limit_text())
    model_id, title = pick_model(u)
    msgs = [{"role": "system", "content": build_system(u, title, extra)}, *get_hist(uid),
            {"role": "user", "content": text}]
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await groq.chat(model_id, msgs)
    if not ans:
        return await message.answer("🤔 Получился пустой ответ. Попробуй переформулировать.")
    add_hist(uid, "user", text)
    add_hist(uid, "assistant", ans)
    await send_long(message, ans)
    if u["mem_on"] and u["mode"] == "chat" and len(text) >= 15:
        spawn(extract_memory(uid, text))


async def do_vision(message: Message, u, image_b64: str, prompt: str, extra: str):
    uid = u["id"]
    if not take_quota(uid):
        return await message.answer(limit_text())
    _, title = pick_model(u)
    instruction = build_system(u, title, extra)
    content = [{"type": "text", "text": f"{instruction}\n\nЗадание: {prompt}"},
               {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}]
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await groq.chat(VISION_MODEL, [{"role": "user", "content": content}], max_tokens=2048)
    add_hist(uid, "user", f"[фото] {prompt}")
    add_hist(uid, "assistant", ans)
    await send_long(message, ans or "Не получилось разобрать фото. Пришли его чётче.")


async def do_image(message: Message, u, prompt: str):
    if not take_quota(u["id"]):
        return await message.answer(limit_text())
    async with ChatActionSender.upload_photo(bot=message.bot, chat_id=message.chat.id):
        en = await groq.chat(FAST_MODEL, [
            {"role": "system", "content": "Rewrite the user's idea as a vivid English prompt for an image "
                                          "generator, max 60 words. Output only the prompt."},
            {"role": "user", "content": prompt}], max_tokens=150)
        url = IMAGE_URL.format(prompt=quote(en or prompt), seed=random.randint(1, 10**6))
        async with http.get(url, timeout=aiohttp.ClientTimeout(total=120)) as r:
            data = await r.read()
            ok = r.status == 200 and r.headers.get("content-type", "").startswith("image")
    if not ok:
        return await message.answer("🎨 Сервис картинок сейчас не отвечает. Попробуй ещё раз через минуту.")
    await message.answer_photo(BufferedInputFile(data, "ai914.jpg"), caption="✨ Готово! Напиши ещё идею.")


DOC_PROMPTS = {
    "ppt": ('Составь презентацию по теме пользователя. Верни JSON: {"title": "...", "subtitle": "...", '
            '"slides": [{"title": "...", "bullets": ["короткий тезис", "..."]}]}. '
            "Если число слайдов не указано — 8. 3–5 тезисов на слайд, каждый до 110 символов. "
            "Язык — как у пользователя."),
    "word": ('Напиши структурированный документ по теме пользователя. Верни JSON: {"title": "...", '
             '"sections": [{"heading": "...", "paragraphs": ["..."], "bullets": ["..."]}]}. '
             "4–7 разделов, содержательно. Язык — как у пользователя."),
}


async def do_doc(message: Message, u, topic: str, kind: str):
    if not take_quota(u["id"]):
        return await message.answer(limit_text())
    model_id, _ = pick_model(u)
    async with ChatActionSender.upload_document(bot=message.bot, chat_id=message.chat.id):
        raw = await groq.chat(model_id, [{"role": "system", "content": DOC_PROMPTS[kind]},
                                         {"role": "user", "content": topic}],
                              temperature=0.5, max_tokens=3500, json_mode=True)
        try:
            data = H.parse_json(raw)
            builder, ext = (H.build_pptx, "pptx") if kind == "ppt" else (H.build_docx, "docx")
            blob = await asyncio.to_thread(builder, data)
        except Exception:
            log.exception("doc build")
            return await message.answer("😕 Не получилось собрать файл. Попробуй уточнить тему и повторить.")
    await message.answer_document(BufferedInputFile(blob, H.safe_name(data.get("title", ""), ext)),
                                  caption="✅ Готово! Напиши новую тему или вернись в 🏠 Меню.")


async def do_apps(message: Message, u, query: str):
    if not take_quota(u["id"]):
        return await message.answer(limit_text())
    term = query
    try:
        term = await groq.chat(FAST_MODEL, [
            {"role": "system", "content": "Turn the request into a 2-4 word app store search query in the "
                                          "language of the request. Output only the query."},
            {"role": "user", "content": query}], temperature=0, max_tokens=30) or query
    except LLMError:
        pass
    term = term.strip().strip('"«»')[:80]
    async with http.get("https://itunes.apple.com/search", timeout=aiohttp.ClientTimeout(total=20),
                        params={"term": term, "entity": "software", "country": "ru", "limit": 6}) as r:
        data = await r.json(content_type=None) if r.status == 200 else {}
    lines = [f"🔍 <b>{html.escape(term)}</b>\n\n📱 <b>iPhone (App Store):</b>"]
    for a in data.get("results", []):
        rating = f"⭐ {a['averageUserRating']:.1f} · " if a.get("averageUserRating") else ""
        lines.append(f"• <a href=\"{html.escape(a['trackViewUrl'], quote=True)}\">{html.escape(a['trackName'])}</a>"
                     f" — {rating}{html.escape(a.get('formattedPrice', ''))}")
    if len(lines) == 1:
        lines.append("ничего не нашёл")
    lines.append(f"\n🤖 <b>Android:</b> <a href=\"https://play.google.com/store/search?q={quote(term)}&c=apps\">"
                 "открыть поиск в Google Play</a>")
    await message.answer("\n".join(lines), disable_web_page_preview=True)


async def do_file_question(message: Message, u, question: str):
    if not u["file_text"]:
        return await message.answer("📁 Сначала пришли файл (PDF, DOCX, XLSX, PPTX, TXT, CSV) или фото.")
    uid = u["id"]
    if not take_quota(uid):
        return await message.answer(limit_text())
    model_id, title = pick_model(u)
    ctx = H.pick_context(u["file_text"], question, FILE_CHARS)
    task = question or "Сделай краткое содержание: главные мысли, ключевые цифры и выводы."
    extra = "Ты анализируешь файл пользователя. Отвечай по его содержимому; если ответа в файле нет — так и скажи."
    msgs = [{"role": "system", "content": build_system(u, title, extra)}, *get_hist(uid, 6),
            {"role": "user", "content": f"Файл «{u['file_name']}» (фрагменты):\n\"\"\"\n{ctx}\n\"\"\"\n\nЗадание: {task}"}]
    async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await groq.chat(model_id, msgs)
    add_hist(uid, "user", f"[про файл {u['file_name']}] {task}")
    add_hist(uid, "assistant", ans)
    await send_long(message, ans or "Не нашёл ответа в файле.")


# ====================== ХЕНДЛЕРЫ ======================
router = Router()


async def guarded(message: Message, coro):
    try:
        await coro
    except LLMError as e:
        await message.answer(e.user_msg)
    except Exception:
        log.exception("handler failed")
        await message.answer("⚠️ Что-то пошло не так. Попробуй ещё раз.")


async def dispatch_text(message: Message, text: str):
    u = get_user(message.from_user.id, message.from_user.full_name)
    mode = u["mode"]
    if mode == "img":
        job = do_image(message, u, text)
    elif mode.startswith("doc:"):
        job = do_doc(message, u, text, mode[4:])
    elif mode == "apps":
        job = do_apps(message, u, text)
    elif mode == "files":
        job = do_file_question(message, u, text)
    elif mode == "hw":
        job = do_chat(message, u, text, HW_SYSTEM)
    else:
        job = do_chat(message, u, text)
    await guarded(message, job)


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message):
    get_user(message.from_user.id, message.from_user.full_name)
    set_mode(message.from_user.id, "chat")
    await send_welcome(message)


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer("Просто напиши вопрос, пришли фото задания, файл или голосовое. "
                         "Остальное — в /menu. Память: /memory.")


@router.message(Command("memory"))
async def cmd_memory(message: Message):
    await send_view(message, mem_view(message.from_user.id))


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    n = db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    today = db.execute("SELECT COALESCE(SUM(used),0) c FROM users WHERE day=?",
                       (date.today().isoformat(),)).fetchone()["c"]
    await message.answer(f"👥 Пользователей: {n}\n📨 Запросов сегодня: {today}")


def mem_view(uid: int):
    facts = get_facts(uid)
    text = ("🧠 <b>Память</b>\nЯ запоминаю важное о тебе из чата, чтобы отвечать точнее.\n\n"
            + ("\n".join(f"• {html.escape(f)}" for f in facts) if facts else "Пока ничего не запомнил."))
    rows = ([[btn("🗑 Очистить память", "mem:clear")]] if facts else []) + [HOME]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


MODE_TEXT = {
    "chat": "💬 <b>Чат с ИИ</b>\nМодель: <b>{model}</b>\nПросто пиши вопрос — можно и голосовым. "
            "Сменить модель — в ⚙️ Настройках.",
    "hw": "📚 <b>Помощь с домашкой</b>\nПришли фото задания или напиши условие: математика, физика, химия, "
          "русский, английский. Объясню по шагам. Можешь прислать свой ответ — проверю.",
    "img": "🎨 <b>Генерация картинок</b>\nОпиши, что нарисовать. Например: «кот-космонавт на Луне, "
           "цифровая живопись».",
    "files": "📁 <b>Файлы и анализ</b>\nПришли файл (PDF, DOCX, XLSX, PPTX, TXT, CSV) или фото. Перескажу, "
             "найду нужное и отвечу на вопросы. В подписи к файлу можно сразу написать вопрос.",
    "apps": "🔍 <b>Поиск приложений</b>\nНапиши, какое приложение нужно, например: «трекер привычек» или "
            "«учить английский». Покажу варианты из App Store и ссылку на Google Play.",
}


@router.callback_query(F.data.startswith("m:"))
async def on_menu(cq: CallbackQuery):
    key, uid = cq.data[2:], cq.from_user.id
    u = get_user(uid, cq.from_user.full_name)
    await cq.answer()
    if key == "home":
        set_mode(uid, "chat")
        return await cq.message.answer(WELCOME, reply_markup=menu_kb())
    if key in MODE_TEXT:
        set_mode(uid, key)
        return await cq.message.answer(MODE_TEXT[key].format(model=html.escape(pick_model(u)[1])),
                                       reply_markup=InlineKeyboardMarkup(inline_keyboard=[HOME]))
    if key == "docs":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [btn("📊 Презентация (PowerPoint)", "m:ppt")], [btn("📄 Документ (Word)", "m:word")], HOME])
        return await cq.message.answer("📊 <b>Презентации и документы</b>\nЧто создаём?", reply_markup=kb)
    if key in ("ppt", "word"):
        set_mode(uid, f"doc:{key}")
        what = "презентации" if key == "ppt" else "документа"
        return await cq.message.answer(
            f"Напиши тему {what}. Можно добавить пожелания (число слайдов, для кого, стиль).",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[HOME]))
    if key == "mem":
        return await send_view(cq.message, mem_view(uid))
    if key == "set":
        return await send_view(cq.message, settings_view(u))
    if key == "sub":
        return await cq.message.answer(
            "👑 <b>Подписка</b>\nСейчас всё бесплатно (до "
            f"{DAILY_LIMIT} запросов в день). Подписка с большими лимитами появится позже.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[HOME]))


def settings_view(u):
    rows = [[btn(("✅ " if k == u["model"] else "") + t, f"set:model:{k}")] for k, (_, t) in AVAILABLE.items()]
    rows.append([btn(("✅ " if u["style"] == k else "") + t, f"set:style:{k}")
                 for k, t in (("short", "Кратко"), ("normal", "Обычно"), ("long", "Подробно"))])
    rows.append([btn(("✅ " if u["lang"] == k else "") + t, f"set:lang:{k}")
                 for k, t in (("ru", "🇷🇺 Русский"), ("en", "🇬🇧 English"))])
    rows.append([btn("🧠 Память: " + ("вкл ✅" if u["mem_on"] else "выкл"), f"set:mem:{0 if u['mem_on'] else 1}")])
    rows.append(HOME)
    return "⚙️ <b>Настройки</b>\nМодель, стиль ответов, язык и память.", InlineKeyboardMarkup(inline_keyboard=rows)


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
    await show(cq, *settings_view(get_user(uid)))


@router.callback_query(F.data == "mem:clear")
async def on_mem_clear(cq: CallbackQuery):
    db.execute("DELETE FROM memories WHERE uid=?", (cq.from_user.id,))
    db.commit()
    await cq.answer("Память очищена")
    await show(cq, *mem_view(cq.from_user.id))


@router.callback_query(F.data == "f:sum")
async def on_file_summary(cq: CallbackQuery):
    await cq.answer()
    await guarded(cq.message, do_file_question(cq.message, get_user(cq.from_user.id), ""))


@router.message(F.photo)
async def on_photo(message: Message):
    u = get_user(message.from_user.id, message.from_user.full_name)
    buf = await message.bot.download(message.photo[-1])
    b64 = base64.b64encode(buf.read()).decode()
    caption = message.caption or ""
    if u["mode"] == "files":
        prompt, extra = caption or "Опиши, что на изображении, и выпиши весь текст и данные.", ""
    else:
        prompt, extra = caption or "Реши задание с фото и объясни по шагам.", HW_SYSTEM
    await guarded(message, do_vision(message, u, b64, prompt, extra))


@router.message(F.document)
async def on_document(message: Message):
    u = get_user(message.from_user.id, message.from_user.full_name)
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
    set_mode(u["id"], "files")
    set_user(u["id"], file_name=name, file_text=text[:80000])
    u = get_user(u["id"])
    if message.caption:
        return await guarded(message, do_file_question(message, u, message.caption))
    kb = InlineKeyboardMarkup(inline_keyboard=[[btn("📝 Краткое содержание", "f:sum")], HOME])
    size = f"{len(text):,}".replace(",", " ")
    await message.answer(f"✅ Файл «{html.escape(name)}» принят ({size} символов).\n"
                         "Задай вопрос по нему или нажми кнопку.", reply_markup=kb)


@router.message(F.voice)
async def on_voice(message: Message):
    async def run():
        async with ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
            buf = await message.bot.download(message.voice)
            text = await groq.transcribe(buf.read())
        if not text:
            return await message.answer("🎙 Ничего не расслышал. Попробуй ещё раз.")
        await message.answer(f"🎙 <i>{html.escape(text)}</i>")
        await dispatch_text(message, text)
    await guarded(message, run())


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message):
    await dispatch_text(message, message.text)


# ====================== ЗАПУСК ======================
async def health(_):
    return web.Response(text="AI 914 ok")


async def main():
    global groq, http
    if not BOT_TOKEN or not GROQ_KEY:
        raise SystemExit("Задай переменные окружения BOT_TOKEN и GROQ_API_KEY (см. README.md)")
    http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90), trust_env=True)
    groq = Groq(GROQ_KEY, http)
    await refresh_models()

    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.set_my_commands([BotCommand(command="menu", description="Главное меню"),
                               BotCommand(command="memory", description="Что я о тебе помню"),
                               BotCommand(command="help", description="Помощь")])

    app = web.Application()
    app.router.add_get("/", health)
    if WEBHOOK_URL:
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
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
