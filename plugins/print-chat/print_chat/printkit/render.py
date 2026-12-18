import math

import numpy as np

VIEWS = {
    "iso": (45.0, 30.0),
    "front": (-90.0, 0.0),
    "back": (90.0, 0.0),
    "right": (0.0, 0.0),
    "left": (180.0, 0.0),
    "top": (-90.0, 89.9),
    "bottom": (-90.0, -89.9),
}
BASE = np.array([38, 166, 154], dtype=float)
BG = (250, 250, 250)


def _camera(az, el):
    a, e = math.radians(az), math.radians(el)
    c = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    up = np.array([0.0, 0.0, 1.0])
    x = np.cross(up, c)
    if np.linalg.norm(x) < 1e-6:
        x = np.array([1.0, 0.0, 0.0])
    x /= np.linalg.norm(x)
    y = np.cross(c, x)
    return c, x, y


def render_view(mesh, view, size, font):
    from PIL import Image, ImageDraw

    az, el = VIEWS[view]
    c, x, y = _camera(az, el)
    verts = mesh.vertices - mesh.bounds.mean(axis=0)
    px, py, depth = verts @ x, verts @ y, verts @ c
    span = max(px.max() - px.min(), py.max() - py.min(), 1e-6)
    margin = 0.08 * size
    scale = (size - 2 * margin) / span
    cx, cy = (px.max() + px.min()) / 2, (py.max() + py.min()) / 2
    sx = (px - cx) * scale + size / 2
    sy = size / 2 - (py - cy) * scale
    faces = mesh.faces
    normals = mesh.face_normals
    facing = normals @ c
    keep = facing > 1e-4
    lines = _edge_flags(mesh, keep)
    faces, normals, lines = faces[keep], normals[keep], lines[keep]
    order = np.argsort(depth[faces].mean(axis=1))
    faces, normals, lines = faces[order], normals[order], lines[order]
    light = c + np.array([0.35, 0.25, 0.6])
    light /= np.linalg.norm(light)
    shade = 0.32 + 0.68 * np.clip(normals @ light, 0, 1)
    colors = np.clip(BASE[None, :] * shade[:, None] + 255 * 0.12 * shade[:, None] ** 4, 0, 255).astype(np.uint8)
    img = Image.new("RGB", (size, size), BG)
    draw = ImageDraw.Draw(img)
    xs, ys = sx[faces], sy[faces]
    edge_col = (25, 70, 66)
    for i in range(len(faces)):
        col = tuple(int(v) for v in colors[i])
        pts = [(xs[i, 0], ys[i, 0]), (xs[i, 1], ys[i, 1]), (xs[i, 2], ys[i, 2])]
        draw.polygon(pts, fill=col, outline=col)
        if lines[i].any():
            for k in range(3):
                if lines[i, k]:
                    draw.line([pts[k], pts[(k + 1) % 3]], fill=edge_col, width=2)
    draw.text((10, 8), view, fill=(60, 60, 60), font=font)
    bar_mm = _nice(span * 0.25)
    bar_px = bar_mm * scale
    draw.line([(10, size - 14), (10 + bar_px, size - 14)], fill=(60, 60, 60), width=2)
    draw.text((14 + bar_px, size - 24), f"{bar_mm:g} mm", fill=(60, 60, 60), font=font)
    return img


def _edge_flags(mesh, visible, sharp_deg=25.0):
    n = len(mesh.faces)
    flags = np.zeros((n, 3), dtype=bool)
    edges = np.sort(np.stack([mesh.faces[:, [0, 1]], mesh.faces[:, [1, 2]], mesh.faces[:, [2, 0]]], axis=1), axis=2)
    key = edges[:, :, 0].astype(np.int64) * (len(mesh.vertices) + 1) + edges[:, :, 1]
    adj = mesh.face_adjacency
    if len(adj):
        angles = mesh.face_adjacency_angles
        ae = mesh.face_adjacency_edges
        ae = np.sort(ae, axis=1)
        akey = ae[:, 0].astype(np.int64) * (len(mesh.vertices) + 1) + ae[:, 1]
        mark = (angles > np.radians(sharp_deg)) | (visible[adj[:, 0]] != visible[adj[:, 1]])
        marked = set(akey[mark].tolist())
        known = set(akey.tolist())
        flat = key.ravel()
        flags = np.fromiter(((k in marked) or (k not in known) for k in flat), dtype=bool, count=flat.size).reshape(n, 3)
    else:
        flags[:] = True
    return flags


def _nice(value):
    if value <= 0:
        return 1
    exp = math.floor(math.log10(value))
    for m in (1, 2, 5, 10):
        if m * 10 ** exp >= value:
            return m * 10 ** exp
    return 10 ** (exp + 1)


def render_sheet(mesh, out, views=("iso", "front", "right", "top"), size=1200, title=""):
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.load_default(size=max(12, size // 60))
    except TypeError:
        font = ImageFont.load_default()
    views = [v for v in views if v in VIEWS] or ["iso"]
    cols = 1 if len(views) == 1 else 2
    rows = math.ceil(len(views) / cols)
    cell = size // cols
    header = max(28, size // 30)
    sheet = Image.new("RGB", (cell * cols, cell * rows + header), (255, 255, 255))
    for i, v in enumerate(views):
        img = render_view(mesh, v, cell, font)
        sheet.paste(img, ((i % cols) * cell, header + (i // cols) * cell))
    draw = ImageDraw.Draw(sheet)
    ext = mesh.extents
    text = f"{title}  {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm (X x Y x Z)".strip()
    draw.text((10, header // 4), text, fill=(30, 30, 30), font=font)
    for i in range(1, cols):
        draw.line([(i * cell, header), (i * cell, header + rows * cell)], fill=(220, 220, 220))
    for j in range(1, rows):
        draw.line([(0, header + j * cell), (cols * cell, header + j * cell)], fill=(220, 220, 220))
    sheet.save(out)
    return out
