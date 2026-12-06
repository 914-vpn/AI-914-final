"""Раздел «Учёба»: домашка (классы 5–11; готовое решение с пояснениями внутри, решение с объяснением словами,
проверка моего решения, тест), викторины, карточки, разбор ошибок."""
import base64
import html
import random
import re

from aiogram import F, Router
from aiogram.types import CallbackQuery

router = Router()
B = None

CLASSES = [5, 6, 7, 8, 9, 10, 11]
SUBJECTS = [("Математика", 5, 6), ("Алгебра", 7, 11), ("Геометрия", 7, 11), ("Физика", 7, 11),
            ("Химия", 8, 11), ("Биология", 5, 11), ("История", 5, 11), ("География", 5, 11),
            ("Русский язык", 5, 11), ("Литература", 5, 11), ("Английский язык", 5, 11),
            ("Информатика", 7, 11), ("Обществознание", 6, 11), ("Сочинение", 5, 11)]
MODES = {
    "solve": ("✅ Готовое решение", "Полное решение, где пояснения («по второму признаку», «по формуле…») "
                                    "стоят прямо внутри шагов — как в хорошем ГДЗ."),
    "explain": ("🧠 С объяснением словами", "Решение, а затем отдельный разбор простыми словами: почему так "
                                            "и откуда берутся формулы."),
    "check": ("🔎 Проверить моё", "Пришли задание и своё решение — найду ошибки и объясню, как правильно."),
    "test": ("📝 Тест", "Проверочное задание из 5 вопросов по твоей теме с оценкой и разбором ошибок."),
}


def setup(bot_module):
    global B
    B = bot_module
    B.TEXT_HOOKS.append(text_hook)
    B.PHOTO_HOOKS.append(photo_hook)


# ---------- промпты ----------
def base_prompt(uid: int) -> str:
    u = B.get_user(uid)
    cls = B.pget(uid, "hw_cls", 9)
    subj = u["subject"] or "любой школьный предмет"
    return (f"Ты опытный школьный репетитор. Ученик — {cls} класс, предмет: {subj}. Объясняй на уровне и по "
            f"программе {cls} класса российской школы, используй только понятия, которые ученик уже изучил. "
            "Формулы пиши обычным текстом (x^2, √, дроби через /), без LaTeX. Не выдумывай данных: если условие "
            "неполное или фото нечитаемо — скажи, чего не хватает.")


def mode_prompt(uid: int, mode: str) -> str:
    base = base_prompt(uid)
    if mode == "solve":
        return (base + " ЗАДАЧА: дай ГОТОВОЕ решение, оформленное как в тетради (Дано / Найти / Решение / Ответ — "
                "для задач; для текстов, сочинений и упражнений — готовый текст). ГЛАВНОЕ ПРАВИЛО: пояснения стоят "
                "ВНУТРИ самого решения, рядом с каждым шагом, в скобках или после тире. Примеры: «△ABC = △DEF "
                "(по второму признаку: сторона и два прилежащих к ней угла)», «x^2 = 49 (формула площади квадрата "
                "S = a^2)», «∠A = 180° − 90° − 35° = 55° (сумма углов треугольника 180°)», «ставим запятую "
                "(перед «что» — сложноподчинённое предложение)». Называй теорему, признак, свойство, формулу или "
                "правило на каждом шаге. Для сочинения: готовый текст, где в скобках или примечаниях отмечены "
                "приём, аргумент, правило. Отдельные длинные лекции не пиши. В конце — «Ответ: …».")
    if mode == "explain":
        return (base + " ЗАДАЧА: сначала краткое решение по шагам с названием формулы/правила на каждом шаге, "
                "затем отдельный блок «🧠 Объяснение словами»: простыми словами, почему делаем именно так, "
                "откуда берётся формула, какая типичная ошибка и как самому проверить ответ.")
    if mode == "check":
        return (base + " ЗАДАЧА: ученик прислал задание и своё решение или ответ. Проверь каждый шаг: "
                "✅ верно / ❌ ошибка. Для каждой ошибки покажи, где именно, объясни почему и дай верный вариант "
                "(с названием правила или формулы). В конце — вердикт и оценка по 5-балльной шкале. "
                "Если решения ученика нет в сообщении — попроси прислать его.")
    return base


