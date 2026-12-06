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

def build_pptx(data: dict) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    BG, FG, AC = RGBColor(0x14, 0x0A, 0x2E), RGBColor(0xF3, 0xEE, 0xFF), RGBColor(0xA7, 0x8B, 0xFA)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def new_slide():
        s = prs.slides.add_slide(blank)
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = BG
        return s

    def bar(s, x, y, w, h):
        r = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        r.fill.solid()
        r.fill.fore_color.rgb = AC
        r.line.fill.background()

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

    title = str(data.get("title") or "Презентация")
    s = new_slide()
    bar(s, 0.8, 2.6, 0.12, 1.9)
    text(s, 1.2, 2.4, 11, 2.2, [title], 44, FG, bold=True)
    text(s, 1.2, 4.7, 11, 0.8, [str(data.get("subtitle") or "AI 914")], 22, AC)

    for sl in (data.get("slides") or [])[:20]:
        s = new_slide()
        bar(s, 0.8, 0.55, 0.1, 0.8)
        text(s, 1.1, 0.45, 11.4, 1.1, [str(sl.get("title", ""))], 34, AC, bold=True)
        bullets = [str(b) for b in (sl.get("bullets") or [])][:7]
        size = 24 if sum(map(len, bullets)) < 450 else 20
        text(s, 1.1, 1.8, 11.4, 5.2, [f"•  {b}" for b in bullets], size, FG, gap=12)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def build_docx(data: dict) -> bytes:
    from docx import Document

    d = Document()
    d.add_heading(str(data.get("title") or "Документ"), 0)
    for sec in data.get("sections") or []:
        if sec.get("heading"):
            d.add_heading(str(sec["heading"]), 1)
        for para in sec.get("paragraphs") or []:
            d.add_paragraph(str(para))
        for b in sec.get("bullets") or []:
            d.add_paragraph(str(b), style="List Bullet")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def build_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb, first = Workbook(), True
    for sh in (data.get("sheets") or [])[:5]:
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = re.sub(r"[\[\]*?/\\:]", "", str(sh.get("name") or "Лист"))[:30] or "Лист"
        headers = [str(h) for h in sh.get("headers") or []]
        if headers:
            ws.append(headers)
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="6D28D9")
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
