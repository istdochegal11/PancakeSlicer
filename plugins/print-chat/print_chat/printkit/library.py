import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import printables as pr

TILE = (320, 240)


def _size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _hours(value):
    try:
        minutes = round(float(value) * 60)
    except (TypeError, ValueError):
        return ""
    if minutes <= 0:
        return ""
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def _num(value):
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def _author(item):
    user = item.get("user") or {}
    return user.get("publicUsername") or user.get("handle") or "?"


def _license(item):
    lic = item.get("license") or {}
    return lic.get("abbreviation") or lic.get("name") or "no license given"


def _price(item):
    if item.get("price"):
        return f"PAID {item['price']}"
    if item.get("premium"):
        return "Club only"
    return ""


def _stats(item):
    bits = []
    if item.get("ratingCount"):
        bits.append(f"★{float(item.get('ratingAvg') or 0):.1f} ({item['ratingCount']})")
    bits.append(f"♥{item.get('likesCount') or 0}")
    bits.append(f"↓{item.get('downloadCount') or 0}")
    bits.append(f"{item.get('makesCount') or 0} makes")
    bits.append(_license(item))
    if item.get("datePublished"):
        bits.append(str(item["datePublished"])[:10])
    price = _price(item)
    if price:
        bits.append(price)
    return " · ".join(bits)


def _font(size):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fetch_image(urls):
    from io import BytesIO

    from PIL import Image

    for candidate in dict.fromkeys(u for u in urls if u):
        try:
            img = Image.open(BytesIO(pr._http(candidate, headers={"Accept": "image/*"}, timeout=60)))
            img.load()
            return img.convert("RGB")
        except (pr.PrintablesError, OSError, ValueError):
            continue
    return None


