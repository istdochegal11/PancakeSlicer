import hashlib
import logging
import os
import posixpath
import re
import shutil
import threading
import time
import xml.parsers.expat
import zipfile
from array import array
from concurrent.futures import Future
from xml.etree import ElementTree

from orca.host._model import IDENTITY, Model, ModelInstance, ModelObject, ModelVolume, TriangleMesh, mat_mul, volume_type_from_string

log = logging.getLogger("pluginhost")

ROOT_MODEL = "3D/3dmodel.model"
MODEL_TTL = 5.0
MODEL_MAX_AGE = 600.0
EXPORT_TIMEOUT = 120
MAX_UNPACKED = 2 << 30
PAINT = {"paint_supports": "supports", "paint_seam": "seam", "paint_color": "color", "paint_fuzzy_skin": "fuzzy_skin",
         "slic3rpe:custom_supports": "supports", "slic3rpe:custom_seam": "seam", "slic3rpe:mmu_segmentation": "color"}
VOLUME_META = {"name", "volume_type", "part_type", "precise_seam_type", "matrix", "mesh_shared", "source_file", "source_object_id",
               "source_volume_id", "source_offset_x", "source_offset_y", "source_offset_z", "source_in_inches", "source_in_meters",
               "texture_displacement"}
EMPTY_PROJECT = re.compile(r"(?i)nothing|empty|no objects?\b")


def parse_3mf_matrix(text):
    parts = (text or "").split()
    if len(parts) != 12:
        return IDENTITY
    try:
        v = [float(p) for p in parts]
    except ValueError:
        return IDENTITY
    m = [0.0] * 16
    i = 0
    for c in range(4):
        for r in range(3):
            m[r * 4 + c] = v[i]
            i += 1
    m[15] = 1.0
    return tuple(m)


def _local(name):
    return name.rsplit(":", 1)[-1]


def _attr(attrs, name):
    if name in attrs:
        return attrs[name]
    for key, value in attrs.items():
        if key.rsplit(":", 1)[-1] == name:
            return value
    return None


def _norm(path):
    path = (path or "").replace("\\", "/").lstrip("/")
    return posixpath.normpath(path) if path else ""


_SPACES = bytes.maketrans(b'=\t\r\n', b'    ')
# x, y and z become the markers 1, 2 and 3 so every vertex proves its attribute order
_VERTEX_TABLE = bytes.maketrans(b'xyz=\t\r\n', b'123    ')
_EXTRA_ATTR = re.compile(rb'\s(?!v[123]=)[\w:.-]+="[^"]*"')
_PAINT_ATTR = re.compile(rb'\s(' + b"|".join(re.escape(k.encode()) for k in PAINT) + rb')="[^"]')


def _triangles(tb, nt, nv, np):
    # <triangle v1="0" v2="1" v3="2"/> -> " 1 0 2 1 3 2": attribute digit, then index
    try:
        t = np.fromstring(tb.translate(_SPACES, b'<>/"triangelv'), dtype=np.int64, sep=" ")
    except ValueError:
        return None
    if t.size != 6 * nt:
        return None
    names, t = t[0::2].reshape(-1, 3), t[1::2]
    if not (names == (1, 2, 3)).all() or t.min() < 0 or t.max() >= nv:
        return None
    return t


def _fast_mesh(block, np):
    """Vertices and triangles of one <mesh> body via numpy, or None when the layout is unusual (expat handles it then)."""
    vs, ve = block.find(b"<vertices"), block.find(b"</vertices>")
    ts, te = block.find(b"<triangles"), block.find(b"</triangles>")
    if min(vs, ve, ts, te) < 0 or not ve < ts:
        return None
    vb, tb = block[block.index(b">", vs) + 1:ve], block[block.index(b">", ts) + 1:te]
    nv, nt = vb.count(b"<vertex"), tb.count(b"<triangle")
    # only <vertices>, <triangles>, their closing tags and one tag per vertex and triangle: anything else
    # (comments, CDATA, other elements, a <mesh> that was really inside a comment) goes to the slow path
    if not nv or not nt or block.count(b"<") != nv + nt + 4:
        return None
    paint = set()
    if b"paint_" in tb or b"slic3rpe:" in tb:
        paint = {PAINT[m.decode()] for m in set(_PAINT_ATTR.findall(tb))}
        tb = _EXTRA_ATTR.sub(b"", tb)
    try:
        # <vertex x="4" y="5" z="6"/> -> " 1 4 2 5 3 6": attribute marker, then value. "vertex" goes first so the
        # e of exponents can stay; numpy reads each value as a double and rounds it to float32 like the slow path
        v = np.fromstring(vb.replace(b"<vertex", b" ").translate(_VERTEX_TABLE, b'"/>'), dtype=np.float32, sep=" ")
    except ValueError:
        return None
    if v.size != 6 * nv:
        return None
    names, v = v[0::2].reshape(-1, 3), v[1::2]
    if not (names == (1, 2, 3)).all():
        return None
    t = _triangles(tb, nt, nv, np)
    if t is None:
        t = _triangles(_EXTRA_ATTR.sub(b"", tb), nt, nv, np)
        if t is None:
            return None
    va, ta = array("f"), array("i")
    va.frombytes(v.astype("<f4").tobytes())
    ta.frombytes(t.astype("<i4").tobytes())
    return va, ta, paint