# ---------- экраны ----------
def hw_view(u) -> tuple:
    uid = u["id"]
    cls = B.pget(uid, "hw_cls", 9)
    mode = B.pget(uid, "hw_mode", "solve")
    subj = u["subject"]
    text = (f"📚 <b>Домашка</b>\n🎓 Класс: <b>{cls}</b> · Предмет: <b>{html.escape(subj or 'любой')}</b>\n"
            f"Режим: <b>{MODES[mode][0]}</b>\n\n<i>{html.escape(MODES[mode][1])}</i>\n\n"
            + ("Теперь пришли <b>фото задания</b> или напиши условие 👇" if mode != "test"
               else "Напиши <b>тему</b> теста (например: «квадратные уравнения») или пришли фото параграфа 👇"))
    cls_row = [B.btn(("✅" if c == cls else "🎓") + str(c), f"hw:cls:{c}") for c in CLASSES]
    subj_btns = [B.btn(("✅ " if subj == n else "") + n, f"hw:sub:{i}")
                 for i, (n, lo, hi) in enumerate(SUBJECTS) if lo <= cls <= hi]
    rows = [cls_row[:4], cls_row[4:]]
    rows += [subj_btns[i:i + 2] for i in range(0, len(subj_btns), 2)]
    rows.append([B.btn("🔮 Любой предмет", "hw:sub:-1")])
    modes = [B.btn(("✅ " if mode == k else "💜 ") + v[0], f"hw:mode:{k}") for k, v in MODES.items()]
    rows += [modes[0:2], modes[2:4]]
    rows.append([B.btn("🔁 Разбор ошибок", "st:mist"), B.HOME])
    return text, B.InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("hw:"))
async def on_hw(cq: CallbackQuery):
    uid = cq.from_user.id
    B.get_user(uid, cq.from_user.full_name)
    parts = cq.data.split(":")
    act = parts[1]
    if act == "home":
        B.set_mode(uid, "hw")
    elif act == "cls" and parts[2].isdigit() and int(parts[2]) in CLASSES:
        B.pset(uid, hw_cls=int(parts[2]))
        cur = B.get_user(uid)["subject"]
        ok = any(n == cur and lo <= int(parts[2]) <= hi for n, lo, hi in SUBJECTS)
        if cur and not ok:
            B.set_user(uid, subject="")
    elif act == "sub":
        i, cls = int(parts[2]), B.pget(uid, "hw_cls", 9)
        avail = [n for n, lo, hi in SUBJECTS if lo <= cls <= hi]
        # номера кнопок идут по полному списку, поэтому берём имя оттуда
        B.set_user(uid, subject=SUBJECTS[i][0] if 0 <= i < len(SUBJECTS) and SUBJECTS[i][0] in avail else "")
    elif act == "mode" and parts[2] in MODES:
        B.pset(uid, hw_mode=parts[2])
    await cq.answer("Готово")
    await B.show(cq, hw_view(B.get_user(uid)))


# ---------- ввод ----------
async def text_hook(message, uid, u, text) -> bool:
    mode = u["mode"]
    if mode == "hw":
        hm = B.pget(uid, "hw_mode", "solve")
        if hm == "test":
            return await _run(message, uid, lambda: start_quiz(message, uid, text, B.pget(uid, "hw_cls", 9),
                                                               u["subject"], 5, "test"))
        extra = mode_prompt(uid, hm)
        return await _run(message, uid, lambda: B.do_chat(message, uid, text, extra, kind="homework",
                                                          max_tokens=3000, temp=0.3,
                                                          markup=hw_after()))
    if mode == "st:quiz":
        return await _run(message, uid, lambda: start_quiz(message, uid, text, B.pget(uid, "hw_cls", 9),
                                                           u["subject"], 6, "quiz"))
    if mode == "st:flash":
        return await _run(message, uid, lambda: start_cards(message, uid, text))
    return False


async def _run(message, uid, factory) -> bool:
    await B.run_job(message, uid, factory, B.STATUS["chat"])
    return True


def hw_after():
    return B.kb([B.btn("🔁 Повторить", "x:again"), B.btn("🎓 Класс/режим", "hw:home")],
                [B.btn("📝 Тест по теме", "hw:mode:test"), B.HOME])


