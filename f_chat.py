"""Раздел «Чат с ИИ»: подвкладки (обычный разговор / поиск в интернете), выбор модели с карточками
«для чего лучше», характеры, «другой ответ», озвучка, глубокое мышление."""
import html
import io
import os
import re

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

router = Router()
B = None  # главный модуль bot.py (подставляется в setup)

# Для чего лучше — по семействам моделей. Без цифр «тестов»: это ориентиры, а не гарантии.
CARDS = {
    "llama": ("Llama (Meta)", "Универсал: повседневные вопросы, тексты, объяснения, неплохой русский. "
                              "Быстрая и стабильная — хороший вариант по умолчанию."),
    "qwen": ("Qwen (Alibaba)", "Логика, математика, код, много языков. Часто хороша там, где нужно "
                               "рассуждать шаг за шагом."),
    "deepseek": ("DeepSeek", "Сложные рассуждения: математика, программирование, разбор задач. "
                             "Отвечает вдумчиво, иногда дольше обычного."),
    "gptoss": ("GPT-OSS (OpenAI, открытая)", "Рассуждения, код, длинные структурные ответы. "
                                             "Хороша для сложных заданий и анализа."),
    "gemini": ("Gemini (Google)", "Очень длинный контекст, работа с фото и документами, "
                                  "свежие знания. Работает по ключу Google (бесплатный)."),
    "kimi": ("Kimi", "Длинные тексты и код, аккуратные подробные ответы."),
    "gemma": ("Gemma (Google)", "Лёгкая и быстрая модель для простых вопросов и коротких текстов."),
    "mistral": ("Mistral", "Быстрые и краткие ответы, хорошая работа с кодом и европейскими языками."),
    "other": ("Эта модель", "Универсальная модель. Попробуй на своём вопросе и сравни с другими."),
}

PERSONAS = {
    "default": ("🟣 Обычный", ""),
    "teacher": ("🔮 Строгий учитель", "Говори как строгий, но справедливый учитель: требуй точности, указывай "
                                      "на ошибки прямо, задавай наводящие вопросы, хвали только за дело."),
    "friend": ("💜 Друг", "Говори как близкий друг: тепло, просто, на «ты», с лёгким юмором, без канцелярита."),
    "translator": ("🌐 Переводчик", "Ты профессиональный переводчик: переводи текст пользователя (рус↔англ, "
                                    "если язык не указан), сохраняя стиль; в конце — короткие пояснения к сложным местам."),
    "coder": ("💻 Программист", "Ты старший разработчик: давай рабочий код, кратко объясняй решения, "
                               "указывай на подводные камни."),
    "coach": ("🏆 Коуч", "Ты мотивирующий коуч: помогай ставить цели, разбивай их на шаги, задавай уточняющие вопросы."),
    "chatgpt": ("🤝 Стиль «как ChatGPT»", "Отвечай в дружелюбном, структурированном стиле: короткое вступление, "
                                          "список или шаги, итог и предложение помощи."),
    "claude": ("📜 Стиль «как Claude»", "Отвечай вдумчиво и аккуратно: взвешенно, с нюансами, спокойным тоном, "
                                        "честно признавая неопределённость."),
}


def setup(bot_module):
    global B
    B = bot_module
    B.TEXT_HOOKS.append(text_hook)
    B.SYSTEM_HOOKS.append(system_hook)
    B.PHOTO_HOOKS.append(photo_hook)


def system_hook(u) -> str:
    p = PERSONAS.get(B.pget(u["id"], "persona", "default"))
    return p[1] if p and p[1] else ""