class _ModelFile:
    def __init__(self, name):
        self.name = name
        self.objects = {}
        self.items = []
        self.metadata = {}
        self._obj = None
        self._meta = None
        self._text = []
        self._meshes = []

    def _prefetch(self, data):
        try:
            import numpy as np
        except ImportError:
            return data
        out, pos, search = [], 0, 0
        while True:
            start = data.find(b"<mesh", search)
            if start < 0:
                break
            search = start + 5
            if data[start + 5:start + 6] not in (b">", b" ", b"\t", b"\r", b"\n"):
                continue
            body = data.find(b">", start) + 1
            if body <= 0:
                break
            if data[body - 2:body - 1] == b"/":
                continue
            end = data.find(b"</mesh>", body)
            if end < 0:
                break
            block = data[body:end]
            digest = hashlib.blake2b(block, digest_size=16).digest()
            parsed = _fast_mesh(block, np)
            if parsed is None:
                out.append(data[pos:end + 7])
            else:
                self._meshes.append((parsed, digest))
                out.append(data[pos:start])
                out.append(b'<mesh pancake_mesh="%d"/>' % (len(self._meshes) - 1))
            pos = search = end + 7
        if not self._meshes:
            return data
        out.append(data[pos:])
        return b"".join(out)

    def parse(self, data):
        data = self._prefetch(data)
        p = xml.parsers.expat.ParserCreate()
        p.buffer_text = True
        p.StartElementHandler = self._start
        p.EndElementHandler = self._end
        p.CharacterDataHandler = self._chars
        p.Parse(data, True)

    def _start(self, name, attrs):
        obj = self._obj
        if obj is not None and ":" in name and name.rsplit(":", 1)[1] in ("vertex", "triangle"):
            name = name.rsplit(":", 1)[1]
        if name == "vertex" and obj is not None:
            obj["v"].extend((float(attrs.get("x", 0)), float(attrs.get("y", 0)), float(attrs.get("z", 0))))
            return
        if name == "triangle" and obj is not None:
            obj["t"].extend((int(attrs.get("v1", 0)), int(attrs.get("v2", 0)), int(attrs.get("v3", 0))))
            if len(attrs) > 3:
                for key in attrs:
                    kind = PAINT.get(key)
                    if kind and attrs[key]:
                        obj["paint"].add(kind)
            return
        name = _local(name)
        if name == "mesh" and obj is not None and "pancake_mesh" in attrs:
            (v, t, paint), digest = self._meshes[int(attrs["pancake_mesh"])]
            obj["v"], obj["t"], obj["digest"] = v, t, digest
            obj["paint"] |= paint
            return
        if name == "object":
            oid = int(_attr(attrs, "id") or 0)
            self._obj = {"id": oid, "name": attrs.get("name", ""), "pid": attrs.get("pid"), "v": array("f"), "t": array("i"), "paint": set(), "components": []}
            self.objects[oid] = self._obj
        elif name == "component" and obj is not None:
            path = _norm(_attr(attrs, "path")) or self.name
            obj["components"].append((path, int(attrs.get("objectid", 0)), parse_3mf_matrix(attrs.get("transform"))))
        elif name == "item":
            path = _norm(_attr(attrs, "path")) or self.name
            printable = attrs.get("printable")
            self.items.append((path, int(attrs.get("objectid", 0)), parse_3mf_matrix(attrs.get("transform")), True if printable is None else bool(int(printable or 0))))
        elif name == "metadata" and obj is None:
            self._meta = attrs.get("name", "")
            self._text = []

    def _end(self, name):
        name = _local(name)
        if name == "object":
            self._obj = None
        elif name == "metadata" and self._meta is not None:
            self.metadata[self._meta] = "".join(self._text)
            self._meta = None

    def _chars(self, text):
        if self._meta is not None:
            self._text.append(text)


