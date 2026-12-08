"""Вспомогательные функции AI 914 (без зависимости от aiogram): текст, файлы, pptx/docx."""
import html
import io
import json
import re


# ---------- текст ----------

def strip_think(text: str) -> str:
    """Убирает «рассуждения» <think>...</think> у reasoning-моделей."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"<think>.*", "", text, flags=re.S)
    return text.strip()


def md_to_html(text: str) -> str:
    """Простой Markdown от нейросети -> HTML, который понимает Telegram."""
    stash: list[str] = []

    def keep(s: str) -> str:
        stash.append(s)
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(
        r"```[^\n`]*\n?(.*?)```",
        lambda m: keep(f"<pre>{html.escape(m.group(1).strip(chr(10)))}</pre>"),
        text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = html.escape(text, quote=False)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", text, flags=re.M)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"^(\s*)[-*]\s+", r"\1• ", text, flags=re.M)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', text)
    return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)


def split_text(text: str, limit: int = 3800) -> list[str]:
    """Режет длинный ответ на части для Telegram (лимит 4096 символов)."""
    parts, cur = [], ""
    for para in text.split("\n\n"):
        while len(para) > limit:
            cut = para.rfind("\n", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(para[:cut])
            para = para[cut:].lstrip("\n")
        if len(cur) + len(para) + 2 > limit and cur:
            parts.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        parts.append(cur)
    return parts or [""]


def parse_json(raw: str) -> dict:
    try:
        return json.loads(raw)
    except Exception:
        a, b = raw.find("{"), raw.rfind("}")
        if a != -1 and b > a:
            return json.loads(raw[a:b + 1])
        raise


def safe_name(title: str, ext: str) -> str:
    base = re.sub(r"[^\w\- ]", "", title or "").strip()[:40] or "document"
    return f"{base}.{ext}"


# ---------- файлы ----------

TEXT_EXT = {"txt", "md", "csv", "tsv", "json", "xml", "html", "log", "py", "js", "ts", "java", "c", "cpp", "sql", "yaml", "yml"}


def extract_text(name: str, data: bytes) -> str:
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext == "pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:80]).strip()
    if ext == "docx":
        from docx import Document
        d = Document(io.BytesIO(data))
        out = [p.text for p in d.paragraphs if p.text.strip()]
        for t in d.tables:
            for row in t.rows:
                out.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(out).strip()
    if ext in ("xlsx", "xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets[:5]:
            out.append(f"[Лист: {ws.title}]")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 300:
                    break
                cells = [str(c) for c in row if c is not None]
                if cells:
                    out.append(" | ".join(cells))
        return "\n".join(out).strip()
    if ext == "pptx":
        from pptx import Presentation
        prs = Presentation(io.BytesIO(data))
        out = []
        for i, s in enumerate(prs.slides, 1):
            out.append(f"[Слайд {i}]")
            for sh in s.shapes:
                if sh.has_text_frame and sh.text_frame.text.strip():
                    out.append(sh.text_frame.text.strip())
        return "\n".join(out).strip()
    if ext in TEXT_EXT or not ext:
        return data.decode("utf-8", errors="replace").strip()
    raise ValueError("unsupported")


def pick_context(text: str, question: str, limit: int) -> str:
    """Если файл длинный — выбирает самые подходящие под вопрос куски."""
    if len(text) <= limit:
        return text
    size = 2500
    chunks = [text[i:i + size] for i in range(0, len(text), size)]
    n = max(1, limit // size)
    if question.strip():
        words = {w[:5] for w in re.findall(r"\w{4,}", question.lower())}
        scored = sorted(
            range(len(chunks)),
            key=lambda i: (-sum(1 for w in words if w in chunks[i].lower()), i))
        chosen = sorted({0, *scored[:n - 1]})
    else:  # без вопроса — равномерная выборка (начало, середина, конец)
        step = max(1, len(chunks) // n)
        chosen = sorted({*range(0, len(chunks), step)} | {len(chunks) - 1})[:n]
    return "\n…\n".join(chunks[i] for i in chosen)[:limit + size]


# ---------- презентации и документы ----------

THEMES = {  # ключ: (название, фон, текст, акцент, цвет карточек)
    "classic": ("Классика (белая, синий акцент)", "FFFFFF", "1F2937", "1F4E8C", "EAF0F8"),
    "slate": ("Деловая (графит)", "1E2430", "EEF1F5", "5B9BD5", "2B3342"),
    "mono": ("Минимализм (чёрно-белая)", "FFFFFF", "111111", "000000", "EFEFEF"),
    "ocean": ("Океан (бирюзовая)", "062C33", "E6FAFC", "2EC4D6", "0C4350"),
    "green": ("Зелёная", "0C2A1E", "E9FFF3", "4ADE80", "14412F"),
    "blue": ("Синяя", "0B1F3A", "EAF2FF", "5AA9FF", "13315C"),
    "sunset": ("Закат (оранжевая)", "2B1408", "FFF1E6", "FB923C", "45230F"),
    "red": ("Красная", "2A0C10", "FFEDEE", "F87171", "451419"),
    "gold": ("Чёрно-золотая", "0B0B0B", "F5F0E1", "D4AF37", "1C1A14"),
    "light": ("Светлая (фиолетовый акцент)", "FFFFFF", "1F2937", "6D28D9", "EEF0F6"),
    "purple": ("Тёмно-фиолетовая", "140A2E", "F3EEFF", "A78BFA", "241545"),
}
DEFAULT_THEME = "classic"


def bgdark(theme: str) -> bool:
    bg = THEMES.get(theme, THEMES[DEFAULT_THEME])[1]
    return sum(int(bg[i:i + 2], 16) for i in (0, 2, 4)) < 384


def _rgb(h: str):
    from pptx.dml.color import RGBColor
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _cover_16x9(photo: bytes) -> bytes | None:
    """Обрезка и сжатие фото под формат слайда 16:9."""
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(photo))).convert("RGB")
        im = ImageOps.fit(im, (1600, 900), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return out.getvalue()
    except Exception:
        return None


def _fit_image(photo: bytes, box_w: float, box_h: float):
    """Размер картинки (в дюймах) так, чтобы она влезла в рамку с сохранением пропорций."""
    from PIL import Image
    w, h = Image.open(io.BytesIO(photo)).size
    k = min(box_w / w, box_h / h)
    return w * k, h * k


def build_pptx(data: dict, theme: str = DEFAULT_THEME, photos: list | None = None,
               bg_photo: bytes | None = None) -> bytes:
    """data: {title, subtitle, slides:[{title, bullets, layout, photo, image}]}.
    layout: text | image_right | image_left | full_image. photo — номер фото пользователя (с 0)
    или image — картинка, созданная ИИ (bytes в словаре slide['image_bytes'])."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    _, bg, fg, ac, card = THEMES.get(theme, THEMES[DEFAULT_THEME])
    BG, FG, AC, CARD = _rgb(bg), _rgb(fg), _rgb(ac), _rgb(card)
    photos = photos or []
    bg_blob = _cover_16x9(bg_photo) if bg_photo else None
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    page = [0]

    def new_slide():
        s = prs.slides.add_slide(blank)
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = BG
        page[0] += 1
        if bg_blob:   # своё фото на фон + полупрозрачная подложка цвета темы, чтобы текст читался
            s.shapes.add_picture(io.BytesIO(bg_blob), 0, 0, prs.slide_width, prs.slide_height)
            veil = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
            veil.fill.solid()
            veil.fill.fore_color.rgb = BG
            veil.line.fill.background()
            from lxml import etree
            from pptx.oxml.ns import qn
            clr = veil._element.spPr.find(qn("a:solidFill"))[0]
            etree.SubElement(clr, qn("a:alpha")).set("val", "62000")
        return s

    def rect(s, x, y, w, h, color):
        r = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        r.fill.solid()
        r.fill.fore_color.rgb = color
        r.line.fill.background()
        return r

    def text(s, x, y, w, h, lines, size, color, bold=False, gap=0):
        tf = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
        tf.word_wrap = True
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            r = p.add_run()
            r.text = line
            r.font.size, r.font.bold = Pt(size), bold
            r.font.color.rgb = color
            if gap:
                p.space_after = Pt(gap)

    def picture(s, blob, x, y, w, h):
        pw, ph = _fit_image(blob, w, h)
        s.shapes.add_picture(io.BytesIO(blob), Inches(x + (w - pw) / 2), Inches(y + (h - ph) / 2),
                             Inches(pw), Inches(ph))

    title = str(data.get("title") or "Презентация")
    s = new_slide()
    rect(s, 0.8, 2.6, 0.12, 1.9, AC)
    text(s, 1.2, 2.4, 11, 2.2, [title], 44, FG, bold=True)
    text(s, 1.2, 4.7, 11, 0.8, [str(data.get("subtitle") or "AI 914")], 22, AC)

    for sl in (data.get("slides") or [])[:20]:
        blob = sl.get("image_bytes")
        pi = sl.get("photo")
        if blob is None and isinstance(pi, int) and 0 <= pi < len(photos):
            blob = photos[pi]
        layout = sl.get("layout") if blob else "text"
        s = new_slide()
        head = str(sl.get("title", ""))
        bullets = [str(b) for b in (sl.get("bullets") or [])][:7]
        try:
            if layout == "full_image":
                picture(s, blob, 0, 0, 13.333, 7.5)
                rect(s, 0, 5.6, 13.333, 1.9, CARD)
                text(s, 0.8, 5.75, 11.8, 1.6, [head] + bullets[:2], 28, FG, bold=True)
                continue
            rect(s, 0.8, 0.55, 0.1, 0.8, AC)
            if layout in ("image_right", "image_left"):
                tx, ix = (0.8, 7.6) if layout == "image_right" else (6.4, 0.8)
                rect(s, ix - 0.15, 1.7, 5.2, 5.3, CARD)
                picture(s, blob, ix, 1.85, 4.9, 5.0)
                text(s, 1.1 if layout == "image_right" else 6.7, 0.45, 5.6, 1.2, [head], 30, AC, bold=True)
                size = 22 if sum(map(len, bullets)) < 320 else 18
                text(s, tx, 1.8, 6.0, 5.2, [f"•  {b}" for b in bullets], size, FG, gap=10)
                continue
        except Exception:  # битая картинка не должна ломать презентацию
            s = new_slide()
            rect(s, 0.8, 0.55, 0.1, 0.8, AC)
        text(s, 1.1, 0.45, 11.4, 1.1, [head], 34, AC, bold=True)
        size = 24 if sum(map(len, bullets)) < 450 else 20
        text(s, 1.1, 1.8, 11.4, 5.2, [f"•  {b}" for b in bullets], size, FG, gap=12)
        text(s, 12.2, 6.95, 0.9, 0.4, [str(page[0])], 12, AC)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def build_docx(data: dict, theme: str = DEFAULT_THEME) -> bytes:
    from docx import Document
    from docx.shared import RGBColor

    _, _, _, ac, _ = THEMES.get(theme, THEMES[DEFAULT_THEME])
    accent = RGBColor(int(ac[0:2], 16), int(ac[2:4], 16), int(ac[4:6], 16))
    if bgdark(theme) is False and theme in ("mono",):
        accent = RGBColor(0, 0, 0)
    d = Document()

    def heading(text, level):
        h = d.add_heading(text, level)
        for r in h.runs:
            r.font.color.rgb = accent

    heading(str(data.get("title") or "Документ"), 0)
    for sec in data.get("sections") or []:
        if sec.get("heading"):
            heading(str(sec["heading"]), 1)
        for para in sec.get("paragraphs") or []:
            d.add_paragraph(str(para))
        for b in sec.get("bullets") or []:
            d.add_paragraph(str(b), style="List Bullet")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def build_xlsx(data: dict, theme: str = DEFAULT_THEME) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    _, bg, fg, ac, _ = THEMES.get(theme, THEMES[DEFAULT_THEME])
    head_fill = ac
    head_font = "FFFFFF" if theme in ("classic", "mono", "light", "slate", "purple", "red") else "111111"
    wb, first = Workbook(), True
    for sh in (data.get("sheets") or [])[:5]:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = re.sub(r"[\[\]*?/\\:]", "", str(sh.get("name") or "Лист"))[:30] or "Лист"
        headers = [str(h) for h in sh.get("headers") or []]
        if headers:
            ws.append(headers)
            for c in ws[1]:
                c.font = Font(bold=True, color=head_font)
                c.fill = PatternFill("solid", fgColor=head_fill)
                c.alignment = Alignment(horizontal="center", vertical="center")
            ws.freeze_panes = "A2"
        for row in (sh.get("rows") or [])[:500]:
            ws.append([c if isinstance(c, (int, float)) else str(c) for c in row])
        for i, col in enumerate(ws.columns, 1):
            width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 50)
    if first:
        wb.active.append(["Нет данных"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def docx_from_text(title: str, text: str) -> bytes:
    """Ответ нейросети (простой Markdown) -> Word-документ."""
    from docx import Document

    d = Document()
    d.add_heading(title or "Документ", 0)
    for block in re.split(r"\n\s*\n", text.strip()):
        for line in block.splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^#{1,6}\s*(.+)$", line)
            if m:
                d.add_heading(m.group(1).replace("**", ""), 1)
            elif re.match(r"^[-*•]\s+", line):
                d.add_paragraph(re.sub(r"^[-*•]\s+", "", line).replace("**", ""), style="List Bullet")
            else:
                d.add_paragraph(line.replace("**", ""))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
