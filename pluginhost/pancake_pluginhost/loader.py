import email.parser
import hashlib
import importlib
import json
import os
import re
import shutil
import sys
import tomllib
import traceback
import zipfile

import orca
from orca import _runtime

from . import deps

PEP723 = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$")
RESERVED = ("plugin_data", "_subscribed")


class Paths:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.orca = os.path.join(self.root, "OrcaSlicer")
        self.plugins = os.path.join(self.orca, "orca_plugins")
        self.log = os.path.join(self.orca, "log")
        self.run = os.path.join(self.root, "run")
        for d in (self.plugins, os.path.join(self.plugins, "plugin_data"), os.path.join(self.orca, "system"), self.log, self.run,
                  os.path.join(self.orca, "user", "default", "_local"), os.path.join(self.orca, "user", "default", "filament"),
                  os.path.join(self.orca, "user", "default", "process"), os.path.join(self.orca, "user", "default", "machine")):
            os.makedirs(d, exist_ok=True)


class Plugin:
    def __init__(self, folder, entry, kind):
        self.folder = folder
        self.entry = entry
        self.kind = kind
        self.key = os.path.splitext(os.path.basename(entry))[0] if entry else os.path.basename(folder)
        self.name = self.key
        self.version = ""
        self.description = ""
        self.author = ""
        self.dependencies = []
        self.package = ""
        self.status = "Inactive"
        self.error = ""
        self.capabilities = []
        self.enabled = {}
        self.pipeline = {}
        self.permissions = {}
        self.module_name = ""
        self.sys_paths = []
        self.modules = []

    def public(self):
        caps = []
        for c in self.capabilities:
            name = c.get_name()
            caps.append({"name": name, "type": c.get_type().name, "enabled": self.enabled.get(name, True), "has_config_ui": _safe_bool(c.has_config_ui),
                         "pipeline_active": self.pipeline.get(name, False) if isinstance(c, orca.slicing.SlicingPipelineCapabilityBase) else False})
        return {"key": self.key, "folder": os.path.basename(self.folder), "name": self.name, "version": self.version, "description": self.description, "author": self.author,
                "status": self.status, "error": self.error, "permissions": self.permissions, "dependencies": self.dependencies, "capabilities": caps}

    def capability(self, name):
        return next((c for c in self.capabilities if c.get_name() == name), None)

    def _state(self):
        return read_state(self)

    def set_enabled(self, name, enabled):
        self.enabled[name] = bool(enabled)
        state = read_state(self)
        state.setdefault("enabled", {})[name] = bool(enabled)
        write_state(self, state)

    def set_pipeline_active(self, name, active):
        self.pipeline[name] = bool(active)
        state = read_state(self)
        state.setdefault("pipeline", {})[name] = bool(active)
        write_state(self, state)


def _safe_bool(fn):
    try:
        return bool(fn())
    except Exception:
        return False


def parse_pep723(text):
    blocks = [m for m in PEP723.finditer(text) if m.group("type") == "script"]
    if len(blocks) != 1:
        return {}
    content = "".join(line[2:] if line.startswith("# ") else line[1:] for line in blocks[0].group("content").splitlines(keepends=True))
    return tomllib.loads(content)


def wheel_metadata(path):
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        dist = sorted({n.split("/")[0] for n in names if n.count("/") == 1 and n.split("/")[0].endswith(".dist-info")})
        if len(dist) != 1:
            raise ValueError("wheel must contain exactly one .dist-info folder")
        for need in ("METADATA", "WHEEL", "RECORD"):
            if f"{dist[0]}/{need}" not in names:
                raise ValueError(f"wheel is missing {need}")
        meta = email.parser.Parser().parsestr(zf.read(f"{dist[0]}/METADATA").decode("utf-8"))
        top = f"{dist[0]}/top_level.txt"
        top_names = zf.read(top).decode("utf-8").split() if top in names else []
        package = meta.get("Import-Name") or (top_names[0] if top_names else "") or re.sub(r"[-.]+", "_", meta.get("Name", "")).lower()
        if not package:
            raise ValueError("wheel names no importable package")
        return meta, package


def _normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def find_entry(folder):
    files = [f for f in os.listdir(folder) if os.path.isfile(os.path.join(folder, f)) and not f.startswith(".")]
    py = [f for f in files if f.endswith(".py")]
    whl = [f for f in files if f.endswith(".whl")]
    if len(py) == 1:
        return os.path.join(folder, py[0]), "py"
    if py:
        return None, None
    if len(whl) == 1:
        return os.path.join(folder, whl[0]), "whl"
    wanted = _normalized(os.path.basename(folder))
    for f in whl:
        try:
            meta, _ = wheel_metadata(os.path.join(folder, f))
        except Exception:
            continue
        if _normalized(meta.get("Name", "")) == wanted:
            return os.path.join(folder, f), "whl"
    return None, None


