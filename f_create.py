"""Раздел «Создание»: картинки (Hugging Face), презентации с темами и своими фото, документы, таблицы."""
import asyncio
import base64
import html
import io
import os
import random
from urllib.parse import quote

import aiohttp
from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

import helpers as H

router = Router()
B = None

HF_MODELS = [m.strip() for m in os.getenv(
    "HF_IMAGE_MODELS", "black-forest-labs/FLUX.1-schnell,stabilityai/stable-diffusion-xl-base-1.0").split(",") if m.strip()]
POLLINATIONS = os.getenv("IMAGE_URL", "https://image.pollinations.ai/prompt/{prompt}?width={w}&height={h}&nologo=true&seed={seed}")

RATIOS = {"1:1": (1024, 1024), "16:9": (1024, 576), "9:16": (576, 1024), "4:3": (1024, 768)}
STYLES = {
    "none": ("Без стиля", ""),
    "real": ("Реализм", "photorealistic, ultra detailed, natural light"),
    "anime": ("Аниме", "anime style, clean line art, vibrant colors"),
    "3d": ("3D", "3D render, soft studio lighting, glossy materials"),
    "art": ("Живопись", "digital painting, rich colors, detailed brush strokes"),
    "logo": ("Логотип", "minimalist vector logo, flat design, clean background"),
    "space": ("Космос", "purple cosmic neon, nebula, glowing stars, cinematic"),
}
PHOTOS: dict[int, list[bytes]] = {}   # фото пользователя для слайдов
MAX_PHOTOS = 6


def setup(bot_module):
    global B
    B = bot_module
    B.TEXT_HOOKS.append(text_hook)
    B.PHOTO_HOOKS.append(photo_hook)


# ====================== КАРТИНКИ ======================
async def _hf_image(prompt: str, w: int, h: int, errors: list) -> bytes | None:
    if not B.HF_TOKEN:
        errors.append("нет HF_TOKEN")
        return None
    try:
        from huggingface_hub import InferenceClient
    except ImportError:
        errors.append("нет пакета huggingface_hub")
        return None
    client = InferenceClient(provider="auto", api_key=B.HF_TOKEN, timeout=110)
    for model in HF_MODELS:
        try:
            def work():
                img = client.text_to_image(prompt, model=model, width=w, height=h)
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "JPEG", quality=92)
                return buf.getvalue()
            return await asyncio.wait_for(asyncio.to_thread(work), 120)
        except Exception as e:  # у каждой модели свои причины отказа — пробуем следующую
            B.log.warning("HF %s: %s", model, str(e)[:300])
            errors.append(f"{model.split('/')[-1]}: {str(e)[:80]}")
    return None


async def _pollinations(prompt: str, w: int, h: int, errors: list) -> bytes | None:
    try:
        url = POLLINATIONS.format(prompt=quote(prompt), w=w, h=h, seed=random.randint(1, 10**6))
        async with B.http.get(url, timeout=aiohttp.ClientTimeout(total=70)) as r:
            data = await r.read()
            if r.status == 200 and r.headers.get("content-type", "").startswith("image"):
                return data
            errors.append(f"pollinations {r.status}")
    except Exception as e:
        errors.append(f"pollinations: {str(e)[:60]}")
    return None


async def gen_image(prompt: str, ratio: str = "1:1") -> bytes:
    w, h = RATIOS.get(ratio, RATIOS["1:1"])
    errors: list = []
    data = await _hf_image(prompt, w, h, errors) or await _pollinations(prompt, w, h, errors)
    if data:
        return data
    B.log.warning("image failed: %s", errors)
    if not B.HF_TOKEN:
        raise B.LLMError("🎨 Для картинок нужен бесплатный ключ Hugging Face. Администратору: создай токен на "
                         "huggingface.co/settings/tokens и добавь в Render как HF_TOKEN.")
    raise B.LLMError("🎨 Сервис картинок не ответил (возможно, закончились бесплатные кредиты Hugging Face "
                     "или он перегружен). Попробуй позже.")


async def english_prompt(text: str, style_hint: str = "") -> str:
    try:
        out = await B.fast_chat([
            {"role": "system", "content": "Rewrite the user's idea as one vivid English prompt for an image "
                                          "generator, max 60 words. Output only the prompt."},
            {"role": "user", "content": text}], max_tokens=160, temperature=0.7)
    except B.LLMError:
        out = ""
    return ((out or text) + (", " + style_hint if style_hint else "")).strip()


def img_view(uid: int) -> tuple:
    ratio, style = B.pget(uid, "img_ratio", "1:1"), B.pget(uid, "img_style", "none")
    text = ("🎨 <b>Картинки</b>\nОпиши, что нарисовать, — пришлю изображение.\n"
            f"Формат: <b>{ratio}</b> · Стиль: <b>{STYLES[style][0]}</b>\n\n"
            "<i>Пример: «кот-космонавт на Луне». Кнопка «Ещё вариант» создаст другую версию.</i>")
    r1 = [B.btn(("✅ " if ratio == k else "🔮 ") + k, f"cr:ratio:{k}") for k in RATIOS]
    st = [B.btn(("✅ " if style == k else "💜 ") + v[0], f"cr:style:{k}") for k, v in STYLES.items()]
    return text, B.kb(r1, st[:3], st[3:6], st[6:], [B.HOME])