def _settings(data):
    objects, assemble = {}, {}
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return objects, assemble
    for obj in root.iter("object"):
        try:
            oid = int(obj.get("id", "0"))
        except ValueError:
            continue
        meta = [(m.get("key", ""), m.get("value", "")) for m in obj.findall("metadata") if m.get("key")]
        volumes = []
        for part in list(obj.findall("part")) + list(obj.findall("volume")):
            try:
                sub = int(part.get("id", "-1"))
            except ValueError:
                sub = -1
            stat = part.find("mesh_stat")
            errors = 0
            if stat is not None:
                for key in ("edges_fixed", "degenerate_facets", "facets_removed", "facets_reversed", "backwards_edges"):
                    try:
                        errors += int(stat.get(key, "0"))
                    except ValueError:
                        pass
            volumes.append({"id": sub, "subtype": part.get("subtype", ""), "metadata": [(m.get("key", ""), m.get("value", "")) for m in part.findall("metadata") if m.get("key")], "errors": errors})
        objects[oid] = {"metadata": meta, "volumes": volumes}
    for item in root.iter("assemble_item"):
        try:
            key = (int(item.get("object_id", "0")), int(item.get("instance_id", "0")))
        except ValueError:
            continue
        offset = [0.0, 0.0, 0.0]
        parts = (item.get("offset") or "").split()
        if len(parts) == 3:
            try:
                offset = [float(p) for p in parts]
            except ValueError:
                pass
        assemble[key] = (parse_3mf_matrix(item.get("transform")), offset)
    return objects, assemble


def _indexed_objects(data, tag_check):
    out = set()
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return out
    for obj in root.iter("object"):
        try:
            idx = int(obj.get("id", "0"))
        except ValueError:
            continue
        if idx > 0 and tag_check(obj):
            out.add(idx)
    return out


def _is_cut(obj):
    cut = obj.find("cut_id")
    return cut is not None and cut.get("id", "0") not in ("", "0")