def discover(paths):
    found = []
    for name in sorted(os.listdir(paths.plugins)):
        folder = os.path.join(paths.plugins, name)
        if not os.path.isdir(folder) or name.startswith(".") or name.startswith("__") or name in RESERVED:
            continue
        entry, kind = find_entry(folder)
        plugin = Plugin(folder, entry, kind)
        if entry is None:
            plugin.status = "Error"
            plugin.error = "The plugin folder must contain exactly one .py or .whl entry file"
            found.append(plugin)
            continue
        try:
            if kind == "py":
                with open(entry, encoding="utf-8") as fh:
                    meta = parse_pep723(fh.read())
                info = (meta.get("tool") or {}).get("orcaslicer", {}).get("plugin", {})
                plugin.name = info.get("name") or plugin.key
                plugin.version = str(info.get("version", ""))
                plugin.description = info.get("description", "")
                plugin.author = info.get("author", "")
                plugin.dependencies = list(meta.get("dependencies") or [])
                if not info.get("name") or not info.get("version"):
                    raise ValueError("the PEP 723 block needs [tool.orcaslicer.plugin] name and version")
            else:
                meta, package = wheel_metadata(entry)
                plugin.name = meta.get("Name") or plugin.key
                plugin.version = meta.get("Version", "")
                plugin.description = meta.get("Summary", "")
                plugin.author = meta.get("Author", "")
                plugin.dependencies = meta.get_all("Requires-Dist") or []
                plugin.package = package
        except Exception as exc:
            plugin.status = "Error"
            plugin.error = f"Plugin metadata: {exc}"
        found.append(plugin)
    keys = {}
    for p in found:
        keys.setdefault(p.key, []).append(p)
    for key, same in keys.items():
        for p in same[1:]:
            p.status = "Error"
            p.error = f"Another plugin already uses the key {key}"
    return found


