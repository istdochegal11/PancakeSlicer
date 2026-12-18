import json
import math
import re
from pathlib import Path

import numpy as np

PAPER = {"a4": (210.0, 297.0), "a5": (148.0, 210.0), "a3": (297.0, 420.0), "letter": (215.9, 279.4)}
COLORS = [(230, 57, 70), (29, 120, 220), (40, 170, 90), (240, 160, 20), (150, 60, 200)]


def _load(path):
    from PIL import Image, ImageOps

    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def _font(size):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _out(src, out, suffix, ext=".png"):
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        return out
    folder = Path("renders")
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / f"{Path(src).stem}_{suffix}{ext}")


def _coord(text, total):
    text = text.strip()
    if text.endswith("%"):
        return float(text[:-1]) / 100.0 * total
    return float(text)


def _point(text, w, h):
    parts = [p for p in re.split(r"[,\s]+", text.strip()) if p]
    return _coord(parts[0], w), _coord(parts[1], h)


def _labelled(text):
    if ":" in text:
        geo, label = text.split(":", 1)
        return geo, label
    return text, ""


def _numbers(text, n, w, h):
    parts = [p for p in re.split(r"[,\s]+", text.strip()) if p]
    if len(parts) != n:
        raise ValueError(f"expected {n} numbers, got {text!r}")
    return [_coord(p, w if i % 2 == 0 else h) for i, p in enumerate(parts)]


def info(path):
    from PIL import Image

    img = Image.open(path)
    out = {"file": str(path), "width_px": img.width, "height_px": img.height, "mode": img.mode, "format": img.format}
    dpi = img.info.get("dpi")
    if dpi:
        out["dpi"] = [round(float(d), 2) for d in dpi]
    try:
        exif = img.getexif()
        tags = {271: "make", 272: "model", 274: "orientation", 306: "datetime"}
        for k, name in tags.items():
            if exif.get(k) is not None:
                out[name] = str(exif.get(k))
        sub = exif.get_ifd(0x8769)
        if sub.get(37386):
            out["focal_length_mm"] = float(sub.get(37386))
        if sub.get(41989):
            out["focal_length_35mm"] = int(sub.get(41989))
    except Exception:
        pass
    return out


def grid(path, out=None, step=0):
    from PIL import ImageDraw

    img = _load(path)
    w, h = img.size
    if not step:
        raw = max(w, h) / 12
        mag = 10 ** math.floor(math.log10(raw))
        step = int(min((m * mag for m in (1, 2, 5, 10)), key=lambda s: abs(s - raw)))
    pad = max(28, int(max(w, h) / 40))
    from PIL import Image

    canvas = Image.new("RGB", (w + pad, h + pad), (255, 255, 255))
    canvas.paste(img, (pad, pad))
    draw = ImageDraw.Draw(canvas, "RGBA")
    font = _font(max(11, pad // 2))
    for x in range(0, w + 1, step):
        draw.line([(pad + x, pad), (pad + x, pad + h)], fill=(255, 0, 80, 110), width=1)
        draw.text((pad + x + 2, 2), str(x), fill=(200, 0, 60), font=font)
    for y in range(0, h + 1, step):
        draw.line([(pad, pad + y), (pad + w, pad + y)], fill=(255, 0, 80, 110), width=1)
        draw.text((2, pad + y + 2), str(y), fill=(200, 0, 60), font=font)
    target = _out(path, out, "grid")
    canvas.save(target)
    return target, step


def crop(path, box, out=None, scale=1.0):
    img = _load(path)
    w, h = img.size
    x0, y0, x1, y1 = _numbers(box, 4, w, h)
    x0, x1 = sorted((max(0, x0), min(w, x1)))
    y0, y1 = sorted((max(0, y0), min(h, y1)))
    part = img.crop((int(x0), int(y0), int(math.ceil(x1)), int(math.ceil(y1))))
    if scale and scale != 1:
        from PIL import Image

        part = part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), Image.LANCZOS)
    target = _out(path, out, "crop")
    part.save(target)
    return target, (int(x0), int(y0), int(x1), int(y1))


