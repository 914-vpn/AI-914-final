"""Анкета: как обращаться, возраст, класс, интересы, о себе. Используется в ответах ИИ."""
import html

from aiogram import F, Router
from aiogram.types import CallbackQuery

router = Router()
B = None

FIELDS = {
    "nick": ("Как к тебе обращаться", "Напиши имя или прозвище, как мне к тебе обращаться (например: «Саша»).", 40),
    "age": ("Возраст", "Напиши свой возраст числом (например: 14). Это нужно, чтобы объяснять на понятном уровне.", 3),
    "hobby": ("Увлечения", "Чем увлекаешься? Перечисли через запятую (например: футбол, рисование, программирование).", 150),
    "about": ("О себе и цели", "Расскажи коротко о себе и целях (например: готовлюсь к ОГЭ по математике, хочу 5).", 300),
}


def setup(bot_module):
    global B
    B = bot_module
    B.TEXT_HOOKS.append(text_hook)
    B.SYSTEM_HOOKS.append(system_hook)


def system_hook(u) -> str:
    uid = u["id"]
    parts = []
    nick = B.pget(uid, "nick")
    if nick:
        parts.append(f"Обращайся к пользователю по имени «{nick}».")
    parts.append("Общайся на «вы»." if B.pget(uid, "tone", "ty") == "vy" else "Общайся на «ты».")
    age = B.pget(uid, "age")
    if age:
        parts.append(f"Пользователю {age} лет: подбирай уровень объяснений и примеры под этот возраст.")
    hobby = B.pget(uid, "hobby")
    if hobby:
        parts.append(f"Увлечения пользователя: {hobby}. Иногда, если уместно, бери примеры оттуда.")
    about = B.pget(uid, "about")
    if about:
        parts.append(f"О пользователе и его целях: {about}.")
    return " ".join(parts)


def view(u) -> tuple:
    uid = u["id"]
    g = lambda k: html.escape(str(B.pget(uid, k) or "не указано"))  # noqa: E731
    tone = "на «вы»" if B.pget(uid, "tone", "ty") == "vy" else "на «ты»"
    cls = B.pget(uid, "hw_cls")
    text = ("<b>Анкета</b>\nЧем полнее анкета, тем точнее ответы: бот учитывает имя, возраст, класс и интересы.\n\n"
            f"Обращение: <b>{g('nick')}</b>\nВозраст: <b>{g('age')}</b>\nКласс: <b>{cls or 'не указан'}</b>\n"
            f"Увлечения: <b>{g('hobby')}</b>\nО себе: <b>{g('about')}</b>\nОбщение: <b>{tone}</b>")
    rows = [[B.btn(FIELDS["nick"][0], "pf:nick"), B.btn(FIELDS["age"][0], "pf:age")],
            [B.btn(FIELDS["hobby"][0], "pf:hobby"), B.btn(FIELDS["about"][0], "pf:about")],
            [B.btn("Класс: " + (str(cls) if cls else "не указан"), "pf:cls"),
             B.btn("Перейти на «вы»" if tone.endswith("«ты»") else "Перейти на «ты»", "pf:tone")],
            [B.btn("Очистить анкету", "pf:clear"), B.btn("Кабинет", "m:prof")]]
    return text, B.InlineKeyboardMarkup(inline_keyboard=rows)


async def text_hook(message, uid, u, text) -> bool:
    mode = u["mode"]
    if not mode.startswith("pf:") or mode[3:] not in FIELDS:
        return False
    key = mode[3:]
    val = text.strip()[:FIELDS[key][2]]
    if key == "age":
        if not val.isdigit() or not 5 <= int(val) <= 99:
            await message.answer("Напиши возраст числом от 5 до 99.")
            return True
        val = int(val)
    B.pset(uid, **{key: val})
    B.set_mode(uid, "chat")
    await message.answer("Сохранено.", reply_markup=B.kb([B.btn("Анкета", "pf:home"), B.HOME]))
    return True


@router.callback_query(F.data.startswith("pf:"))
async def on_profile(cq: CallbackQuery):
    uid = cq.from_user.id
    u = B.get_user(uid, cq.from_user.full_name)
    act = cq.data[3:]
    await cq.answer()
    if act == "home":
        B.set_mode(uid, "chat")
        return await B.show(cq, view(u))
    if act in FIELDS:
        B.set_mode(uid, f"pf:{act}")
        return await cq.message.answer(f"<b>{FIELDS[act][0]}</b>\n{FIELDS[act][1]}", reply_markup=B.kb([B.btn("Отмена", "pf:home")]))
    if act == "cls":
        rows = [[B.btn(str(c), f"pf:setcls:{c}") for c in (5, 6, 7, 8)], [B.btn(str(c), f"pf:setcls:{c}") for c in (9, 10, 11)],
                [B.btn("Не школьник", "pf:setcls:0"), B.btn("Назад", "pf:home")]]
        return await cq.message.answer("<b>Выбери класс</b>", reply_markup=B.InlineKeyboardMarkup(inline_keyboard=rows))
    if act.startswith("setcls:"):
        c = int(act.split(":")[1])
        B.pset(uid, hw_cls=c)
        return await B.show(cq, view(B.get_user(uid)))
    if act == "tone":
        B.pset(uid, tone="ty" if B.pget(uid, "tone", "ty") == "vy" else "vy")
        return await B.show(cq, view(B.get_user(uid)))
    if act == "clear":
        B.pset(uid, nick=None, age=None, hobby=None, about=None, tone="ty")
        return await B.show(cq, view(B.get_user(uid)))