async def photo_hook(message, uid, u) -> bool:
    if u["mode"] != "hw":
        return False
    hm = B.pget(uid, "hw_mode", "solve")
    caption = message.caption or ""

    async def job():
        buf = await message.bot.download(message.photo[-1])
        b64 = base64.b64encode(buf.read()).decode()
        if hm == "test":  # фото -> тема -> тест
            topic = await B.vision_text(uid, b64, "Кратко (1–2 предложения) опиши тему и ключевое содержание "
                                                  "задания или параграфа на фото.", max_tokens=300)
            await start_quiz(message, uid, (caption + " " + topic).strip(), B.pget(uid, "hw_cls", 9),
                             u["subject"], 5, "test")
            return
        prompt = caption or {"solve": "Реши задание с фото.", "explain": "Реши задание с фото и объясни.",
                             "check": "Проверь решение ученика на фото."}[hm]
        await B.do_vision(message, uid, b64, prompt, mode_prompt(uid, hm), markup=hw_after())

    await B.run_job(message, uid, job, B.STATUS["vision"])
    return True


# ---------- тесты и викторины ----------
QUIZ: dict[int, dict] = {}
LETTERS = "ABCD"


async def start_quiz(message, uid: int, topic: str, cls: int, subject: str, n: int, kind: str):
    if not B.take_quota(uid, "quiz"):
        return await message.answer(B.limit_text())
    u = B.get_user(uid)
    topic = topic.strip()[:600] or "общие знания"
    system = (f"Составь проверочный тест для {cls} класса, предмет: {subject or 'по теме'}. Тема/материал: "
              f"«{topic}». Ровно {n} вопросов, у каждого 4 варианта ответа и ровно один правильный. Вопросы по "
              "программе класса, без двусмысленности, ответы проверяемы. Формулы текстом. Верни ТОЛЬКО JSON: "
              '{"questions":[{"q":"...","options":["...","...","...","..."],"answer":0,"why":"краткое объяснение '
              'правильного ответа"}]}. answer — номер правильного варианта (0–3).')
    raw = await B.ask(u, [{"role": "system", "content": system}, {"role": "user", "content": topic}],
                      temperature=0.5, max_tokens=3500, json_mode=True)
    try:
        items = B.H.parse_json(raw).get("questions", [])
    except Exception:
        items = []
    qs = []
    for it in items:
        opts = it.get("options") or []
        if isinstance(it.get("q"), str) and len(opts) == 4 and isinstance(it.get("answer"), int) and 0 <= it["answer"] < 4:
            order = random.sample(range(4), 4)  # перемешиваем, чтобы верный не стоял всегда первым
            qs.append({"q": it["q"], "options": [str(opts[i]) for i in order],
                       "answer": order.index(it["answer"]), "why": str(it.get("why", ""))})
    if not qs:
        raise B.LLMError("😕 Не получилось составить тест. Попробуй уточнить тему и повторить.")
    QUIZ[uid] = {"qs": qs[:n], "i": 0, "score": 0, "wrong": [], "subject": subject or "", "topic": topic,
                 "cls": cls, "kind": kind}
    await send_question(message, uid)


def q_text(st: dict) -> str:
    q = st["qs"][st["i"]]
    opts = "\n".join(f"<b>{LETTERS[j]})</b> {html.escape(o)}" for j, o in enumerate(q["options"]))
    return f"📝 <b>Вопрос {st['i'] + 1}/{len(st['qs'])}</b>\n\n{html.escape(q['q'])}\n\n{opts}"


async def send_question(message, uid: int):
    st = QUIZ[uid]
    row = [B.btn(f"🟣 {LETTERS[j]}", f"qz:a:{st['i']}:{j}") for j in range(4)]
    await message.answer(q_text(st), reply_markup=B.kb(row, [B.btn("⛔ Закончить", "qz:end")]))


async def finish_quiz(message, uid: int):
    st = QUIZ.pop(uid, None)
    if not st:
        return
    n, score = len(st["qs"]), st["score"]
    pct = round(100 * score / n) if n else 0
    mark = 5 if pct >= 90 else 4 if pct >= 70 else 3 if pct >= 50 else 2
    text = f"🏁 <b>Готово!</b>\nРезультат: <b>{score}/{n}</b> ({pct}%)\n"
    if st["kind"] == "test":
        text += f"Оценка: <b>{mark}</b>\n"
    if st["wrong"]:
        text += "\n<b>Над чем поработать:</b>\n" + "\n".join(f"• {html.escape(w['q'][:120])}" for w in st["wrong"])
    else:
        text += "\n🔥 Без ошибок!"
    rows = [[B.btn("🔁 Новый тест по теме", "qz:again")]]
    if st["wrong"]:
        rows.append([B.btn("🧠 Разобрать ошибки", "st:mist")])
    rows.append([B.btn("📚 Домашка", "hw:home"), B.HOME])
    B.pset(uid, last_quiz={"topic": st["topic"], "subject": st["subject"], "cls": st["cls"], "kind": st["kind"]})
    await message.answer(text, reply_markup=B.kb(*rows))