def annotate(path, out=None, points=(), lines=(), boxes=(), texts=(), mm_per_px=None):
    from PIL import ImageDraw

    img = _load(path)
    w, h = img.size
    draw = ImageDraw.Draw(img)
    lw = max(2, int(max(w, h) / 400))
    font = _font(max(12, int(max(w, h) / 60)))
    results = []
    for i, spec in enumerate(points):
        geo, label = _labelled(spec)
        x, y = _point(geo, w, h)
        c = COLORS[i % len(COLORS)]
        r = lw * 3
        draw.ellipse([x - r, y - r, x + r, y + r], outline=c, width=lw)
        draw.text((x + r + 2, y - r), label or f"P{i + 1}", fill=c, font=font)
    for i, spec in enumerate(lines):
        geo, label = _labelled(spec)
        x0, y0, x1, y1 = _numbers(geo, 4, w, h)
        c = COLORS[i % len(COLORS)]
        draw.line([(x0, y0), (x1, y1)], fill=c, width=lw)
        px = math.hypot(x1 - x0, y1 - y0)
        text = label or f"L{i + 1}"
        if mm_per_px:
            text += f" {px * mm_per_px:.1f} mm"
        results.append({"line": label or f"L{i + 1}", "px": round(px, 1), "mm": round(px * mm_per_px, 2) if mm_per_px else None})
        draw.text(((x0 + x1) / 2 + 4, (y0 + y1) / 2 + 4), text, fill=c, font=font)
    for i, spec in enumerate(boxes):
        geo, label = _labelled(spec)
        x0, y0, x1, y1 = _numbers(geo, 4, w, h)
        c = COLORS[i % len(COLORS)]
        draw.rectangle([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], outline=c, width=lw)
        if label:
            draw.text((min(x0, x1) + 3, min(y0, y1) + 3), label, fill=c, font=font)
    for spec in texts:
        geo, label = _labelled(spec)
        x, y = _point(geo, w, h)
        draw.text((x, y), label, fill=(230, 57, 70), font=font)
    target = _out(path, out, "annotated")
    img.save(target)
    return target, results


def measure(path, ref, lines, out=None):
    img = _load(path)
    w, h = img.size
    geo, length = ref.rsplit(":", 1) if ":" in ref else ref.rsplit("=", 1)
    x0, y0, x1, y1 = _numbers(geo, 4, w, h)
    ref_px = math.hypot(x1 - x0, y1 - y0)
    if ref_px <= 0:
        raise ValueError("reference line has zero length")
    mm_per_px = float(re.sub(r"[^\d.]", "", length)) / ref_px
    target, results = annotate(path, out or _out(path, None, "measure"), lines=[f"{geo}:REF"] + list(lines), mm_per_px=mm_per_px)
    return target, mm_per_px, results[1:]


def _cv():
    import cv2

    return cv2


def _order(quad):
    quad = np.asarray(quad, dtype=np.float32).reshape(4, 2)
    s = quad.sum(axis=1)
    d = np.diff(quad, axis=1).ravel()
    return np.array([quad[np.argmin(s)], quad[np.argmin(d)], quad[np.argmax(s)], quad[np.argmax(d)]], dtype=np.float32)