def parse_3mf(path, plate_index=0):
    with zipfile.ZipFile(path) as zf:
        names = {n.lower(): n for n in zf.namelist()}
        unpacked_left = [MAX_UNPACKED]

        def read(name):
            real = names.get(_norm(name).lower())
            if not real:
                return None
            if zf.getinfo(real).file_size > unpacked_left[0]:
                raise ValueError(f"{os.path.basename(path)} unpacks to more than {MAX_UNPACKED >> 20} MB")
            with zf.open(real) as fh:
                data = fh.read(unpacked_left[0] + 1)
            if len(data) > unpacked_left[0]:
                raise ValueError(f"{os.path.basename(path)} unpacks to more than {MAX_UNPACKED >> 20} MB")
            unpacked_left[0] -= len(data)
            return data

        start = ROOT_MODEL
        rels = read("_rels/.rels")
        if rels:
            try:
                for rel in ElementTree.fromstring(rels).iter():
                    if _local(rel.tag.rsplit("}", 1)[-1]) == "Relationship" and rel.get("Type", "").endswith("/3dmodel") and rel.get("Target"):
                        start = _norm(rel.get("Target"))
                        break
            except ElementTree.ParseError:
                pass
        files = {}

        def model_file(name):
            name = _norm(name)
            if name not in files:
                data = read(name)
                mf = _ModelFile(name)
                if data is not None:
                    mf.parse(data)
                files[name] = mf
            return files[name]

        root = model_file(start)
        if not root.objects and not root.items:
            raise ValueError(f"{os.path.basename(path)} has no 3D model")
        settings_data = read("Metadata/model_settings.config")
        settings, assemble = _settings(settings_data) if settings_data else ({}, {})
        cut_data = read("Metadata/cut_information.xml")
        cut = _indexed_objects(cut_data, _is_cut) if cut_data else set()
        layering = set()
        ranges = read("Metadata/layer_config_ranges.xml")
        if ranges:
            layering |= _indexed_objects(ranges, lambda o: o.find("range") is not None)
        heights = read("Metadata/layer_heights_profile.txt")
        if heights:
            for line in heights.decode("utf-8", "replace").splitlines():
                m = re.match(r"\s*object_id\s*=\s*(\d+)\s*\|(.*)", line)
                if m and m.group(2).strip():
                    layering.add(int(m.group(1)))

        def lookup(key):
            return model_file(key[0]).objects.get(key[1])

        entries, order = {}, []
        for item_path, oid, matrix, printable in root.items:
            key = (item_path, oid)
            if lookup(key) is None:
                continue
            if key not in entries:
                entries[key] = []
                order.append(key)
            entries[key].append((matrix, printable))

        meshes, shared = {}, {}

        def mesh_of(key):
            if key not in meshes:
                obj = lookup(key)
                digest = obj.get("digest")
                mesh = shared.get(digest) if digest else None
                if mesh is None:
                    mesh = TriangleMesh(obj["v"], obj["t"])
                    mesh.flip_if_negative()
                    if digest:
                        shared[digest] = mesh
                meshes[key] = mesh
            return meshes[key]

        objects = []
        for index, key in enumerate(order):
            top = lookup(key)
            subs, queue, budget = [], [(key, IDENTITY)], 100000
            while queue and budget > 0:
                current, trafo = queue.pop(0)
                obj = lookup(current)
                if obj is None:
                    continue
                if obj["components"]:
                    budget -= len(obj["components"])
                    for c_path, c_id, c_matrix in obj["components"]:
                        queue.append(((c_path, c_id), mat_mul(trafo, c_matrix)))
                elif len(obj["t"]):
                    subs.append((current, trafo))
            meta = settings.get(key[1]) if key[0] == start else None
            name, module, config = "", "", {}
            if meta is not None:
                for k, v in meta["metadata"]:
                    if k == "name":
                        name = v
                    elif k == "module":
                        module = v
                    else:
                        config[k] = v
                volume_meta = meta["volumes"]
            else:
                name = top.get("name") or f"Object_{index + 1}"
                volume_meta = []
            volumes, renamed, input_file = [], 0, ""
            for pos, (sub_key, trafo) in enumerate(subs):
                sub_id = sub_key[1]
                vm = volume_meta[pos] if pos < len(volume_meta) and volume_meta[pos]["id"] == sub_id else next((v for v in volume_meta if v["id"] == sub_id), None)
                vtype = volume_type_from_string(vm["subtype"]) if vm else volume_type_from_string("")
                vname, vconfig = "", {}
                for k, v in (vm["metadata"] if vm else []):
                    if k == "name":
                        vname = v
                    elif k in ("volume_type", "part_type"):
                        vtype = volume_type_from_string(v)
                    elif k == "source_file" and not input_file:
                        input_file = v
                    elif k in VOLUME_META or k.startswith("precise_seam_config:"):
                        continue
                    else:
                        vconfig[k] = v
                if not vname:
                    vname = name + (f"_{renamed + 1}" if renamed else "")
                    renamed += 1
                volumes.append(ModelVolume(vname, vtype, mesh_of(sub_key), trafo, vconfig, lookup(sub_key)["paint"], vm["errors"] if vm else 0))
            instances = []
            for inst_index, (matrix, printable) in enumerate(entries[key]):
                asm = assemble.get((key[1], inst_index)) if key[0] == start else None
                instances.append(ModelInstance(matrix, printable, asm[0] if asm else None, asm[1] if asm else (0.0, 0.0, 0.0)))
            objects.append(ModelObject(name, volumes, instances, config, module, input_file, True, (index + 1) in cut, (index + 1) in layering))
        return Model(objects, plate_index, root.metadata.get("Designer", ""), 0)


def _safe_name(text, fallback):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(text or "")).strip(" .")
    return text[:120] or fallback