@router.callback_query(F.data.startswith("qz:"))
async def on_quiz(cq: CallbackQuery):
    uid = cq.from_user.id
    parts = cq.data.split(":")
    act = parts[1]
    st = QUIZ.get(uid)
    if act == "again":
        await cq.answer()
        last = B.pget(uid, "last_quiz")
        if not last:
            return await cq.message.answer("Сначала пройди тест.")
        return await B.run_job(cq.message, uid, lambda: start_quiz(cq.message, uid, last["topic"], last["cls"],
                                                                   last["subject"], 5, last["kind"]), B.STATUS["chat"])
    if not st:
        await cq.answer("Тест уже закончен")
        return
    if act == "end":
        await cq.answer()
        return await finish_quiz(cq.message, uid)
    if act == "next":
        await cq.answer()
        st["i"] += 1
        if st["i"] >= len(st["qs"]):
            return await finish_quiz(cq.message, uid)
        return await send_question(cq.message, uid)
    if act == "a":
        i, j = int(parts[2]), int(parts[3])
        if i != st["i"]:
            return await cq.answer("Этот вопрос уже пройден")
        q = st["qs"][i]
        right = j == q["answer"]
        if right:
            st["score"] += 1
            await cq.answer("✅ Верно!")
        else:
            await cq.answer("❌ Неверно")
            st["wrong"].append(q)
            B.db.execute("INSERT INTO mistakes(uid,subject,q,correct,why) VALUES(?,?,?,?,?)",
                         (uid, st["subject"], q["q"][:400], q["options"][q["answer"]][:200], q["why"][:400]))
            B.db.commit()
        verdict = "✅ <b>Верно!</b>" if right else (f"❌ <b>Неверно.</b> Правильный ответ: "
                                                   f"<b>{LETTERS[q['answer']]}) {html.escape(q['options'][q['answer']])}</b>")
        why = f"\n\n💡 {html.escape(q['why'])}" if q["why"] else ""
        last = st["i"] == len(st["qs"]) - 1
        await B.quiet(cq.message.edit_text(
            q_text(st) + f"\n\n{verdict}{why}",
            reply_markup=B.kb([B.btn("🏁 Итог" if last else "➡️ Дальше", "qz:next")])))