def read_state(plugin):
    try:
        with open(os.path.join(plugin.folder, ".install_state.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(plugin, state):
    path = os.path.join(plugin.folder, ".install_state.json")
    tmp = path + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, path)


def safe_extract(wheel, target):
    with open(wheel, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    marker = os.path.join(target, ".wheel-sha256")
    try:
        with open(marker, encoding="utf-8") as fh:
            if fh.read().strip() == digest:
                return
    except OSError:
        pass
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    root = os.path.realpath(tmp)
    with zipfile.ZipFile(wheel) as zf:
        seen = set()
        infos = zf.infolist()
        if len(infos) > 20000 or sum(i.file_size for i in infos) > 1 << 30:
            raise ValueError("the wheel unpacks to more than 1 GiB or 20000 files")
        for info in infos:
            name = info.filename
            if name.startswith("/") or "\\" in name or any(part in ("..", "") for part in name.rstrip("/").split("/")):
                raise ValueError(f"unsafe path in wheel: {name}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"symlink in wheel: {name}")
            low = name.lower()
            if low in seen:
                raise ValueError(f"duplicate path in wheel: {name}")
            seen.add(low)
            dest = os.path.realpath(os.path.join(tmp, name))
            if not (dest == root or dest.startswith(root + os.sep)):
                raise ValueError(f"unsafe path in wheel: {name}")
        zf.extractall(tmp)
    with open(os.path.join(tmp, ".wheel-sha256"), "w", encoding="utf-8") as fh:
        fh.write(digest)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)


def _import(plugin, work_dir):
    before = set(sys.modules)
    deps_dir = deps.ensure(plugin, work_dir)
    if deps_dir and deps_dir not in sys.path:
        sys.path.insert(0, deps_dir)
        plugin.sys_paths.append(deps_dir)
    if plugin.kind == "py":
        folder = os.path.dirname(plugin.entry)
        modname = plugin.key
    else:
        folder = os.path.join(plugin.folder, "__whl_extracted__", plugin.package)
        safe_extract(plugin.entry, folder)
        modname = plugin.package
    for dep in sorted(f for f in os.listdir(plugin.folder) if f.endswith(".whl") and os.path.join(plugin.folder, f) != plugin.entry):
        dep_dir = os.path.join(plugin.folder, "__whl_extracted__", dep[:-4])
        safe_extract(os.path.join(plugin.folder, dep), dep_dir)
        if dep_dir not in sys.path:
            sys.path.insert(0, dep_dir)
            plugin.sys_paths.append(dep_dir)
    if folder not in sys.path:
        sys.path.insert(0, folder)
        plugin.sys_paths.append(folder)
    plugin.module_name = modname
    for name in [m for m in sys.modules if m == modname or m.startswith(modname + ".")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    roots = [os.path.realpath(plugin.folder)]
    try:
        return importlib.import_module(modname)
    finally:
        owned = []
        for name in [m for m in sys.modules if m not in before]:
            path = getattr(sys.modules.get(name), "__file__", None) or ""
            real = os.path.realpath(path) if path else ""
            if name == modname or name.startswith(modname + ".") or any(real.startswith(r + os.sep) for r in roots):
                owned.append(name)
        plugin.modules = owned


def unload(plugin, backend):
    for cap in plugin.capabilities:
        if plugin.enabled.get(cap.get_name(), True):
            backend.safe_invoke(plugin.key, "on_unload", cap.on_unload)
    backend.unregister_plugin(plugin.key)
    backend.plugins.pop(plugin.key, None)
    plugin.capabilities = []
    for name in plugin.modules:
        sys.modules.pop(name, None)
    for path in plugin.sys_paths:
        while path in sys.path:
            sys.path.remove(path)
    plugin.modules, plugin.sys_paths = [], []
    plugin.status = "Inactive"


def load(plugin, backend):
    if plugin.status == "Error":
        return plugin
    with _runtime.load_lock:
        return _load_locked(plugin, backend)


def _load_locked(plugin, backend):
    plugin.status = "Loading"
    plugin.error = ""
    key = plugin.key
    _runtime.set_active_key(key)
    token = _runtime.current_plugin.set(key)
    loaded = []
    try:
        with _runtime.lock:
            _runtime.pending_package.pop(key, None)
            _runtime.pending_capabilities.pop(key, None)
            _runtime.pending_permissions.pop(key, None)
        _import(plugin, backend.paths.run)
        with _runtime.lock:
            package_cls = _runtime.pending_package.pop(key, None)
        if package_cls is None:
            raise RuntimeError("Plugin did not register a package class; decorate it with @orca.plugin")
        package_cls().register_capabilities()
        with _runtime.lock:
            classes = _runtime.pending_capabilities.pop(key, [])
            requested = _runtime.pending_permissions.pop(key, None)
        state = read_state(plugin)
        if requested:
            state["permissions"] = requested
            plugin.permissions = requested
        if not classes:
            raise RuntimeError("Plugin registered no capabilities")
        seen = set()
        caps = []
        for cls in classes:
            cap = cls()
            cap._orca_plugin_key = key
            name = cap.get_name()
            if not isinstance(name, str) or not name or ";" in name:
                raise RuntimeError(f"Invalid capability name {name!r}")
            ident = (int(cap.get_type()), name)
            if ident in seen:
                raise RuntimeError(f"Duplicate capability {name!r}")
            seen.add(ident)
            caps.append(cap)
        enabled = state.get("enabled", {})
        pipeline = state.get("pipeline", {})
        plugin.capabilities = caps
        plugin.enabled = {c.get_name(): bool(enabled.get(c.get_name(), True)) for c in caps}
        plugin.pipeline = {c.get_name(): bool(pipeline.get(c.get_name(), False)) for c in caps if isinstance(c, orca.slicing.SlicingPipelineCapabilityBase)}
        state["enabled"], state["pipeline"], state["version"] = plugin.enabled, plugin.pipeline, plugin.version
        write_state(plugin, state)
        for cap in caps:
            if plugin.enabled[cap.get_name()]:
                cap.on_load()
                loaded.append(cap)
        backend.plugins[key] = plugin
        for cap in caps:
            if isinstance(cap, orca.pages.PagesPluginCapabilityBase):
                backend.register_page(f"{key}::{cap.get_name()}", key, cap)
            if isinstance(cap, orca.printer_agent.PrinterAgentBase) and plugin.enabled[cap.get_name()]:
                backend.register_agent(key, cap)
        plugin.status = "Activated"
    except Exception:
        for cap in reversed(loaded):
            backend.safe_invoke(key, "on_unload", cap.on_unload)
        backend.unregister_plugin(key)
        backend.plugins.pop(key, None)
        plugin.capabilities = []
        plugin.status = "Error"
        plugin.error = traceback.format_exc()[-6000:]
        for name in plugin.modules:
            sys.modules.pop(name, None)
        for path in plugin.sys_paths:
            while path in sys.path:
                sys.path.remove(path)
        plugin.modules, plugin.sys_paths = [], []
    finally:
        _runtime.set_active_key("")
        _runtime.current_plugin.reset(token)
    return plugin


def link_system_profiles(paths, profiles):
    if not profiles or not os.path.isdir(profiles):
        return 0
    system = os.path.join(paths.orca, "system")
    os.makedirs(system, exist_ok=True)
    profiles = os.path.abspath(profiles)
    wanted = {}
    for name in sorted(os.listdir(profiles)):
        full = os.path.join(profiles, name)
        if name.endswith(".json") and not name.startswith(".") and os.path.isfile(full):
            wanted[name] = full
            if os.path.isdir(full[:-5]):
                wanted[name[:-5]] = full[:-5]
    for name in os.listdir(system):
        link = os.path.join(system, name)
        if os.path.islink(link) and name not in wanted and os.readlink(link).startswith(profiles + os.sep):
            os.remove(link)
    made = 0
    for name, target in wanted.items():
        link = os.path.join(system, name)
        if os.path.islink(link):
            if os.readlink(link) == target:
                continue
            os.remove(link)
        elif os.path.exists(link):
            continue
        os.symlink(target, link)
        made += 1
    return made