def rectify(path, corners, size_mm, out=None, px_per_mm=10.0):
    cv2 = _cv()
    img = np.array(_load(path))
    h, w = img.shape[:2]
    pts = _order(np.array(_numbers(corners, 8, w, h)).reshape(4, 2))
    W, H = size_mm
    tl, tr, br, bl = pts
    if (np.linalg.norm(tr - tl) > np.linalg.norm(bl - tl)) != (W > H):
        W, H = H, W
    dw, dh = int(round(W * px_per_mm)), int(round(H * px_per_mm))
    dst = np.array([[0, 0], [dw - 1, 0], [dw - 1, dh - 1], [0, dh - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(pts, dst)
    warped = cv2.warpPerspective(img, m, (dw, dh), flags=cv2.INTER_CUBIC)
    target = _out(path, out, "rectified")
    from PIL import Image

    Image.fromarray(warped).save(target)
    return target, {"width_mm": W, "height_mm": H, "px_per_mm": px_per_mm, "corners_px": pts.round(1).tolist()}


def find_sheet(path):
    cv2 = _cv()
    img = np.array(_load(path))
    h, w = img.shape[:2]
    scale = 1200.0 / max(h, w)
    small = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1 else img.copy()
    scale = min(scale, 1.0)
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    best = None
    for edges in (cv2.Canny(gray, 40, 120), cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]):
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
            peri = cv2.arcLength(c, True)
            approx = cv2.approxPolyDP(c, 0.02 * peri, True)
            area = cv2.contourArea(approx)
            if len(approx) == 4 and area > 0.15 * small.shape[0] * small.shape[1] and cv2.isContourConvex(approx):
                if best is None or area > best[0]:
                    best = (area, approx.reshape(4, 2) / scale)
                break
    if best is None:
        raise ValueError("no sheet found: give the four corners with `printkit image rectify --corners`")
    return _order(best[1])


def detect_sheet(path, paper="a4", out=None, px_per_mm=10.0):
    size = PAPER.get(paper.lower()) if paper else None
    if size is None:
        size = tuple(float(v) for v in paper.lower().split("x"))
    quad = find_sheet(path)
    corners = ",".join(f"{v:.1f}" for v in quad.ravel())
    return rectify(path, corners, size, out, px_per_mm)


def _round(value, digits):
    return round(float(value), digits)


SVG_SUFFIXES = (".svg", ".svgz")
SVG_RENDER_PX = 3000
SVG_PAD_PX = 40


def _svg(path, width_mm=None, height_mm=None, mode="silhouette"):
    import io

    import resvg_py
    from PIL import Image

    def render(**kw):
        return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_path=str(path), **kw)))).convert("RGBA")

    natural = render()
    big = render(width=SVG_RENDER_PX) if natural.width < SVG_RENDER_PX else natural
    alpha = np.array(big)[:, :, 3]
    ys, xs = np.nonzero(alpha > 8)
    if not len(xs):
        raise ValueError("the SVG renders empty: no filled shapes found")
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    if width_mm:
        px_per_mm = (x1 - x0) / float(width_mm)
    elif height_mm:
        px_per_mm = (y1 - y0) / float(height_mm)
    else:
        px_per_mm = big.width / natural.width * 96 / 25.4
    white = Image.new("RGBA", big.size, (255, 255, 255, 255))
    flat = np.array(Image.alpha_composite(white, big).convert("RGB"))
    if mode == "silhouette":
        gray = np.where(alpha > 127, 0, 255).astype(np.uint8)
        flat = np.stack([gray] * 3, axis=-1)
    crop = flat[y0:y1, x0:x1]
    padded = np.pad(crop, ((SVG_PAD_PX, SVG_PAD_PX), (SVG_PAD_PX, SVG_PAD_PX), (0, 0)), constant_values=255)
    return padded, px_per_mm


