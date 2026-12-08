"""Раздел «Учёба»: домашка (классы 5–11; готовое решение с пояснениями внутри, решение с объяснением словами,
проверка моего решения, тест), викторины, карточки, разбор ошибок."""
import asyncio
import base64
import html
import random
import re

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

import draw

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
    "hint": ("💡 Подсказка", "Только подсказки без ответа: с чего начать и какое правило применить. "
                           "Полное решение — отдельной кнопкой."),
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
    cls = (B.pget(uid, "hw_cls", 9) or 9)
    subj = u["subject"] or "любой школьный предмет"
    return (f"Ты опытный школьный репетитор. Ученик — {cls} класс, предмет: {subj}. Объясняй на уровне и по "
            f"программе {cls} класса российской школы, используй только понятия, которые ученик уже изучил. "
            "Формулы пиши обычным текстом (x^2, √, дроби через /), без LaTeX. Не выдумывай данных: если условие "
            "неполное или фото нечитаемо — скажи, чего не хватает. Если на фото или в тексте несколько заданий — реши "
            "все по порядку, начиная каждое с «Задание N». Решай очень внимательно: проверяй арифметику и знаки, "
            "подставляй ответ обратно. Последней строкой каждого решения — «Ответ: …» отдельно, как в тетради.")


def mode_prompt(uid: int, mode: str) -> str:
    base = base_prompt(uid)
    if mode == "solve":
        return (base + " ЗАДАЧА: дай ГОТОВОЕ решение в формате школьной тетради. КАЖДАЯ строка записи — это "
                "утверждение И сразу в скобках его ПРИЧИНА (по условию / по теореме / по определению / по формуле / "
                "по правилу). Не пиши объяснения отдельным абзацем после решения — причины стоят В САМОЙ ЗАПИСИ. "
                "Для доказательств в геометрии используй нумерацию и такой стиль, как в этом образце:\n"
                "Дано: ∠A = ∠D, AB = DE, ∠B = ∠E. Доказать: △ABC = △DEF.\n"
                "Доказательство:\n"
                "1) AB = DE (по условию);\n"
                "2) ∠A = ∠D (по условию);\n"
                "3) ∠B = ∠E (по условию), а эти углы прилежат к сторонам AB и DE;\n"
                "4) значит, △ABC = △DEF по второму признаку равенства треугольников (по стороне и двум прилежащим "
                "к ней углам). Что и требовалось доказать.\n"
                "Если углы равны по другой причине, так и пиши: «∠1 = ∠2 (как вертикальные)», «∠3 = ∠4 (как накрест "
                "лежащие при a ∥ b и секущей c)», «BO = OD (O — середина BD)», «AC — общая сторона». Называй именно "
                "тот признак или теорему, которые применил (первый, второй, третий признак; теорема Пифагора и т. д.) "
                "и поясняй, ПОЧЕМУ он подходит (какие элементы равны). "
                "Для алгебры и физики — такая же запись: каждое действие и в скобках причина, например «x^2 = 49 "
                "(перенесли 3 в правую часть с обратным знаком)», «D = b^2 − 4ac = 25 (формула дискриминанта)», "
                "«t = S / v (из формулы пути S = v·t)». Для русского языка и сочинения: готовый текст, а причина "
                "в скобках рядом с местом («запятая нужна (перед «что» — союз в сложноподчинённом предложении)», "
                "«(приём: эпитет)»). Начинай с «Дано / Найти / Решение» (для текстов — сразу с текста). В конце — "
                "«Ответ: …». Не используй вступлений и лекций.")
    if mode == "explain":
        return (base + " ЗАДАЧА: сначала краткое решение по шагам с названием формулы/правила на каждом шаге, "
                "затем отдельный блок «🧠 Объяснение словами»: простыми словами, почему делаем именно так, "
                "откуда берётся формула, какая типичная ошибка и как самому проверить ответ.")
    if mode == "hint":
        return (base + " ЗАДАЧА: НЕ давай решения и итогового ответа. Дай 3 подсказки по нарастанию: 1) с чего "
                "начать и что в условии главное; 2) какое правило, теорема или формула здесь работает; 3) каким "
                "должен быть первый шаг. Заверши фразой: «Нужно полное решение — нажми кнопку ниже».")
    if mode == "check":
        return (base + " ЗАДАЧА: ученик прислал задание и своё решение или ответ. Проверь каждый шаг: "
                "✅ верно / ❌ ошибка. Для каждой ошибки покажи, где именно, объясни почему и дай верный вариант "
                "(с названием правила или формулы). В конце — вердикт и оценка по 5-балльной шкале. "
                "Если решения ученика нет в сообщении — попроси прислать его.")
    return base


