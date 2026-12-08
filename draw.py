"""Рисование чертежей (геометрия, физика) по описанию от нейросети. Строгий стиль: белый фон, чёрные линии."""
import io
import math

FONT_PATHS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "DejaVuSans.ttf", "arial.ttf")


def _font(size: int):
    from PIL import ImageFont
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pt(spec_pts: dict, ref):
    """Точка по имени или по координатам [x, y]."""
    if isinstance(ref, str):
        return spec_pts.get(ref)
    if isinstance(ref, (list, tuple)) and len(ref) == 2 and all(_num(c) for c in ref):
        return (float(ref[0]), float(ref[1]))
    return None


def render_figure(spec: dict, size: int = 900) -> bytes | None:
    """spec: points{A:[x,y]}, segments[[A,B]], dashed[[A,B]], circles[{center, r|through}],
    right_angles[[A,B,C]] (вершина — средняя), angles[[A,B,C]], equal[[ "AB","DE" ]], labels[{at,text}]."""
    from PIL import Image, ImageDraw

    raw = spec.get("points") or {}
    pts = {str(k): (float(v[0]), float(v[1])) for k, v in raw.items()
           if isinstance(v, (list, tuple)) and len(v) == 2 and _num(v[0]) and _num(v[1])}
    if len(pts) < 2:
        return None
    circles = []
    for c in spec.get("circles") or []:
        center = _pt(pts, c.get("center"))
        if not center:
            continue
        r = c.get("r")
        if not _num(r) and c.get("through") in pts:
            r = math.dist(center, pts[c["through"]])
        if _num(r) and r > 0:
            circles.append((center, float(r)))

    xs = [p[0] for p in pts.values()] + [c[0][0] + d * c[1] for c in circles for d in (-1, 1)]
    ys = [p[1] for p in pts.values()] + [c[0][1] + d * c[1] for c in circles for d in (-1, 1)]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    dx_, dy_ = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
    W, margin = size, size * 0.12
    H = int(min(size, max(size * 0.5, (W - 2 * margin) * dy_ / dx_ + 2 * margin)))
    k = min((W - 2 * margin) / dx_, (H - 2 * margin) / dy_)
    ox = (W - dx_ * k) / 2
    oy = (H - dy_ * k) / 2

    def px(p):  # математические координаты (y вверх) -> пиксели
        return (ox + (p[0] - x0) * k, H - (oy + (p[1] - y0) * k))

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f, fs = _font(30), _font(24)
    ink, w = (20, 20, 20), 3

    for (c, r) in circles:
        cx, cy = px(c)
        d.ellipse((cx - r * k, cy - r * k, cx + r * k, cy + r * k), outline=ink, width=w)

    def line(a, b, dashed=False):
        p, q = px(pts[a]), px(pts[b])
        if not dashed:
            d.line([p, q], fill=ink, width=w)
            return
        n = max(int(math.dist(p, q) / 14), 1)
        for i in range(n):
            if i % 2 == 0:
                d.line([(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n),
                        (p[0] + (q[0] - p[0]) * (i + 1) / n, p[1] + (q[1] - p[1]) * (i + 1) / n)], fill=ink, width=w)

    for key, dashed in (("segments", False), ("dashed", True)):
        for seg in spec.get(key) or []:
            if isinstance(seg, (list, tuple)) and len(seg) == 2 and seg[0] in pts and seg[1] in pts:
                line(seg[0], seg[1], dashed)

    def vec_angle(v, a):   # угол луча в пикселях (ось y вниз)
        pa, pv = px(pts[a]), px(pts[v])
        return math.degrees(math.atan2(pa[1] - pv[1], pa[0] - pv[0]))

    for tri in spec.get("right_angles") or []:
        if isinstance(tri, (list, tuple)) and len(tri) == 3 and all(t in pts for t in tri):
            a, v, c = tri
            pv, pa, pc = px(pts[v]), px(pts[a]), px(pts[c])
            ua = ((pa[0] - pv[0]), (pa[1] - pv[1]))
            uc = ((pc[0] - pv[0]), (pc[1] - pv[1]))
            la, lc = math.hypot(*ua) or 1, math.hypot(*uc) or 1
            s = 26
            ua, uc = (ua[0] / la * s, ua[1] / la * s), (uc[0] / lc * s, uc[1] / lc * s)
            q1 = (pv[0] + ua[0], pv[1] + ua[1])
            q2 = (pv[0] + ua[0] + uc[0], pv[1] + ua[1] + uc[1])
            q3 = (pv[0] + uc[0], pv[1] + uc[1])
            d.line([q1, q2, q3], fill=ink, width=2)

    for tri in spec.get("angles") or []:
        if isinstance(tri, (list, tuple)) and len(tri) == 3 and all(t in pts for t in tri):
            a, v, c = tri
            pv = px(pts[v])
            a1, a2 = vec_angle(v, a), vec_angle(v, c)
            diff = (a2 - a1) % 360
            if diff > 180:
                a1, a2 = a2, a1
                diff = 360 - diff
            r = 36
            d.arc((pv[0] - r, pv[1] - r, pv[0] + r, pv[1] + r), a1, a1 + diff, fill=ink, width=2)

    for gi, group in enumerate(spec.get("equal") or [], 1):   # равные отрезки — одинаковое число черточек
        for name in group if isinstance(group, (list, tuple)) else []:
            if isinstance(name, str) and len(name) == 2 and name[0] in pts and name[1] in pts:
                p, q = px(pts[name[0]]), px(pts[name[1]])
                m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                ang = math.atan2(q[1] - p[1], q[0] - p[0]) + math.pi / 2
                for t in range(gi):
                    off = (t - (gi - 1) / 2) * 8
                    mx, my = m[0] + math.cos(ang - math.pi / 2) * off, m[1] + math.sin(ang - math.pi / 2) * off
                    d.line([(mx - math.cos(ang) * 9, my - math.sin(ang) * 9),
                            (mx + math.cos(ang) * 9, my + math.sin(ang) * 9)], fill=ink, width=3)

    cx_all = sum(px(p)[0] for p in pts.values()) / len(pts)
    cy_all = sum(px(p)[1] for p in pts.values()) / len(pts)
    for name, p in pts.items():
        x, y = px(p)
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ink)
        dx, dy = x - cx_all, y - cy_all    # подпись смещаем наружу от центра фигуры
        n = math.hypot(dx, dy) or 1
        d.text((x + dx / n * 24 - 9, y + dy / n * 24 - 16), name, fill=ink, font=f)

    for lab in spec.get("labels") or []:
        p = _pt(pts, lab.get("at"))
        if p and lab.get("text"):
            x, y = px(p)
            d.text((x + 12, y - 40), str(lab["text"])[:20], fill=ink, font=fs)

    d.rectangle((0, 0, W - 1, H - 1), outline=(200, 200, 200), width=2)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ====================== ГРАФИКИ ФУНКЦИЙ ======================