def contact_sheet(entries, out, cols=4):
    from PIL import Image, ImageDraw

    with ThreadPoolExecutor(8) as pool:
        images = list(pool.map(lambda e: _fetch_image(e[1]), entries))
    cols = max(1, min(cols, len(entries)))
    rows = (len(entries) + cols - 1) // cols
    label_h = 44
    pad = 8
    w, h = TILE
    sheet = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + label_h + pad) + pad), "white")
    draw = ImageDraw.Draw(sheet)
    font = _font(15)
    small = _font(13)
    for i, ((label, _url, sub), img) in enumerate(zip(entries, images)):
        x = pad + (i % cols) * (w + pad)
        y = pad + (i // cols) * (h + label_h + pad)
        draw.rectangle([x, y, x + w - 1, y + h - 1], fill="#eeeeee")
        if img:
            img.thumbnail((w, h))
            sheet.paste(img, (x + (w - img.width) // 2, y + (h - img.height) // 2))
        else:
            draw.text((x + 10, y + h // 2 - 8), "no image", fill="#888888", font=font)
        draw.text((x + 2, y + h + 3), label[:38], fill="black", font=font)
        draw.text((x + 2, y + h + 23), (sub or "")[:44], fill="#555555", font=small)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def _slug(text, fallback="model"):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40].strip("-") or fallback


def _image(path):
    return (pr.media_url(path, "640x480"), pr.media_url(path))


def _names(items):
    return [str(i.get("name")) for i in items or [] if isinstance(i, dict) and i.get("name")]


def _positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _client():
    return pr.Printables(pr.AgentToken())


def cmd_status(args):
    st = pr.AgentToken().status()
    if args.json:
        print(json.dumps(st))
    elif st.get("connected") and not st.get("valid"):
        print("Printables sign-in expired and could not be renewed: ask the user to connect Printables again in the chat settings (gear icon)")
    elif st.get("connected"):
        print(f"Printables connected as {st.get('user') or '?'}: downloads work")
    else:
        print("Printables not connected: search and details work; downloads only for files with a public copy. The user can connect Printables in the chat settings (gear icon).")
    return 0


def cmd_search(args):
    total, items = _client().search(args.query, args.limit, (args.page - 1) * args.limit, args.sort, args.free)
    sheet = None
    if args.sheet is not None and items:
        entries = [(f"{n}. {item['id']}", _image((item.get("image") or {}).get("filePath")), item.get("name")) for n, item in enumerate(items, 1)]
        sheet = contact_sheet(entries, args.sheet or f"renders/printables/search-{_slug(args.query, 'search')}.png")
    if args.json:
        print(json.dumps({"total": total, "items": items, "sheet": sheet}, indent=1, ensure_ascii=False))
    else:
        print(f"{total} results for {args.query!r} (sort {args.sort}, page {args.page})")
        for n, item in enumerate(items, 1):
            print(f"\n{n}. {item['id']}  {item.get('name')}  · {_author(item)}")
            print(f"   {_stats(item)}")
            print(f"   {pr.model_url(item['id'], item.get('slug'))}")
        if sheet:
            print(f"\ncontact sheet: {sheet}")
    return 0


def _file_line(f):
    extra = []
    if f["kind"] == "gcode":
        extra = [x for x in ((f.get("printer") or {}).get("name"), (f.get("material") or {}).get("name"),
                             f"{_num(f['nozzleDiameter'])} mm nozzle" if f.get("nozzleDiameter") else "",
                             f"{_num(f['layerHeight'])} mm layers" if f.get("layerHeight") else "", _hours(f.get("printDuration"))) if x]
    if f["kind"] == "pack":
        extra = [str(f.get("fileType") or "").lower().replace("_", " ")]
    note = (f.get("note") or "").strip().replace("\n", " ")
    line = f"  {f['kind']:<6} {f['id']:<9} {f['name']}  ({_size(f.get('fileSize'))})"
    if extra:
        line += "  " + ", ".join(extra)
    if note:
        line += f"\n         note: {note[:200]}"
    return line


def cmd_show(args):
    client = _client()
    model = client.model(args.model)
    files = client.files(model)
    if args.json:
        print(json.dumps({**model, "url": pr.model_url(model["id"], model.get("slug")), "files": files}, indent=1, ensure_ascii=False))
        return 0
    print(f"{model.get('name')}  (id {model['id']}) by {_author(model)}")
    print(pr.model_url(model["id"], model.get("slug")))
    print(_stats(model))
    category = " / ".join(_names((model.get("category") or {}).get("path")))
    if category:
        print(f"category: {category}")
    tags = ", ".join(_names(model.get("tags")))
    if tags:
        print(f"tags: {tags}")
    lic = model.get("license") or {}
    if lic.get("name"):
        print(f"license: {lic.get('name')}")
    printing = [x for x in (
        _hours(model.get("printDuration")),
        f"{model['numPieces']} pieces" if model.get("numPieces") else "",
        f"{_num(model['weight'])} g" if model.get("weight") else "",
        "materials " + ", ".join(_names(model.get("materials"))) if _names(model.get("materials")) else "",
        "nozzle " + ", ".join(_num(n) for n in model.get("nozzleDiameters") or []) + " mm" if model.get("nozzleDiameters") else "",
        "layers " + ", ".join(_num(n) for n in model.get("layerHeights") or []) + " mm" if model.get("layerHeights") else "",
        f"printer {(model.get('printer') or {}).get('name')}" if (model.get("printer") or {}).get("name") else "",
        "multi-material" if model.get("mmu") else "",
    ) if x]
    if printing:
        print("author's print settings: " + " · ".join(printing))
    for parent in model.get("remixParents") or []:
        print(f"remix of: {parent.get('parentPrintName')} ({parent.get('url') or parent.get('parentPrintId')})")
    if model.get("summary"):
        print(f"\nsummary: {model['summary'].strip()}")
    text = pr.html_to_text(model.get("description"))
    if text:
        limit = None if args.full else 1500
        print("\ndescription:\n" + (text if limit is None or len(text) <= limit else text[:limit] + " … (--full for all)"))
    print(f"\nfiles ({len(files)}):")
    for f in files:
        print(_file_line(f))
    print(f"\nimages: {len(model.get('images') or [])} (printkit library images {model['id']})")
    if model.get("pdfFilePath"):
        print(f"pdf: {pr.media_url(model['pdfFilePath'])}")
    return 0


def cmd_images(args):
    model = _client().model(args.model)
    entries = [(f"image {n}", _image(img.get("filePath")), "") for n, img in enumerate((model.get("images") or [])[: args.max], 1)]
    if args.files:
        for group, kind in pr.GROUPS:
            for f in model.get(group) or []:
                if f.get("filePreviewPath"):
                    entries.append((f"{kind} {f['id']}", (pr.media_url(f["filePreviewPath"]),), f.get("name") or ""))
    if not entries:
        print("no images")
        return 0
    out = args.output or f"renders/printables/{model['id']}.png"
    print(contact_sheet(entries, out, cols=4 if len(entries) > 4 else len(entries)))
    return 0


def _select(files, wanted, kind):
    if wanted:
        picked = []
        for w in wanted:
            key = w.strip().lower()
            hits = ([f for f in files if str(f["id"]) == key] or [f for f in files if f["name"].lower() == key]
                    or [f for f in files if f["name"].lower().rsplit(".", 1)[0] == key] or [f for f in files if key in f["name"].lower()])
            if not hits:
                raise pr.PrintablesError(f"no file matches {w!r}; files: " + ", ".join(f"{f['id']} {f['name']}" for f in files))
            picked += [f for f in hits if f not in picked]
        return picked
    if kind == "all":
        return [f for f in files if f["kind"] != "pack"]
    return [f for f in files if f["kind"] == kind]


def _quick_check(paths):
    meshes = [p for p in paths if p.lower().rsplit(".", 1)[-1] in ("stl", "3mf", "obj")]
    if not meshes:
        return
    try:
        from .mesh import load_mesh
    except ImportError:
        return
    for path in meshes:
        try:
            mesh = load_mesh(path)
        except Exception as exc:
            print(f"check {path}: could not load ({exc})")
            continue
        problems = []
        if not mesh.is_watertight:
            problems.append("not watertight")
        bodies = len(mesh.split(only_watertight=False))
        if bodies > 1:
            problems.append(f"{bodies} separate bodies")
        print(f"check {path}: " + (", ".join(problems) + " (see printkit check; not repaired)" if problems else "ok"))


def cmd_download(args):
    client = _client()
    model = client.model(args.model)
    files = _select(client.files(model), args.files, args.kind)
    if not files:
        print(f"no {args.kind} files in this model; see printkit library show {model['id']}")
        return 1
    out = Path(args.output or f"models/printables/{_slug(model['id'], 'model')}-{_slug(model.get('slug'))}")
    used, failed, saved = set(), [], []
    for f in files:
        name = pr.safe_filename(f["name"], f"file-{f['id']}")
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, ""
        n = 1
        while name.lower() in used:
            name = f"{stem}-{f['id']}" + (f"-{n}" if n > 1 else "") + (f".{ext}" if ext else "")
            n += 1
        used.add(name.lower())
        try:
            res = client.fetch(model, f, out / name)
            print(f"{res['path']}  ({_size(res['bytes'])}, {res['via']})")
            saved.append(str(res["path"]))
        except pr.PrintablesError as exc:
            failed.append(f"{f['name']}: {exc}")
    if len(failed) < len(files):
        lic = model.get("license") or {}
        source = {"source": "printables", "id": model["id"], "name": model.get("name"), "url": pr.model_url(model["id"], model.get("slug")),
                  "author": _author(model), "license": lic.get("name") or lic.get("abbreviation")}
        (out / "source.json").write_text(json.dumps(source, indent=1, ensure_ascii=False), encoding="utf-8")
    for line in failed:
        print(f"not downloaded: {line}")
    _quick_check(saved)
    if failed:
        print(f"files page for the user: {pr.model_url(model['id'], model.get('slug'))}/files")
    return 1 if len(failed) == len(files) else 0


def add_parser(sub):
    s = sub.add_parser("library", help="find and download models on Printables: status | search | show | images | download")
    lsub = s.add_subparsers(dest="library_cmd", required=True)
    c = lsub.add_parser("status", help="is a Printables account connected (needed for most downloads)")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_status)
    c = lsub.add_parser("search", help="search models; prints id, name, author, rating, likes, downloads, makes, license")
    c.add_argument("query", help="search text, best in English")
    c.add_argument("--sort", default="best", choices=sorted(pr.SORTS))
    c.add_argument("--limit", type=_positive, default=10)
    c.add_argument("--page", type=_positive, default=1)
    c.add_argument("--free", action="store_true", help="only free models (no paid or Club models)")
    c.add_argument("--sheet", nargs="?", const="", help="also write a PNG contact sheet of the results (optional path)")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_search)
    c = lsub.add_parser("show", help="model details: description, author's print settings, license, file list with ids")
    c.add_argument("model", help="model id or printables.com URL")
    c.add_argument("--full", action="store_true", help="do not shorten the description")
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_show)
    c = lsub.add_parser("images", help="PNG contact sheet of a model's photos (look at it with the Read tool)")
    c.add_argument("model")
    c.add_argument("-o", "--output")
    c.add_argument("--max", type=_positive, default=8, help="most photos to include")
    c.add_argument("--files", action="store_true", help="add the preview renders of the model files")
    c.set_defaults(fn=cmd_images)
    c = lsub.add_parser("download", help="download model files (default: all model files) into models/printables/<id>-<slug>/")
    c.add_argument("model")
    c.add_argument("files", nargs="*", help="file ids or names from `show` (default: all files of --kind)")
    c.add_argument("--kind", default="model", choices=["model", "gcode", "sla", "other", "pack", "all"])
    c.add_argument("-o", "--output", help="target folder")
    c.set_defaults(fn=cmd_download)
