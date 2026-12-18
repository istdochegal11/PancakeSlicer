import argparse
import json
import runpy
import sys
from pathlib import Path

from . import api, library
from .printables import PrintablesError


def _bed(text):
    if not text:
        return None
    parts = [float(p) for p in text.lower().replace("*", "x").split("x")]
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("bed must be WIDTHxDEPTHxHEIGHT in mm, e.g. 270x270x270")
    return parts


def _print(data, as_json):
    if as_json:
        print(json.dumps(data, indent=1, ensure_ascii=False))
        return
    for k, v in data.items():
        print(f"{k}: {v}")


def cmd_check(args):
    from .mesh import analyse, load_mesh

    mesh = load_mesh(args.file)
    info = analyse(mesh, args.bed)
    notes = []
    if not info["watertight"]:
        notes.append("mesh is not watertight: slicers may misread it; repair or rebuild")
    if info["bodies"] > 1:
        notes.append(f"{info['bodies']} separate bodies")
    if info["bed_contact_mm2"] < 1:
        notes.append("almost no flat contact with the bed: needs another orientation, a brim or supports")
    if info["overhang_mm2_over_45deg"] > 0.05 * info["surface_mm2"]:
        notes.append("large overhangs over 45°: consider reorienting (printkit orient) or supports")
    if info.get("fits_bed") is False:
        notes.append("does not fit the bed")
    info["notes"] = notes
    _print(info, args.json)
    return 0


def cmd_render(args):
    from .mesh import load_mesh
    from .render import render_sheet

    mesh = load_mesh(args.file)
    out = args.output or str(Path("renders") / (Path(args.file).stem + ".png"))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    render_sheet(mesh, out, [v.strip() for v in args.views.split(",") if v.strip()], args.size, Path(args.file).name)
    print(out)
    return 0


def cmd_orient(args):
    from .mesh import load_mesh, stable_poses

    mesh = load_mesh(args.file)
    poses = stable_poses(mesh, args.top)
    if not poses:
        print("no stable pose found")
        return 1
    for i, p in enumerate(poses):
        print(f"#{i}: overhang {p['overhang']:.0f} mm², bed contact {p['contact']:.0f} mm², height {p['height']:.1f} mm, probability {p['probability']:.2f}")
    pick = poses[min(args.pick, len(poses) - 1)]
    m = mesh.copy()
    m.apply_transform(pick["transform"])
    m.apply_translation([-m.bounds[0][0], -m.bounds[0][1], -m.bounds[0][2]])
    out = args.output or str(Path(args.file).with_name(Path(args.file).stem + "_oriented.stl"))
    m.export(out)
    print(f"written {out} (pose #{min(args.pick, len(poses) - 1)})")
    return 0


def _shapes_from(ns):
    import build123d as bd

    def as_shape(v):
        if isinstance(v, (bd.BuildPart,)):
            return v.part
        if isinstance(v, bd.Shape) and not isinstance(v, (bd.Edge, bd.Wire, bd.Vertex)):
            return v
        return None

    for key in ("result", "parts", "part"):
        if key in ns:
            v = ns[key]
            if isinstance(v, dict):
                return {str(k): s for k, s in ((k, as_shape(x)) for k, x in v.items()) if s is not None}
            if isinstance(v, (list, tuple)):
                return {str(i): s for i, s in enumerate(as_shape(x) for x in v) if s is not None}
            s = as_shape(v)
            if s is not None:
                return {"": s}
    found = [(k, as_shape(v)) for k, v in ns.items() if not k.startswith("_")]
    found = [(k, s) for k, s in found if s is not None and getattr(s, "volume", 0) > 0]
    return {"": found[-1][1]} if found else {}