async def do_image(message, uid: int, text: str):
    if not B.take_quota(uid, "image"):
        return await message.answer(B.limit_text())
    style = STYLES[B.pget(uid, "img_style", "none")][1]
    async with B.ChatActionSender.upload_photo(bot=message.bot, chat_id=message.chat.id):
        prompt = await english_prompt(text, style)
        data = await gen_image(prompt, B.pget(uid, "img_ratio", "1:1"))
    await message.answer_photo(BufferedInputFile(data, "ai914.jpg"), caption="✨ Готово! Напиши ещё идею.",
                               reply_markup=B.kb([B.btn("🔁 Ещё вариант", "x:again"), B.btn("🎨 Формат/стиль", "cr:img")],
                                                 [B.HOME]))
    await B.after_answer(message, uid)


# ====================== ДОКУМЕНТЫ ======================
PPT_PROMPT = ('Ты дизайнер презентаций. Сделай презентацию по теме пользователя. Верни JSON: {{"title": "...", '
              '"subtitle": "...", "slides": [{{"title": "...", "bullets": ["..."], "layout": "text", "photo": null, '
              '"image_prompt": null}}]}}. 6–10 слайдов, по 3–5 коротких тезисов, содержательно, без воды. '
              'layout — один из: text, image_right, image_left, full_image. {photos}{ai}'
              'Язык — как у пользователя.')
DOC_PROMPTS = {
    "word": ('Напиши структурированный документ по теме пользователя. Верни JSON: {"title": "...", '
             '"sections": [{"heading": "...", "paragraphs": ["..."], "bullets": ["..."]}]}. '
             "4–7 разделов, содержательно. Язык — как у пользователя."),
    "xlsx": ('Создай таблицу по запросу пользователя. Верни JSON: {"title": "...", "sheets": [{"name": "...", '
             '"headers": ["..."], "rows": [["...", 1]]}]}. Числа — числами, до 40 строк, '
             "до 5 листов. Язык — как у пользователя."),
}
DOC_META = {"ppt": ("Презентация", "pptx"), "word": ("Документ", "docx"), "xlsx": ("Таблица", "xlsx")}


def doc_view(uid: int, kind: str) -> tuple:
    theme = B.pget(uid, "theme", "purple")
    names = {"ppt": "📊 Презентация", "word": "📄 Документ", "xlsx": "📈 Таблица"}
    text = (f"{names[kind]}\nВыбери тему оформления и напиши, о чём файл (можно добавить пожелания: объём, "
            f"для кого, стиль).\nТема: <b>{H.THEMES[theme][0]}</b>\n")
    rows = []
    th = [B.btn(("✅ " if theme == k else "") + v[0], f"cr:theme:{kind}:{k}") for k, v in H.THEMES.items()]
    rows += [th[i:i + 2] for i in range(0, 6, 2)]
    if kind == "ppt":
        n = len(PHOTOS.get(uid, []))
        ai = B.pget(uid, "ppt_ai", 0)
        text += (f"\n📷 Свои фото: <b>{n}</b> — просто пришли их сюда (до {MAX_PHOTOS}), я расставлю по слайдам "
                 "и подберу макет.\n" f"🖼 ИИ-иллюстрации: <b>{'вкл' if ai else 'выкл'}</b> (до 3 картинок, нужен HF_TOKEN)")
        rows.append([B.btn(("✅ " if ai else "💜 ") + "ИИ-иллюстрации", "cr:ai"),
                     B.btn("🗑 Убрать фото", "cr:nophoto")])
    rows.append([B.HOME])
    return text, B.InlineKeyboardMarkup(inline_keyboard=rows)


async def describe_photos(uid: int, photos: list[bytes]) -> list[str]:
    """Коротко описываем каждое фото, чтобы нейросеть поняла, к какому слайду оно подходит."""
    out = []
    for i, blob in enumerate(photos):
        try:
            out.append((await B.vision_text(uid, base64.b64encode(blob).decode(),
                                            "Опиши это фото одной короткой фразой (до 12 слов) по-русски.",
                                            max_tokens=60)).strip() or f"фото {i + 1}")
        except Exception:
            out.append(f"фото {i + 1}")
    return out