# ---------- экраны ----------
def home_view(u) -> tuple:
    uid = u["id"]
    sub = B.pget(uid, "chat_sub", "talk")
    deep, voice = B.pget(uid, "deep", 0), B.pget(uid, "voice", 0)
    cur = B.pick_model(u)[2] if B.AVAILABLE else "—"
    persona = PERSONAS.get(B.pget(uid, "persona", "default"), PERSONAS["default"])[0]
    text = (f"💬 <b>Чат с ИИ</b>\n🤖 Модель: <b>{html.escape(cur)}</b>\n🎭 Характер: <b>{html.escape(persona)}</b>\n"
            f"Режим: <b>{'🌐 с поиском в интернете' if sub == 'search' else '💬 обычный разговор'}</b>\n\n"
            "💡 <i>Просто пиши вопрос или присылай голосовое 🎙. «Другой ответ» — перегенерирует, "
            "«Озвучить» — читает ответ вслух. «запомни: …» — сохраню в память.</i>")
    kbd = B.kb(
        [B.btn(("✅ " if sub == "talk" else "🟣 ") + "Разговор", "ch:sub:talk"),
         B.btn(("✅ " if sub == "search" else "🟣 ") + "С поиском", "ch:sub:search")],
        [B.btn("💜 Выбрать модель", "ch:models"), B.btn("🔮 Характер", "ch:persona")],
        [B.btn(("✅ " if deep else "🟣 ") + "Глубокое мышление", "ch:deep"),
         B.btn(("✅ " if voice else "💜 ") + "Озвучка ответов", "ch:voice")],
        [B.HOME])
    return text, kbd


def models_view(u) -> tuple:
    cur = u["model"] if u["model"] in B.AVAILABLE else B.DEFAULT_MODEL
    rows = []
    for k, v in B.AVAILABLE.items():
        rows.append([B.btn(("✅ " if k == cur else "🔮 ") + v[2], f"ch:pick:{k}"), B.btn("ℹ️", f"ch:info:{k}")])
    rows.append([B.btn("⬅️ Назад", "n:chat"), B.HOME])
    text = ("🤖 <b>Выбор модели</b>\nНажми на название — выбрать, на ℹ️ — узнать, для чего модель лучше.\n"
            f"Доступно сейчас: <b>{len(B.AVAILABLE)}</b>")
    if not B.AVAILABLE:
        text += "\n⚠️ Список пуст — проверь ключи API."
    return text, B.InlineKeyboardMarkup(inline_keyboard=rows)


def persona_view(u) -> tuple:
    cur = B.pget(u["id"], "persona", "default")
    rows = [[B.btn(("✅ " if k == cur else "") + v[0], f"ch:ps:{k}")] for k, v in PERSONAS.items()]
    rows.append([B.btn("⬅️ Назад", "n:chat"), B.HOME])
    return ("🎭 <b>Характер ИИ</b>\nКак мне с тобой общаться? Это меняет стиль, а не модель.\n"
            "<i>Пункты «как ChatGPT / Claude» — только имитация стиля: отвечает по-прежнему выбранная модель.</i>",
            B.InlineKeyboardMarkup(inline_keyboard=rows))


def chat_after(u) -> object:
    rows = [[B.btn("🔄 Другой ответ", "ch:regen"), B.btn("🔊 Озвучить", "ch:tts")],
            [B.btn("🔁 Повторить", "x:again"), B.HOME]]
    return B.InlineKeyboardMarkup(inline_keyboard=rows)


# ---------- хуки ----------
async def text_hook(message, uid, u, text) -> bool:
    if u["mode"] != "chat":
        return False
    sub = B.pget(uid, "chat_sub", "talk")
    deep = bool(B.pget(uid, "deep", 0))
    mk = None
    if deep and B.REASONERS:
        mk = u["model"] if u["model"] in B.REASONERS else B.REASONERS[0]
    extra = "Рассуждай внимательно, проверяй расчёты и логику перед ответом." if deep else ""

    if sub == "search":
        from f_tools import search_and_answer
        return await _run(message, uid, lambda: search_and_answer(message, uid, text, mk=mk))

    async def job():
        ans = await B.do_chat(message, uid, text, extra, mk=mk, deep=deep, markup=chat_after(u))
        if ans and B.pget(uid, "voice", 0):
            await speak(message, ans)

    return await _run(message, uid, job)


async def _run(message, uid, factory) -> bool:
    await B.run_job(message, uid, factory, B.STATUS["chat"])
    return True


async def photo_hook(message, uid, u) -> bool:
    return False  # фото в чате разбирает общий обработчик


# ---------- озвучка ----------
async def speak(message, text: str):
    try:
        import edge_tts
    except ImportError:
        return await message.answer("🔊 Озвучка не установлена на сервере (нужен пакет edge-tts).")
    clean = re.sub(r"[*_`#>]", "", text)[:1500]
    voice = "ru-RU-SvetlanaNeural" if re.search(r"[а-яА-Я]", clean) else "en-US-JennyNeural"
    try:
        buf = io.BytesIO()
        async for chunk in edge_tts.Communicate(clean, voice).stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        if not buf.getvalue():
            raise RuntimeError("empty")
        await message.answer_audio(BufferedInputFile(buf.getvalue(), "answer.mp3"), title="Ответ AI 914")
    except Exception:
        B.log.exception("tts")
        await message.answer("🔊 Не получилось озвучить ответ. Попробуй позже.")