def cmd_export(args):
    import build123d as bd

    script = Path(args.script).resolve()
    sys.path.insert(0, str(script.parent))
    ns = runpy.run_path(str(script), run_name="__printkit__")
    shapes = _shapes_from(ns)
    if not shapes:
        print("no shape found: assign the final build123d object to `result` (or a dict of parts)", file=sys.stderr)
        return 2
    out_dir = Path(args.out or script.parent)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.name or script.stem
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    status = 0
    for key, shape in shapes.items():
        stem = f"{name}_{key}" if key else name
        valid = getattr(shape, "is_valid", None)
        valid = valid() if callable(valid) else valid
        bb = shape.bounding_box()
        print(f"{stem}: {bb.size.X:.2f} × {bb.size.Y:.2f} × {bb.size.Z:.2f} mm, volume {shape.volume / 1000:.3f} cm³, valid {bool(valid)}")
        if not valid:
            status = 1
        for fmt in formats:
            target = out_dir / f"{stem}.{fmt}"
            if fmt in ("step", "stp"):
                bd.export_step(shape, str(target))
            elif fmt == "stl":
                bd.export_stl(shape, str(target), tolerance=args.tolerance, angular_tolerance=0.1)
            elif fmt == "3mf":
                mesher = bd.Mesher()
                mesher.add_shape(shape, linear_deflection=args.tolerance, angular_deflection=0.1)
                mesher.write(str(target))
            else:
                print(f"unknown format {fmt}", file=sys.stderr)
                continue
            print(f"  {target}")
    return status


def cmd_preview(args):
    from .mesh import load_mesh

    mesh = load_mesh(args.input)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    mesh.export(args.output)
    return 0


def _connections():
    data = api.pancake("/api/v1/printer-connections") or {}
    conns = data.get("connections") or []
    lib = {}
    try:
        for p in (api.pancake("/api/v1/printers") or {}).get("library") or []:
            if isinstance(p, dict):
                lib[p.get("id")] = p
                lib[p.get("name")] = p
    except api.ApiError:
        pass
    return conns, lib


def _address(c):
    return c.get("url") or c.get("host") or c.get("serial") or c.get("id")


def _base_url(c):
    url = c.get("url") or ""
    if not url and c.get("host"):
        url = "http://" + c["host"]
    return url.rstrip("/")


def _moonraker_summary(c):
    base = _base_url(c)
    if not base:
        return "no address"
    q = "/printer/objects/query?print_stats=state,filename&configfile=settings&print_task_config=filament_exist,filament_type,filament_color_rgba"
    data = api.request(base + q, timeout=8)
    status = ((data or {}).get("result") or {}).get("status") or {}
    lines = []
    ps = status.get("print_stats") or {}
    if ps:
        lines.append(f"state {ps.get('state')}" + (f", file {ps.get('filename')}" if ps.get("filename") else ""))
    settings = (status.get("configfile") or {}).get("settings") or {}
    noz = [f"{k}: {v.get('nozzle_diameter')}" for k, v in sorted(settings.items()) if k.startswith("extruder") and isinstance(v, dict) and v.get("nozzle_diameter")]
    if noz:
        lines.append("printer.cfg nozzle_diameter " + ", ".join(noz))
    tc = status.get("print_task_config") or {}
    if tc.get("filament_exist"):
        heads = []
        for i, present in enumerate(tc.get("filament_exist") or []):
            t = (tc.get("filament_type") or [""] * (i + 1))[i] if i < len(tc.get("filament_type") or []) else ""
            col = (tc.get("filament_color_rgba") or [""] * (i + 1))[i] if i < len(tc.get("filament_color_rgba") or []) else ""
            heads.append(f"T{i} {'empty' if not present else (t or '?') + (' #' + col[:6] if col else '')}")
        lines.append("toolheads " + " | ".join(heads))
    return "; ".join(lines) or "no data"


def cmd_printers(args):
    conns, lib = _connections()
    devices = {}
    for c in conns:
        devices.setdefault((c.get("kind"), _address(c)), []).append(c)
    out = []
    for (kind, addr), group in devices.items():
        dev = {"address": addr, "kind": kind, "web_ui": group[0].get("web_ui"), "configurations": []}
        for c in group:
            prof = lib.get(c.get("printer")) or {}
            dev["configurations"].append({"id": c.get("id"), "name": c.get("name"), "profile": prof.get("name") or c.get("printer"),
                                          "nozzles_mm": [n.get("diameter") for n in prof.get("nozzles") or [] if isinstance(n, dict)],
                                          "printer_model": " ".join(x for x in (prof.get("vendor"), prof.get("model")) if x)})
        if args.details:
            try:
                if kind == "moonraker":
                    dev["live"] = _moonraker_summary(group[0])
                else:
                    st = api.pancake(f"/api/v1/printers/{api.quote(group[0].get('id') or '')}/status", timeout=15)
                    dev["live"] = st
            except api.ApiError as exc:
                dev["live"] = f"unavailable: {exc}"
        out.append(dev)
    if args.json:
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0
    if not out:
        print("no saved printer connections")
    for dev in out:
        print(f"{dev['address']}  [{dev['kind']}]" + (f"  web UI {dev['web_ui']}" if dev.get("web_ui") else ""))
        for c in dev["configurations"]:
            noz = ", ".join(f"{n:g}" for n in c["nozzles_mm"] if isinstance(n, (int, float)))
            print(f"  - {c['name']} (id {c['id']}): profile {c['profile']}" + (f" [{c['printer_model']}]" if c["printer_model"] else "") + (f", nozzle {noz} mm" if noz else ""))
        if "live" in dev:
            live = dev["live"]
            print("  live: " + (live if isinstance(live, str) else json.dumps(live, ensure_ascii=False)[:1500]))
    return 0