async def do_doc(message, uid: int, topic: str, kind: str):
    if not B.take_quota(uid, "doc"):
        return await message.answer(B.limit_text())
    u = B.get_user(uid)
    theme = B.pget(uid, "theme", "purple")
    label, ext = DOC_META[kind]
    photos = PHOTOS.get(uid, []) if kind == "ppt" else []
    async with B.ChatActionSender.upload_document(bot=message.bot, chat_id=message.chat.id):
        if kind == "ppt":
            ai = bool(B.pget(uid, "ppt_ai", 0)) and bool(B.HF_TOKEN)
            ph = ""
            if photos:
                caps = await describe_photos(uid, photos)
                ph = ("У пользователя есть фото (номера с 0): " + "; ".join(f"{i}: {c}" for i, c in enumerate(caps)) +
                      ". Назначь каждое фото подходящему слайду в поле photo (число) и выбери макет, "
                      "чтобы презентация выглядела аккуратно (чередуй image_right/image_left, для эффектного "
                      "кадра — full_image). Каждое фото используй не больше раза. ")
            system = PPT_PROMPT.format(photos=ph, ai=("Для 2–3 слайдов без фото добавь image_prompt — описание "
                                                      "иллюстрации по-английски и layout image_right/image_left. " if ai else ""))
        else:
            system = DOC_PROMPTS[kind]
        raw = await B.ask(u, [{"role": "system", "content": system}, {"role": "user", "content": topic}],
                          temperature=0.5, max_tokens=3500, json_mode=True)
        try:
            data = B.H.parse_json(raw)
            if kind == "ppt":
                if ai:
                    todo = [s for s in data.get("slides", []) if s.get("image_prompt")][:3]
                    imgs = await asyncio.gather(*(gen_image(str(s["image_prompt"]), "1:1") for s in todo),
                                                return_exceptions=True)
                    for s, im in zip(todo, imgs):
                        if isinstance(im, bytes):
                            s["image_bytes"] = im
                blob = await asyncio.to_thread(H.build_pptx, data, theme, photos)
            elif kind == "word":
                blob = await asyncio.to_thread(H.build_docx, data, theme)
            else:
                blob = await asyncio.to_thread(H.build_xlsx, data, theme)
        except B.LLMError:
            raise
        except Exception:
            B.log.exception("doc build")
            raise B.LLMError("😕 Не получилось собрать файл. Попробуй уточнить тему и повторить.")
    if kind == "ppt":
        PHOTOS.pop(uid, None)
    await message.answer_document(BufferedInputFile(blob, B.H.safe_name(data.get("title", "") or label, ext)),
                                  caption="✅ Готово! Напиши новую тему или вернись в меню.",
                                  reply_markup=B.kb([B.btn("🔁 Ещё вариант", "x:again"), B.HOME]))
    await B.after_answer(message, uid)


# ====================== ХУКИ ======================
async def text_hook(message, uid, u, text) -> bool:
    mode = u["mode"]
    if mode == "cr:img":
        await B.run_job(message, uid, lambda: do_image(message, uid, text), B.STATUS["img"])
        return True
    if mode.startswith("cr:") and mode[3:] in DOC_META:
        await B.run_job(message, uid, lambda: do_doc(message, uid, text, mode[3:]), B.STATUS["doc"])
        return True
    return False


async def photo_hook(message, uid, u) -> bool:
    if u["mode"] != "cr:ppt":
        return False
    lst = PHOTOS.setdefault(uid, [])
    if len(lst) >= MAX_PHOTOS:
        await message.answer(f"📷 Уже {MAX_PHOTOS} фото — это максимум. Напиши тему презентации.")
        return True
    buf = await message.bot.download(message.photo[-1])
    try:
        from PIL import Image
        im = Image.open(buf).convert("RGB")
        im.thumbnail((1600, 1600))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=88)
        lst.append(out.getvalue())
    except Exception:
        buf.seek(0)
        lst.append(buf.read())
    await message.answer(f"📷 Фото {len(lst)} добавлено. Пришли ещё или напиши тему презентации.")
    return True


# ====================== КНОПКИ ======================
@router.callback_query(F.data.startswith("cr:"))
async def on_create(cq: CallbackQuery):
    uid = cq.from_user.id
    B.get_user(uid, cq.from_user.full_name)
    parts = cq.data.split(":")
    act = parts[1]
    await cq.answer()
    if act == "img":
        B.set_mode(uid, "cr:img")
        return await B.show(cq, img_view(uid))
    if act in ("ppt", "word", "xlsx"):
        if act == "ppt" and B.get_user(uid)["mode"] != "cr:ppt":
            PHOTOS.pop(uid, None)  # новая презентация — старые фото не тащим
        B.set_mode(uid, f"cr:{act}")
        return await B.show(cq, doc_view(uid, act))
    if act == "ratio" and parts[2] in RATIOS:
        B.pset(uid, img_ratio=parts[2])
        return await B.show(cq, img_view(uid))
    if act == "style" and parts[2] in STYLES:
        B.pset(uid, img_style=parts[2])
        return await B.show(cq, img_view(uid))
    if act == "theme" and parts[3] in H.THEMES:
        B.pset(uid, theme=parts[3])
        return await B.show(cq, doc_view(uid, parts[2]))
    if act == "ai":
        B.pset(uid, ppt_ai=0 if B.pget(uid, "ppt_ai", 0) else 1)
        return await B.show(cq, doc_view(uid, "ppt"))
    if act == "nophoto":
        PHOTOS.pop(uid, None)
        return await B.show(cq, doc_view(uid, "ppt"))