# ---------- разбор ошибок ----------
@router.callback_query(F.data.startswith("st:"))
async def on_study(cq: CallbackQuery):
    uid = cq.from_user.id
    B.get_user(uid, cq.from_user.full_name)
    act = cq.data[3:]
    await cq.answer()
    msg = cq.message
    if act == "quiz":
        B.set_mode(uid, "st:quiz")
        return await msg.answer("❓ <b>Викторина по теме</b>\nНапиши тему (например: «Великая Отечественная война» "
                                "или «дроби») — задам 6 вопросов с вариантами ответов.", reply_markup=B.kb([B.HOME]))
    if act == "flash":
        B.set_mode(uid, "st:flash")
        return await msg.answer("🃏 <b>Карточки для запоминания</b>\nНапиши тему или вставь текст — сделаю карточки "
                                "«вопрос → ответ» и потренирую тебя.", reply_markup=B.kb([B.HOME]))
    if act == "mist":
        rows = B.db.execute("SELECT * FROM mistakes WHERE uid=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()
        if not rows:
            return await msg.answer("🔁 <b>Разбор ошибок</b>\nОшибок пока нет — пройди тест, и я запомню, "
                                    "где ты ошибся.", reply_markup=B.kb([B.btn("📝 Пройти тест", "hw:mode:test")], [B.HOME]))
        body = "\n\n".join(f"❌ {html.escape(r['q'][:200])}\n✅ <b>{html.escape(r['correct'])}</b>\n💡 {html.escape(r['why'])}"
                           for r in rows)
        return await msg.answer(f"🔁 <b>Разбор ошибок</b> (последние)\n\n{body}", reply_markup=B.kb(
            [B.btn("🧪 Тест по ошибкам", "st:mtest"), B.btn("🧠 Объясни подробнее", "st:mexp")],
            [B.btn("🗑 Очистить", "st:mclear"), B.HOME]))
    if act == "mclear":
        B.db.execute("DELETE FROM mistakes WHERE uid=?", (uid,))
        B.db.commit()
        return await msg.answer("🗑 Список ошибок очищен.", reply_markup=B.kb([B.HOME]))
    if act in ("mtest", "mexp"):
        rows = B.db.execute("SELECT q,correct FROM mistakes WHERE uid=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()
        if not rows:
            return await msg.answer("Ошибок нет.")
        listing = "\n".join(f"- {r['q']} (верно: {r['correct']})" for r in rows)
        if act == "mtest":
            return await B.run_job(msg, uid, lambda: start_quiz(msg, uid, "Новые вопросы на те же темы, где были "
                                                                    "ошибки:\n" + listing, B.pget(uid, "hw_cls", 9), "", 5, "quiz"),
                                   B.STATUS["chat"])
        return await B.run_job(msg, uid, lambda: B.do_chat(
            msg, uid, "Объясни подробно простыми словами, почему верны эти ответы и как не ошибаться:\n" + listing,
            base_prompt(uid), markup=B.kb([B.HOME]), kind="homework"), B.STATUS["chat"])


# ---------- карточки ----------
FLASH: dict[int, dict] = {}


async def start_cards(message, uid: int, topic: str):
    if not B.take_quota(uid, "cards"):
        return await message.answer(B.limit_text())
    u = B.get_user(uid)
    cls = B.pget(uid, "hw_cls", 9)
    system = (f"Сделай 10 учебных карточек для {cls} класса по теме/тексту пользователя. Короткий вопрос на лицевой "
              'стороне, краткий точный ответ на обратной. Верни ТОЛЬКО JSON: {"cards":[{"front":"...","back":"..."}]}.')
    raw = await B.ask(u, [{"role": "system", "content": system}, {"role": "user", "content": topic[:3000]}],
                      temperature=0.4, max_tokens=2500, json_mode=True)
    try:
        cards = [c for c in B.H.parse_json(raw).get("cards", []) if c.get("front") and c.get("back")]
    except Exception:
        cards = []
    if not cards:
        raise B.LLMError("😕 Не получилось сделать карточки. Уточни тему и повтори.")
    FLASH[uid] = {"queue": cards[:12], "known": 0, "again": 0, "shown": False}
    await send_card(message, uid)


async def send_card(message, uid: int):
    st = FLASH.get(uid)
    if not st or not st["queue"]:
        st = FLASH.pop(uid, {"known": 0, "again": 0})
        return await message.answer(f"🏁 Карточки пройдены! Знаешь с первого раза: <b>{st['known']}</b>, "
                                    f"повторял: <b>{st['again']}</b>.",
                                    reply_markup=B.kb([B.btn("🃏 Новые карточки", "st:flash"), B.HOME]))
    c = st["queue"][0]
    st["shown"] = False
    await message.answer(f"🃏 <b>Осталось: {len(st['queue'])}</b>\n\n{html.escape(str(c['front']))}",
                         reply_markup=B.kb([B.btn("👁 Показать ответ", "fc:show")], [B.btn("⛔ Закончить", "fc:end")]))


@router.callback_query(F.data.startswith("fc:"))
async def on_card(cq: CallbackQuery):
    uid = cq.from_user.id
    st = FLASH.get(uid)
    act = cq.data[3:]
    await cq.answer()
    if not st:
        return
    if act == "end":
        FLASH.pop(uid, None)
        return await cq.message.answer("Хорошо, закончили.", reply_markup=B.kb([B.HOME]))
    c = st["queue"][0]
    if act == "show":
        return await B.quiet(cq.message.edit_text(
            f"🃏 {html.escape(str(c['front']))}\n\n✅ <b>{html.escape(str(c['back']))}</b>",
            reply_markup=B.kb([B.btn("✅ Знаю", "fc:ok"), B.btn("🔁 Повторить", "fc:again")])))
    st["queue"].pop(0)
    if act == "again":
        st["again"] += 1
        st["queue"].append(c)
    else:
        st["known"] += 1
    await send_card(cq.message, uid)