class Projects:
    def __init__(self, backend):
        self.backend = backend
        self._lock = threading.Lock()
        self._export = None
        self._model_future = None
        self._model = None
        self._latest = None

    def _place(self, result):
        src = result.get("path") or ""
        if not src or not os.path.isfile(src):
            raise RuntimeError("the project export did not produce a file")
        project = result.get("project") or {}
        root = self.backend.paths.root
        if project.get("id"):
            folder = os.path.join(root, "projects", _safe_name(project["id"], "project"))
            dest = os.path.join(folder, _safe_name(project.get("name"), "Untitled") + ".3mf")
        else:
            folder = os.path.join(self.backend.paths.run, "project")
            dest = os.path.join(folder, "Untitled.3mf")
        os.makedirs(folder, exist_ok=True)
        if os.path.realpath(src) != os.path.realpath(dest):
            tmp = dest + f".{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                os.replace(src, tmp)
            except OSError:
                shutil.copyfile(src, tmp)
            os.replace(tmp, dest)
        for other in os.listdir(folder):
            full = os.path.join(folder, other)
            if full != dest and other.lower().endswith(".3mf"):
                try:
                    os.remove(full)
                except OSError:
                    pass
        return {**result, "path": dest, "project": project}

    def _run_export(self, fut):
        try:
            result = self.backend.channel.request("project.export", {}, timeout=EXPORT_TIMEOUT) or {}
            placed = self._place(result)
            with self._lock:
                self._latest = (time.monotonic(), placed)
            fut.set_result(placed)
        except BaseException as exc:
            fut.set_exception(exc if isinstance(exc, Exception) else RuntimeError(str(exc)))
        finally:
            with self._lock:
                if self._export is fut:
                    self._export = None

    def export_future(self):
        with self._lock:
            fut = self._export
            if fut is None:
                fut = Future()
                self._export = fut
                threading.Thread(target=self._run_export, args=(fut,), name="project-export", daemon=True).start()
        return fut

    def export(self):
        try:
            return self.backend.ui.wait(self.export_future(), EXPORT_TIMEOUT + 10)
        except TimeoutError:
            raise RuntimeError("PancakeSlicer did not export the project in time")

    def export_copy(self, path):
        try:
            result = self.export()
        except Exception as exc:
            raise RuntimeError(f"Failed to write {path}: {exc}")
        try:
            folder = os.path.dirname(os.path.abspath(path))
            if folder:
                os.makedirs(folder, exist_ok=True)
            shutil.copyfile(result["path"], path)
        except OSError as exc:
            raise RuntimeError(f"Failed to write {path}: {exc}")

    def project_path(self):
        project = self.backend.current().get("project") or {}
        if not project.get("id"):
            return ""
        with self._lock:
            latest = self._latest
        if latest and (latest[1].get("project") or {}).get("id") == project["id"] and os.path.isfile(latest[1]["path"]):
            return latest[1]["path"]
        try:
            result = self.export()
        except Exception as exc:
            log.info("project_path(): export failed: %s", exc)
            return ""
        return result["path"] if (result.get("project") or {}).get("id") == project["id"] else ""

    def _doc_key(self):
        current = self.backend.current()
        seq = current.get("seq")
        if not seq:
            return None
        return seq

    def _build_model(self, fut):
        key = self._doc_key()
        try:
            try:
                result = self.export_future().result(EXPORT_TIMEOUT + 10)
            except Exception as exc:
                if EMPTY_PROJECT.search(str(exc)):
                    model = Model([], self._plate(None))
                else:
                    raise
            else:
                started = time.monotonic()
                model = parse_3mf(result["path"], self._plate(result))
                log.info("model(): %d objects from %s in %.2fs", model.object_count(), os.path.basename(result["path"]), time.monotonic() - started)
            with self._lock:
                self._model = (time.monotonic(), model, key)
            fut.set_result(model)
        except BaseException as exc:
            fut.set_exception(exc if isinstance(exc, Exception) else RuntimeError(str(exc)))
        finally:
            with self._lock:
                if self._model_future is fut:
                    self._model_future = None

    def _plate(self, result):
        plate = self.backend.current().get("plate")
        if plate is None and result:
            plate = result.get("plate")
        try:
            return int(plate or 0)
        except (TypeError, ValueError):
            return 0

    def model(self):
        key = self._doc_key()
        with self._lock:
            if self._model:
                built, model, built_key = self._model
                age = time.monotonic() - built
                fresh = age < MODEL_TTL if key is None else key == built_key and age < MODEL_MAX_AGE
                if fresh:
                    return model
            fut = self._model_future
            if fut is None:
                fut = Future()
                self._model_future = fut
                threading.Thread(target=self._build_model, args=(fut,), name="project-model", daemon=True).start()
        try:
            return self.backend.ui.wait(fut, EXPORT_TIMEOUT + 60)
        except TimeoutError:
            raise RuntimeError("PancakeSlicer did not export the project in time")