def _device(name):
    conns, _ = _connections()
    wanted = (name or "").strip().lower()
    for c in conns:
        if c.get("kind") != "moonraker":
            continue
        if wanted in (str(c.get("id")).lower(), str(c.get("name")).lower(), str(c.get("host") or "").lower(), _base_url(c).lower()):
            return c
    if wanted.startswith("http"):
        return {"url": name, "name": name, "kind": "moonraker"}
    names = ", ".join(f"{c.get('name')} ({c.get('id')})" for c in conns if c.get("kind") == "moonraker")
    raise api.ApiError(f"no Klipper/Moonraker printer named {name!r}; known: {names or 'none'}")


def cmd_moonraker(args):
    if args.device == "list":
        conns, _ = _connections()
        for c in conns:
            if c.get("kind") == "moonraker":
                print(f"{c.get('name')} (id {c.get('id')}): {_base_url(c)}")
        return 0
    if not args.action:
        print("usage: printkit moonraker DEVICE {get,post,gcode,objects,config,upload} …", file=sys.stderr)
        return 2
    c = _device(args.device)
    base = _base_url(c)
    rest = args.rest
    if args.action == "get":
        path = rest[0] if rest else "/printer/info"
        result = api.request(base + (path if path.startswith("/") else "/" + path), timeout=args.timeout)
    elif args.action == "post":
        path = rest[0] if rest else "/"
        body = json.loads(rest[1]) if len(rest) > 1 else {}
        result = api.request(base + (path if path.startswith("/") else "/" + path), "POST", body, timeout=args.timeout)
    elif args.action == "gcode":
        script = " ".join(rest) if rest else ""
        if not script:
            print("give the G-code to run", file=sys.stderr)
            return 2
        def store():
            data = api.request(base + "/server/gcode_store?count=200", timeout=15)
            return ((data or {}).get("result") or {}).get("gcode_store") or []

        before = store()
        last = max((e.get("time", 0) for e in before), default=0)
        seen = {(e.get("time"), e.get("message")) for e in before}
        error = None
        try:
            api.request(base + "/printer/gcode/script", "POST", {"script": script}, timeout=args.timeout)
        except api.ApiError as exc:
            error = exc
        for e in store():
            if e.get("time", 0) >= last and (e.get("time"), e.get("message")) not in seen:
                print(f"{'>' if e.get('type') == 'command' else '<'} {e.get('message')}")
        if error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        return 0
    elif args.action == "objects":
        names = rest or ["print_stats", "toolhead", "extruder", "heater_bed", "virtual_sdcard", "webhooks"]
        result = api.request(base + "/printer/objects/query?" + "&".join(api.quote(n, safe="/=,") for n in names), timeout=args.timeout)
    elif args.action == "config":
        name = rest[0] if rest else "printer.cfg"
        sys.stdout.write(api.request(base + "/server/files/config/" + api.quote(name), timeout=args.timeout, raw=True).decode("utf-8", "replace"))
        return 0
    elif args.action == "upload":
        if not rest:
            print("usage: printkit moonraker DEVICE upload LOCAL_FILE [ROOT] [REMOTE_DIR]", file=sys.stderr)
            return 2
        local = Path(rest[0])
        root = rest[1] if len(rest) > 1 else "config"
        fields = {"root": root}
        if len(rest) > 2:
            fields["path"] = rest[2]
        body, ctype = api.multipart(fields, {"file": (local.name, local.read_bytes())})
        result = api.request(base + "/server/files/upload", "POST", body, {"Content-Type": ctype}, timeout=args.timeout)
    else:
        print(f"unknown action {args.action}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1, ensure_ascii=False) if not isinstance(result, str) else result)
    return 0


def _size_mm(text):
    from .image import PAPER

    key = text.strip().lower()
    if key in PAPER:
        return PAPER[key]
    parts = [float(v) for v in key.replace("*", "x").split("x")]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("size must be WIDTHxHEIGHT in mm or one of " + ", ".join(PAPER))
    return tuple(parts)


def cmd_image(args):
    from . import image

    act = args.image_cmd
    if act == "info":
        _print(image.info(args.file), args.json)
    elif act == "grid":
        target, step = image.grid(args.file, args.output, args.step)
        print(f"{target}\ngrid step: {step} px (labels are pixel coordinates of the original image)")
    elif act == "crop":
        target, box = image.crop(args.file, args.box, args.output, args.scale)
        print(f"{target}\ncropped box (px): {box}; add x0,y0 to crop coordinates to get original coordinates")
    elif act == "annotate":
        target, results = image.annotate(args.file, args.output, args.point or [], args.line or [], args.box or [], args.text or [], args.mm_per_px)
        print(target)
        for r in results:
            print(json.dumps(r))
    elif act == "measure":
        target, mm_per_px, results = image.measure(args.file, args.ref, args.line or [], args.output)
        print(f"{target}\nscale: {mm_per_px:.5f} mm/px ({1 / mm_per_px:.3f} px/mm)")
        for r in results:
            print(f"{r['line']}: {r['mm']} mm ({r['px']} px)")
        print("only valid for lines in the same plane as the reference and roughly square to the camera; rectify first when the photo is at an angle")
    elif act == "rectify":
        if args.corners:
            target, meta = image.rectify(args.file, args.corners, args.size, args.output, args.px_per_mm)
        else:
            quad = image.find_sheet(args.file)
            target, meta = image.rectify(args.file, ",".join(f"{v:.1f}" for v in quad.ravel()), args.size, args.output, args.px_per_mm)
        print(target)
        _print(meta, args.json)
    elif act == "contour":
        base, data = image.contour(args.file, args.output, args.px_per_mm, args.threshold, args.invert, args.simplify, args.min_area, args.margin,
                                   args.width, args.height, args.svg_mode)
        print(f"{base}.json\n{base}.svg\n{base}_overlay.png  (check this one: red lines are the detected outlines)")
        for i, sh in enumerate(data["shapes"][:12]):
            kind = " circle d=%s" % sh["circle"]["d"] if "circle" in sh else (" rectangle %s" % sh["rect"]["size"] if "rect" in sh else "")
            print(f"shape {i}:{kind} bbox {sh['bbox'][0]} x {sh['bbox'][1]} {data['unit']} at {sh['bbox_min']}, area {sh['area']} {data['unit']}², {len(sh['outer'])} points")
            for hole in sh["holes"]:
                desc = f"circle d={hole['circle']['d']} at {hole['circle']['center']}" if "circle" in hole else f"{len(hole['points'])} points"
                print(f"  hole: {desc}")
        if not data["shapes"]:
            print("no shapes found: try --threshold, --invert or a cleaner crop")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="printkit", description="3D printing helpers for the PancakeSlicer print chat")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("check", help="dimensions, watertightness, overhangs and bed fit of a mesh or STEP file")
    s.add_argument("file")
    s.add_argument("--bed", type=_bed, help="bed size WIDTHxDEPTHxHEIGHT in mm")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("render", help="render a PNG contact sheet (look at it with the Read tool)")
    s.add_argument("file")
    s.add_argument("-o", "--output")
    s.add_argument("--views", default="iso,front,right,top", help="comma list of iso,front,back,right,left,top,bottom")
    s.add_argument("--size", type=int, default=1200)
    s.set_defaults(fn=cmd_render)

    s = sub.add_parser("orient", help="find stable print orientations with little overhang and write the best one")
    s.add_argument("file")
    s.add_argument("-o", "--output")
    s.add_argument("--top", type=int, default=5)
    s.add_argument("--pick", type=int, default=0, help="index of the pose to write")
    s.set_defaults(fn=cmd_orient)

    s = sub.add_parser("export", help="run a build123d script and export its result (variable `result`, `part` or `parts`)")
    s.add_argument("script")
    s.add_argument("--out", help="output folder (default: next to the script)")
    s.add_argument("--name")
    s.add_argument("--formats", default="step,stl,3mf")
    s.add_argument("--tolerance", type=float, default=0.01)
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("preview", help="convert STEP or any mesh to STL")
    s.add_argument("input")
    s.add_argument("output")
    s.set_defaults(fn=cmd_preview)

    s = sub.add_parser("printers", help="saved printers grouped by device, with profiles and nozzles")
    s.add_argument("--details", action="store_true", help="also query live data from the printers")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_printers)

    s = sub.add_parser("moonraker", help="Klipper/Moonraker API helper: list | DEVICE get|post|gcode|objects|config|upload …")
    s.add_argument("device", help="'list' or a printer id, name or URL")
    s.add_argument("action", nargs="?")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s.add_argument("--timeout", type=float, default=60)
    s.set_defaults(fn=cmd_moonraker)

    s = sub.add_parser("image", help="photo helpers: info, grid, crop, annotate, measure, rectify, contour")
    isub = s.add_subparsers(dest="image_cmd", required=True)
    i = isub.add_parser("info", help="size, EXIF camera data")
    i.add_argument("file")
    i.add_argument("--json", action="store_true")
    i = isub.add_parser("grid", help="copy with a labelled pixel grid, to read off coordinates")
    i.add_argument("file")
    i.add_argument("-o", "--output")
    i.add_argument("--step", type=int, default=0, help="grid spacing in px (default: automatic)")
    i = isub.add_parser("crop", help="cut out a region: BOX is x0,y0,x1,y1 in px or %%")
    i.add_argument("file")
    i.add_argument("box")
    i.add_argument("-o", "--output")
    i.add_argument("--scale", type=float, default=1.0)
    i = isub.add_parser("annotate", help="draw points, lines, boxes and text (repeatable; append :LABEL)")
    i.add_argument("file")
    i.add_argument("-o", "--output")
    i.add_argument("--point", action="append", help="x,y[:label]")
    i.add_argument("--line", action="append", help="x0,y0,x1,y1[:label]")
    i.add_argument("--box", action="append", help="x0,y0,x1,y1[:label]")
    i.add_argument("--text", action="append", help="x,y:text")
    i.add_argument("--mm-per-px", type=float)
    i = isub.add_parser("measure", help="measure lines against a reference of known length")
    i.add_argument("file")
    i.add_argument("--ref", required=True, help="x0,y0,x1,y1:LENGTHmm, a line of known length")
    i.add_argument("--line", action="append", help="x0,y0,x1,y1[:label] to measure (repeatable)")
    i.add_argument("-o", "--output")
    i = isub.add_parser("rectify", help="undo perspective using a sheet of paper or any rectangle of known size")
    i.add_argument("file")
    i.add_argument("--size", type=_size_mm, default="a4", help="a4, a5, a3, letter or WIDTHxHEIGHT in mm")
    i.add_argument("--corners", help="x,y x4 of the rectangle corners in px; omit to detect the sheet automatically")
    i.add_argument("--px-per-mm", type=float, default=10.0)
    i.add_argument("-o", "--output")
    i.add_argument("--json", action="store_true")
    i = isub.add_parser("contour", help="trace dark shapes on a light background, or the shapes of an SVG, into polygons in mm (JSON, SVG, overlay PNG)")
    i.add_argument("file")
    i.add_argument("-o", "--output", help="output base path without extension")
    i.add_argument("--px-per-mm", type=float, help="scale of the image (from rectify); without it coordinates are px")
    i.add_argument("--threshold", type=int, help="0-255 gray level; default automatic (Otsu)")
    i.add_argument("--invert", action="store_true", help="trace light shapes on a dark background")
    i.add_argument("--simplify", type=float, default=0.2, help="polygon tolerance in mm (1.5 px without --px-per-mm)")
    i.add_argument("--min-area", type=float, default=4.0, help="ignore shapes smaller than this in mm²")
    i.add_argument("--margin", type=int, default=0, help="ignore a border of this many px (paper edges, shadows)")
    i.add_argument("--width", type=float, help="SVG input: scale so the drawing is this wide in mm")
    i.add_argument("--height", type=float, help="SVG input: scale so the drawing is this tall in mm")
    i.add_argument("--svg-mode", choices=["silhouette", "dark"], default="silhouette",
                   help="SVG input: silhouette = every filled shape as one outline; dark = only dark areas (details, inner lines)")
    s.set_defaults(fn=cmd_image)

    library.add_parser(sub)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args) or 0
    except (api.ApiError, PrintablesError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