def contour(path, out=None, px_per_mm=None, threshold=None, invert=False, simplify_mm=0.2, min_area_mm2=4.0, margin_px=0,
            width_mm=None, height_mm=None, svg_mode="silhouette"):
    cv2 = _cv()
    pad = 0
    if Path(path).suffix.lower() in SVG_SUFFIXES:
        img, px_per_mm = _svg(path, width_mm, height_mm, svg_mode)
        pad = SVG_PAD_PX
        if svg_mode == "silhouette" and threshold is None:
            threshold = 128
    else:
        if width_mm or height_mm:
            raise ValueError("--width/--height only apply to SVG input; use --px-per-mm for images")
        img = np.array(_load(path))
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    if threshold is None:
        _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    else:
        _, mask = cv2.threshold(gray, int(threshold), 255, cv2.THRESH_BINARY_INV)
    if invert:
        mask = 255 - mask
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = int(margin_px)
    if m > 0:
        mask[:m, :] = 0
        mask[-m:, :] = 0
        mask[:, :m] = 0
        mask[:, -m:] = 0
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    scale = 1.0 / px_per_mm if px_per_mm else 1.0
    unit = "mm" if px_per_mm else "px"
    H = mask.shape[0]
    eps = (simplify_mm * px_per_mm) if px_per_mm else 1.5
    min_area_px = (min_area_mm2 * px_per_mm * px_per_mm) if px_per_mm else 50

    top = H - pad

    def poly(c):
        approx = cv2.approxPolyDP(c, eps, True).reshape(-1, 2).astype(float)
        return [[_round((x - pad) * scale, 3), _round((top - y) * scale, 3)] for x, y in approx]

    def fit(c):
        area = cv2.contourArea(c)
        peri = cv2.arcLength(c, True)
        (cx, cy), r = cv2.minEnclosingCircle(c)
        out = {}
        if peri > 0 and 4 * math.pi * area / (peri * peri) > 0.88:
            d = 2 * math.sqrt(area / math.pi)
            out["circle"] = {"center": [_round((cx - pad) * scale, 3), _round((top - cy) * scale, 3)], "d": _round(d * scale, 3)}
        (rx, ry), (rw, rh), angle = cv2.minAreaRect(c)
        if rw * rh > 0 and area / (rw * rh) > 0.95:
            out["rect"] = {"center": [_round((rx - pad) * scale, 3), _round((top - ry) * scale, 3)], "size": [_round(rw * scale, 3), _round(rh * scale, 3)], "angle": _round(-angle, 2)}
        return out

    shapes = []
    if hierarchy is not None:
        hier = hierarchy[0]
        for i, c in enumerate(contours):
            if hier[i][3] != -1 or cv2.contourArea(c) < min_area_px:
                continue
            holes = []
            child = hier[i][2]
            while child != -1:
                if cv2.contourArea(contours[child]) >= min_area_px * 0.25:
                    holes.append({"points": poly(contours[child]), **fit(contours[child])})
                child = hier[child][0]
            x, y, bw, bh = cv2.boundingRect(c)
            shapes.append({"outer": poly(c), "holes": holes, "area": _round(cv2.contourArea(c) * scale * scale, 2),
                           "bbox": [_round(bw * scale, 2), _round(bh * scale, 2)],
                           "bbox_min": [_round((x - pad) * scale, 3), _round((top - y - bh) * scale, 3)], **fit(c)})
    shapes.sort(key=lambda s: s["area"], reverse=True)
    base = out or _out(path, None, "contour", "")
    base = str(Path(base).with_suffix(""))
    Path(base).parent.mkdir(parents=True, exist_ok=True)
    origin = "the bottom left of the drawing's bounding box" if pad else "the bottom left of the image"
    data = {"unit": unit, "y_axis": f"up, origin at {origin}", "px_per_mm": round(px_per_mm, 4) if px_per_mm else None, "shapes": shapes}
    Path(base + ".json").write_text(json.dumps(data, indent=1))
    width, height = (mask.shape[1] - 2 * pad) * scale, (H - 2 * pad) * scale
    paths = []
    for s in shapes:
        for ring in [s["outer"]] + [h["points"] for h in s["holes"]]:
            paths.append("M " + " L ".join(f"{x:.3f} {height - y:.3f}" for x, y in ring) + " Z")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.3f}{unit if unit == "mm" else ""}" height="{height:.3f}{unit if unit == "mm" else ""}" '
           f'viewBox="0 0 {width:.3f} {height:.3f}"><path fill="black" fill-rule="evenodd" d="{" ".join(paths)}"/></svg>')
    Path(base + ".svg").write_text(svg)
    overlay = img.copy()
    cv2.drawContours(overlay, [c for c in contours if cv2.contourArea(c) >= min_area_px * 0.25], -1, (230, 57, 70), max(2, int(max(img.shape[:2]) / 400)))
    from PIL import Image

    Image.fromarray(overlay).save(base + "_overlay.png")
    return base, data