# ---------- кнопки ----------
@router.callback_query(F.data.startswith("n:chat"))
async def on_home(cq: CallbackQuery):
    uid = cq.from_user.id
    B.set_mode(uid, "chat")
    await cq.answer()
    await B.show(cq, home_view(B.get_user(uid, cq.from_user.full_name)))


@router.callback_query(F.data.startswith("ch:"))
async def on_chat(cq: CallbackQuery):
    uid = cq.from_user.id
    u = B.get_user(uid, cq.from_user.full_name)
    parts = cq.data.split(":")
    act = parts[1]
    if act == "sub":
        B.pset(uid, chat_sub=parts[2])
        await cq.answer("Режим выбран")
        return await B.show(cq, home_view(B.get_user(uid)))
    if act == "deep":
        B.pset(uid, deep=0 if B.pget(uid, "deep", 0) else 1)
        await cq.answer("Готово" if B.REASONERS else "Подходящих моделей нет — режим включён мягко")
        return await B.show(cq, home_view(B.get_user(uid)))
    if act == "voice":
        B.pset(uid, voice=0 if B.pget(uid, "voice", 0) else 1)
        await cq.answer("Готово")
        return await B.show(cq, home_view(B.get_user(uid)))
    if act == "models":
        await cq.answer()
        return await B.show(cq, models_view(u))
    if act == "persona":
        await cq.answer()
        return await B.show(cq, persona_view(u))
    if act == "ps" and parts[2] in PERSONAS:
        B.pset(uid, persona=parts[2])
        await cq.answer("Характер выбран")
        return await B.show(cq, persona_view(B.get_user(uid)))
    if act == "pick" and parts[2] in B.AVAILABLE:
        B.set_user(uid, model=parts[2])
        await cq.answer("Модель выбрана")
        return await B.show(cq, models_view(B.get_user(uid)))
    if act == "info" and parts[2] in B.AVAILABLE:
        prov, mid, label = B.AVAILABLE[parts[2]]
        fam = B.family_of(mid)[0]
        title, desc = CARDS.get(fam, CARDS["other"])
        await cq.answer()
        return await cq.message.answer(
            f"ℹ️ <b>{html.escape(label)}</b>\n<i>Семейство: {html.escape(title)}</i>\n\n{html.escape(desc)}\n\n"
            f"Провайдер: {html.escape(prov)}\nID: <code>{html.escape(mid)}</code>",
            reply_markup=B.kb([B.btn("🔮 Выбрать", f"ch:pick:{parts[2]}"), B.btn("⬅️ К моделям", "ch:models")]))
    if act == "regen":
        await cq.answer()
        if B.flood(uid):
            return await cq.message.answer(B.SLOW)
        hist = B.get_hist(uid, 30)
        if len(hist) >= 2 and hist[-1]["role"] == "assistant":  # убираем прошлый ответ, чтобы получить другой
            B.db.execute("DELETE FROM history WHERE id=(SELECT MAX(id) FROM history WHERE uid=?)", (uid,))
            B.db.execute("DELETE FROM history WHERE id=(SELECT MAX(id) FROM history WHERE uid=?)", (uid,))
            B.db.commit()
            last = hist[-2]["content"]
        else:
            last = u["last_text"]
        if not last:
            return await cq.message.answer("Нечего переделывать — напиши вопрос.")

        async def job():
            await B.do_chat(cq.message, uid, last, "Дай другой вариант ответа, иначе сформулированный.",
                            temp=1.0, markup=chat_after(u))
        return await B.run_job(cq.message, uid, job, B.STATUS["chat"])
    if act == "tts":
        await cq.answer("Озвучиваю…")
        last = [h for h in B.get_hist(uid, 6) if h["role"] == "assistant"]
        if not last:
            return await cq.message.answer("Пока нечего озвучивать.")
        return await speak(cq.message, last[-1]["content"])
    await cq.answer()