import ast
import operator

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod}
_FN = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "sqrt": math.sqrt, "log": math.log10, "ln": math.log,
       "abs": abs, "exp": math.exp, "asin": math.asin, "acos": math.acos, "atan": math.atan}


def _compile(expr: str):
    """Безопасно превращает формулу с переменной x в функцию (только числа, x, + - * / ^, sin cos и т. п.)."""
    tree = ast.parse(expr.replace("^", "**").replace("−", "-").replace(",", ".").strip(), mode="eval").body

    def ev(n, x):
        if isinstance(n, ast.Constant) and _num(n.value):
            return n.value
        if isinstance(n, ast.Name):
            if n.id == "x":
                return x
            if n.id == "pi":
                return math.pi
            if n.id == "e":
                return math.e
            raise ValueError(n.id)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            b = ev(n.right, x)
            if isinstance(n.op, ast.Pow) and abs(b) > 50:
                raise ValueError("pow")
            return _BIN[type(n.op)](ev(n.left, x), b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand, x)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FN and len(n.args) == 1:
            return _FN[n.func.id](ev(n.args[0], x))
        raise ValueError("expr")

    return lambda x: ev(tree, x)


def _nice_step(span: float) -> float:
    raw = span / 8
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def render_graph(spec: dict, W: int = 1000, H: int = 800) -> bytes | None:
    from PIL import Image, ImageDraw

    funcs = []
    for fdef in (spec.get("functions") or [])[:4]:
        try:
            funcs.append((_compile(str(fdef.get("expr", ""))), str(fdef.get("label") or fdef.get("expr"))))
        except Exception:
            continue
    if not funcs:
        return None
    xr = spec.get("x_range") or [-10, 10]
    xmin, xmax = (float(xr[0]), float(xr[1])) if len(xr) == 2 and _num(xr[0]) and _num(xr[1]) and xr[0] < xr[1] else (-10, 10)
    samples = []
    for f, _ in funcs:
        pts = []
        for i in range(801):
            x = xmin + (xmax - xmin) * i / 800
            try:
                y = f(x)
                pts.append((x, y if _num(y) and abs(y) < 1e6 else None))
            except Exception:
                pts.append((x, None))
        samples.append(pts)
    marked = [m for m in (spec.get("marked") or []) if _num(m.get("x")) and _num(m.get("y"))]
    ys = sorted(y for pts in samples for _, y in pts if y is not None) + [m["y"] for m in marked]
    if not ys:
        return None
    lo, hi = ys[int(len(ys) * 0.02)], ys[int(len(ys) * 0.98) - 1 if len(ys) > 50 else -1]
    ymin_s, ymax_s = spec.get("y_range") or (None, None)
    ymin = float(ymin_s) if _num(ymin_s) else min(lo, 0)
    ymax = float(ymax_s) if _num(ymax_s) else max(hi, 0)
    if ymax - ymin < 1e-6:
        ymin, ymax = ymin - 1, ymax + 1
    pad = (ymax - ymin) * 0.08
    ymin, ymax = ymin - pad, ymax + pad
    L, R, T, Bt = 70, 30, 30, 60
    px = lambda x: L + (x - xmin) / (xmax - xmin) * (W - L - R)          # noqa: E731
    py = lambda y: H - Bt - (y - ymin) / (ymax - ymin) * (H - T - Bt)    # noqa: E731

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f = _font(22)
    for lim, step, vertical in ((xmax - xmin, _nice_step(xmax - xmin), True), (ymax - ymin, _nice_step(ymax - ymin), False)):
        start = math.ceil((xmin if vertical else ymin) / step) * step
        v = start
        while v <= (xmax if vertical else ymax) + 1e-9:
            pos = px(v) if vertical else py(v)
            d.line([(pos, T), (pos, H - Bt)] if vertical else [(L, pos), (W - R, pos)], fill=(225, 225, 225), width=1)
            label = f"{v:.4g}"
            if abs(v) > 1e-9:
                d.text((pos - 10, H - Bt + 8) if vertical else (L - 10 - 11 * len(label), pos - 12), label, fill=(80, 80, 80), font=f)
            v += step
    ax = px(0) if xmin <= 0 <= xmax else L
    ay = py(0) if ymin <= 0 <= ymax else H - Bt
    d.line([(L, ay), (W - R, ay)], fill=(0, 0, 0), width=3)
    d.line([(ax, T), (ax, H - Bt)], fill=(0, 0, 0), width=3)
    d.text((W - R - 20, ay + 6), "x", fill=(0, 0, 0), font=f)
    d.text((ax + 8, T), "y", fill=(0, 0, 0), font=f)
    colors = [(20, 20, 20), (30, 70, 160), (170, 40, 40), (30, 120, 60)]
    for (pts, (_, label)), col in zip(zip(samples, funcs), colors):
        seg = []
        for x, y in pts + [(0, None)]:
            if y is not None and ymin - (ymax - ymin) <= y <= ymax + (ymax - ymin):
                seg.append((px(x), py(y)))
            else:
                if len(seg) > 1:
                    d.line(seg, fill=col, width=4)
                seg = []
    for i, (_, label) in enumerate(funcs):
        d.text((L + 12, T + 6 + i * 28), label[:40], fill=colors[i], font=f)
    for m in marked:
        x, y = px(m["x"]), py(m["y"])
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(170, 40, 40))
        if m.get("label"):
            d.text((x + 10, y - 28), str(m["label"])[:20], fill=(170, 40, 40), font=f)
    d.rectangle((0, 0, W - 1, H - 1), outline=(200, 200, 200), width=2)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render(spec: dict) -> bytes | None:
    """Чертёж или график — по полю type."""
    if spec.get("type") == "graph" or spec.get("functions"):
        return render_graph(spec)
    return render_figure(spec)