# ---------- экраны ----------
def hw_view(u) -> tuple:
    uid = u["id"]
    cls = (B.pget(uid, "hw_cls", 9) or 9)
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
    rows.append([B.btn("Любой предмет", "hw:sub:-1")])
    modes = [B.btn(("✅ " if mode == k else "") + v[0], f"hw:mode:{k}") for k, v in MODES.items()]
    rows += [modes[0:2], modes[2:4], modes[4:5]]
    rows.append([B.btn("🔁 Разбор ошибок", "st:mist"), B.btn("📚 История решений", "hw:hist")])
    rows.append([B.HOME])
    return text, B.InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("hw:"))
async def on_hw(cq: CallbackQuery):
    uid = cq.from_user.id
    B.get_user(uid, cq.from_user.full_name)
    parts = cq.data.split(":")
    act = parts[1]
    if act in ("simpler", "other", "full"):
        await cq.answer()
        if act == "full":
            B.pset(uid, hw_mode="solve")
        return await B.run_job(cq.message, uid, lambda: follow_up(cq.message, uid, act), B.STATUS["chat"])
    if act == "docx":
        await cq.answer()
        last = B.pget(uid, "hw_last") or {}
        if not last.get("answer"):
            return await cq.message.answer("Пока нечего сохранять.")
        blob = await asyncio.to_thread(B.H.docx_from_text, "Решение", last["answer"])
        return await cq.message.answer_document(BufferedInputFile(blob, "Решение.docx"), caption="Решение в Word.")
    if act == "hist":
        await cq.answer()
        rows = B.db.execute("SELECT id,subject,task,ts FROM solutions WHERE uid=? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        if not rows:
            return await cq.message.answer("История решений пуста.", reply_markup=B.kb([B.btn("К домашке", "hw:home")]))
        btns = [[B.btn(f"{r['ts'][5:]} · {(r['subject'] or 'задание')}: {r['task'][:28]}", f"hw:sol:{r['id']}")] for r in rows]
        return await cq.message.answer("<b>История решений</b> (последние 10). Нажми, чтобы открыть.",
                                       reply_markup=B.InlineKeyboardMarkup(inline_keyboard=btns + [[B.HOME]]))
    if act == "sol":
        await cq.answer()
        r = B.db.execute("SELECT * FROM solutions WHERE id=? AND uid=?", (int(parts[2]), uid)).fetchone()
        if not r:
            return await cq.message.answer("Решение не найдено.")
        B.pset(uid, hw_last={"task": r["task"], "answer": r["answer"]})
        return await B.send_long(cq.message, r["answer"], hw_after("solve"))
    if act == "home":
        B.set_mode(uid, "hw")
    elif act == "cls" and parts[2].isdigit() and int(parts[2]) in CLASSES:
        B.pset(uid, hw_cls=int(parts[2]))
        cur = B.get_user(uid)["subject"]
        ok = any(n == cur and lo <= int(parts[2]) <= hi for n, lo, hi in SUBJECTS)
        if cur and not ok:
            B.set_user(uid, subject="")
    elif act == "sub":
        i, cls = int(parts[2]), (B.pget(uid, "hw_cls", 9) or 9)
        avail = [n for n, lo, hi in SUBJECTS if lo <= cls <= hi]
        # номера кнопок идут по полному списку, поэтому берём имя оттуда
        B.set_user(uid, subject=SUBJECTS[i][0] if 0 <= i < len(SUBJECTS) and SUBJECTS[i][0] in avail else "")
    elif act == "mode" and parts[2] in MODES:
        B.pset(uid, hw_mode=parts[2])
    await cq.answer("Готово")
    await B.show(cq, hw_view(B.get_user(uid)))


# ---------- чертёж и решение ----------
FIG_SUBJECTS = {"", "Геометрия", "Физика", "Математика", "Алгебра", "Информатика"}
VERIFY_SUBJECTS = {"", "Геометрия", "Физика", "Математика", "Алгебра", "Химия", "Информатика"}
FIG_PROMPT = (
    "По условию задачи и её решению составь схему чертежа. Верни ТОЛЬКО JSON. Если чертёж не нужен (в задаче нет "
    'фигуры или схемы) — {"draw": false}. Иначе: {"draw": true, "points": {"A": [x, y]}, "segments": [["A","B"]], '
    '"dashed": [], "circles": [{"center": "O", "r": 5}], "right_angles": [["A","B","C"]], "angles": [["A","B","C"]], '
    '"equal": [["AB","DE"]], "labels": [{"at": "A", "text": "5 см"}]}. Координаты — числа в одной системе (y вверх). '
    "Фигура ДОЛЖНА быть геометрически точной: отрезки и углы, равные по условию, равны по координатам; прямые углы "
    "строго 90°; середины — ровно посередине; параллельные прямые параллельны; окружность проходит через указанные "
    "точки. Вершины называй как в задаче. В right_angles и angles средняя буква — вершина. equal — группы равных "
    "отрезков. Подписи (labels) — только числа и величины из условия. "
    'Если нужен ГРАФИК функции (построить график, найти корни/вершину по графику), верни вместо фигуры: {"draw": true, '
    '"type": "graph", "functions": [{"expr": "x^2-4*x+3", "label": "y = x² − 4x + 3"}], "x_range": [-2, 6], '
    '"marked": [{"x": 1, "y": 0, "label": "(1; 0)"}]}. В expr — только x, числа, + - * / ^, скобки, sin, cos, tan, sqrt, '
    "log, ln, abs.")


def best_model() -> str | None:
    return B.REASONERS[0] if B.REASONERS else None


async def make_figure(uid: int, task: str, solution: str) -> bytes | None:
    """Чертёж по задаче; если он не нужен или не получился — None (решение отправится и без него)."""
    try:
        raw = await B.ask(B.get_user(uid), [{"role": "system", "content": FIG_PROMPT},
                                            {"role": "user", "content": f"Задача:\n{task[:2500]}\n\nРешение:\n{solution[:3500]}"}],
                          mk=best_model(), temperature=0.1, max_tokens=1800, json_mode=True)
        spec = B.H.parse_json(raw)
        if not spec.get("draw"):
            return None
        return await asyncio.to_thread(draw.render, spec)
    except Exception:
        B.log.warning("figure failed", exc_info=True)
        return None


VERIFY_PROMPT = ("Ты строгий проверяющий по школьным предметам. Тебе дано задание и готовое решение. Реши задание сам "
                 "независимо (арифметика, знаки, преобразования, применение теорем и формул, подстановка ответа) и "
                 "сравни. Если решение и ответ полностью верны — ответь ровно одним словом: OK. Если есть ошибка — "
                 "выдай ПОЛНОСТЬЮ исправленное решение в том же формате (каждая строка с причиной в скобках, в конце "
                 "«Ответ: …»), без слов о том, что ты проверял.")


async def verify(uid: int, task: str, ans: str, hm: str) -> str:
    """Второй проход: независимая проверка другой моделью. Ошибки исправляются до отправки ученику."""
    try:
        u = B.get_user(uid)
        models = B.REASONERS
        mk = models[1] if len(models) > 1 else best_model()
        out = await B.ask(u, [{"role": "system", "content": VERIFY_PROMPT},
                              {"role": "user", "content": f"Задание:\n{task[:2500]}\n\nРешение:\n{ans[:6000]}"}],
                          mk=mk, deep=True, temperature=0.1, max_tokens=3500)
        out = (out or "").strip()
        if out and not out.upper().startswith("OK") and len(out) > 80:
            B.log.info("решение исправлено проверяющим")
            return out
    except Exception:
        B.log.warning("verify failed", exc_info=True)
    return ans


def save_solution(uid: int, subject: str, task: str, ans: str):
    B.db.execute("INSERT INTO solutions(uid,subject,task,answer,ts) VALUES(?,?,?,?,?)",
                 (uid, subject or "", task[:300], ans[:6000], B.today()))
    B.db.execute("DELETE FROM solutions WHERE uid=? AND id NOT IN (SELECT id FROM solutions WHERE uid=? ORDER BY id DESC LIMIT 30)",
                 (uid, uid))
    B.db.commit()
    B.pset(uid, hw_last={"task": task[:3000], "answer": ans[:6000]})


async def homework(message, uid: int, text: str, b64: str | None = None):
    """Решение задания (текст или фото) лучшей моделью, проверка вторым проходом.
    Если нужен чертёж или график — сначала картинка, ниже решение, в конце «Ответ»."""
    if not B.take_quota(uid, "homework"):
        return await message.answer(B.limit_text())
    u = B.get_user(uid)
    hm = B.pget(uid, "hw_mode", "solve")
    subj = u["subject"] or ""
    system = mode_prompt(uid, hm)
    async with B.ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        if b64:
            prompt = text or {"solve": "Реши задание с фото.", "explain": "Реши задание с фото и объясни.",
                              "check": "Проверь решение ученика на фото.", "hint": "Дай подсказки к заданию с фото."}[hm]
            ans = await B.vision_text(uid, b64, prompt, system, max_tokens=3500)
            text = text or "задание на фото"
        else:
            msgs = [{"role": "system", "content": B.build_system(u, system)}, *B.get_hist(uid),
                    {"role": "user", "content": text}]
            ans = await B.ask(u, msgs, mk=best_model(), deep=True, temperature=0.2, max_tokens=3500)
        if ans and hm in ("solve", "explain") and subj in VERIFY_SUBJECTS:
            ans = await verify(uid, text, ans, hm)
        fig = None
        if ans and hm in ("solve", "explain") and subj in FIG_SUBJECTS:
            fig = await make_figure(uid, text, ans)
    if not ans:
        return await message.answer("Получился пустой ответ. Переформулируй условие или пришли фото чётче.")
    if fig:
        await message.answer_photo(BufferedInputFile(fig, "chertezh.png"), caption="Чертёж. Решение ниже.")
    B.add_hist(uid, "user", f"[{hm}] {text}"[:3000])
    B.add_hist(uid, "assistant", ans)
    if hm != "hint":
        save_solution(uid, subj, text, ans)
    else:
        B.pset(uid, hw_last={"task": text[:3000], "answer": ""})
    await B.send_long(message, ans, hw_after(hm))
    await B.after_answer(message, uid)


async def follow_up(message, uid: int, kind: str):
    last = B.pget(uid, "hw_last") or {}
    if not last.get("task"):
        return await message.answer("Сначала пришли задание.")
    instr = {"simpler": "Объясни это решение ещё проще, как ученику, который ничего не понял: короткие шаги, "
                        "бытовые примеры, что значит каждый термин. Формат тетради сохрани.",
             "other": "Реши это же задание ДРУГИМ способом (в том же формате тетради: каждая строка с причиной "
                      "в скобках, в конце «Ответ: …»), затем сравни ответы.",
             "full": "Реши задание полностью (формат тетради: каждая строка с причиной в скобках, в конце «Ответ: …»)."}[kind]
    u = B.get_user(uid)
    if not B.take_quota(uid, "homework"):
        return await message.answer(B.limit_text())
    body = f"Задание:\n{last['task']}" + (f"\n\nМоё решение:\n{last['answer']}" if last.get("answer") else "")
    async with B.ChatActionSender.typing(bot=message.bot, chat_id=message.chat.id):
        ans = await B.ask(u, [{"role": "system", "content": B.build_system(u, base_prompt(uid))},
                              {"role": "user", "content": f"{instr}\n\n{body}"}],
                          mk=best_model(), deep=True, temperature=0.2, max_tokens=3500)
    if kind in ("other", "full"):
        save_solution(uid, u["subject"] or "", last["task"], ans)
    await B.send_long(message, ans, hw_after("solve"))
    await B.after_answer(message, uid)


# ---------- ввод ----------
async def text_hook(message, uid, u, text) -> bool:
    mode = u["mode"]
    if mode == "hw":
        hm = B.pget(uid, "hw_mode", "solve")
        if hm == "test":
            return await _run(message, uid, lambda: start_quiz(message, uid, text, (B.pget(uid, "hw_cls", 9) or 9),
                                                               u["subject"], 5, "test"))
        return await _run(message, uid, lambda: homework(message, uid, text))
    if mode == "st:quiz":
        return await _run(message, uid, lambda: start_quiz(message, uid, text, (B.pget(uid, "hw_cls", 9) or 9),
                                                           u["subject"], 6, "quiz"))
    if mode == "st:flash":
        return await _run(message, uid, lambda: start_cards(message, uid, text))
    return False


async def _run(message, uid, factory) -> bool:
    await B.run_job(message, uid, factory, B.STATUS["chat"])
    return True


def hw_after(hm: str = "solve"):
    if hm == "hint":
        return B.kb([B.btn("Полное решение", "hw:full")], [B.btn("Класс и режим", "hw:home"), B.HOME])
    return B.kb([B.btn("Объясни проще", "hw:simpler"), B.btn("Другим способом", "hw:other")],
                [B.btn("Скачать в Word", "hw:docx"), B.btn("Тест по теме", "hw:mode:test")],
                [B.btn("Класс и режим", "hw:home"), B.HOME])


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
            await start_quiz(message, uid, (caption + " " + topic).strip(), (B.pget(uid, "hw_cls", 9) or 9),
                             u["subject"], 5, "test")
            return
        await homework(message, uid, caption, b64)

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
    row = [B.btn(f"{LETTERS[j]}", f"qz:a:{st['i']}:{j}") for j in range(4)]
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
        text += "\nБез ошибок."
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
                                                                    "ошибки:\n" + listing, (B.pget(uid, "hw_cls", 9) or 9), "", 5, "quiz"),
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
    cls = (B.pget(uid, "hw_cls", 9) or 9)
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


@router.callback_query(F.data == "f:quiz")
async def on_file_quiz(cq: CallbackQuery):
    uid = cq.from_user.id
    u = B.get_user(uid)
    await cq.answer()
    if not u["file_text"]:
        return await cq.message.answer("Сначала пришли файл.")
    topic = f"Материал файла «{u['file_name']}»:\n{u['file_text'][:6000]}"
    await B.run_job(cq.message, uid, lambda: start_quiz(cq.message, uid, topic, (B.pget(uid, "hw_cls", 9) or 9),
                                                        u["subject"], 6, "quiz"), B.STATUS["chat"])
