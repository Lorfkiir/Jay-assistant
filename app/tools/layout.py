"""Раскладка окон по экрану: чистая геометрия без Windows, чтобы её можно было проверить тестами."""

NAMES = ("auto", "halves", "thirds", "quad", "wide_left", "wide_right", "rows", "full", "left", "right", "top",
         "bottom", "center")


def _split(total, parts):
    """Делит длину на части без щелей и потерь пикселей."""
    edges = [round(total * i / parts) for i in range(parts + 1)]
    return [(edges[i], edges[i + 1] - edges[i]) for i in range(parts)]


def cells(layout: str, area, count: int) -> list:
    """area = (left, top, right, bottom). Возвращает список прямоугольников (x, y, w, h) по порядку слева направо, сверху вниз."""
    left, top, right, bottom = area
    W, H = right - left, bottom - top
    layout = (layout or "auto").lower()
    if layout == "auto":
        layout = {1: "full", 2: "halves", 3: "thirds"}.get(count, "quad")
    if layout == "full":
        grid = [(0, 0, W, H)]
    elif layout == "halves":
        grid = [(x, 0, w, H) for x, w in _split(W, 2)]
    elif layout == "thirds":
        grid = [(x, 0, w, H) for x, w in _split(W, 3)]
    elif layout == "rows":
        grid = [(0, y, W, h) for y, h in _split(H, 2)]
    elif layout == "quad":
        cols, rows = _split(W, 2), _split(H, 2)
        grid = [(x, y, w, h) for y, h in rows for x, w in cols]
    elif layout == "wide_left":
        a = round(W * 2 / 3)
        grid = [(0, 0, a, H), (a, 0, W - a, H)]
    elif layout == "wide_right":
        a = round(W / 3)
        grid = [(0, 0, a, H), (a, 0, W - a, H)]
    elif layout == "left":
        grid = [(0, 0, round(W / 2), H)]
    elif layout == "right":
        grid = [(round(W / 2), 0, W - round(W / 2), H)]
    elif layout == "top":
        grid = [(0, 0, W, round(H / 2))]
    elif layout == "bottom":
        grid = [(0, round(H / 2), W, H - round(H / 2))]
    elif layout == "center":
        w, h = round(W * 0.7), round(H * 0.8)
        grid = [((W - w) // 2, (H - h) // 2, w, h)]
    else:
        raise ValueError(f"неизвестная раскладка «{layout}»: {', '.join(NAMES)}")
    return [(left + x, top + y, w, h) for x, y, w, h in grid]
