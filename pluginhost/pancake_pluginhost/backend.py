import itertools
import json
import logging
import os
import re
import threading
import traceback
from concurrent.futures import Future

import orca
from orca import _runtime

from .world import Options, WorldView, escape_strings, unescape_strings

log = logging.getLogger("pluginhost")

BUTTONS = {"ok": ["ok"], "ok_cancel": ["ok", "cancel"], "yes_no": ["yes", "no"], "yes_no_cancel": ["yes", "no", "cancel"]}
NO_CLIENT = {"ok": "ok", "ok_cancel": "cancel", "yes_no": "no", "yes_no_cancel": "cancel"}
ICONS = ("info", "warning", "error", "question")
DIALOG_TIMEOUT = 15 * 60


class Surface:
    def __init__(self, sid, kind, plugin_key, html, title, width, height, on_message, on_close, on_submit, modal, dock):
        self.id = sid
        self.kind = kind
        self.plugin_key = plugin_key
        self.html = html
        self.title = title
        self.width = width
        self.height = height
        self.on_message = on_message
        self.on_close = on_close
        self.on_submit = on_submit
        self.modal = modal
        self.dock = dock
        self.open = True

    def public(self):
        return {"id": self.id, "kind": self.kind, "plugin": self.plugin_key, "title": self.title, "width": self.width, "height": self.height, "modal": self.modal, "dock": self.dock}


class Backend:
    def __init__(self, paths, catalog, ui, channel):
        self.paths = paths
        self.catalog = catalog
        self.ui = ui
        self.channel = channel
        self.plugins = {}
        self.pages = {}
        self.surfaces = {}
        self.dialogs = {}
        self.notifications = {}
        self.progress = {}
        self.clients = 0
        self._ids = itertools.count(1)
        self._lock = threading.RLock()
        self._config_lock = threading.Lock()
        self._world_lock = threading.Lock()
        self._world = None
        self._world_view = None
        self._options = Options({})
        self.edits = {"printer": {}, "process": {}, "filament": {}}

    def _next(self):
        return next(self._ids)

    def emit(self, kind, **payload):
        self.channel.notify("ui.event", {"event": {"kind": kind, **payload}})

    def log_event(self, level, plugin, text):
        self.emit("log", level=level, plugin=plugin, text=text[-4000:])

    def invoke(self, plugin_key, fn, *args):
        token = _runtime.current_plugin.set(plugin_key)
        try:
            return fn(*args)
        finally:
            _runtime.current_plugin.reset(token)

    def safe_invoke(self, plugin_key, what, fn, *args):
        try:
            return self.invoke(plugin_key, fn, *args)
        except Exception:
            text = traceback.format_exc()
            log.error("%s failed for %s\n%s", what, plugin_key, text)
            self.log_event("error", plugin_key, f"{what}: {text}")
            return None

    def set_world(self, data):
        with self._world_lock:
            if data.get("options"):
                self._options = Options(data["options"])
            self._world = data
            self._world_view = None

    def world(self):
        with self._world_lock:
            missing = self._world is None
        if missing:
            self.refresh_world()
        with self._world_lock:
            if self._world_view is None:
                self._world_view = WorldView(self._world or {}, self.catalog, self._options)
            return self._world_view

    def refresh_world(self):
        self.set_world(self.channel.request("world.get", {}, timeout=30) or {})

    def _config_path(self):
        return os.path.join(self.paths.plugins, "config.json")

    def _read_config(self):
        try:
            with open(self._config_path(), encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _cap_key(self, capability):
        return f"{int(capability.get_type())}:{capability.get_name()}"

    def capability_config(self, capability):
        key = _runtime.plugin_key_for(capability)
        with self._config_lock:
            entry = self._read_config().get(key, {}).get(self._cap_key(capability), {})
        return {"config": entry.get("config", {}), "version": entry.get("version", "")}

    def save_capability_config(self, capability, value):
        key = _runtime.plugin_key_for(capability)
        plugin = self.plugins.get(key)
        try:
            with self._config_lock:
                data = self._read_config()
                data.setdefault(key, {})[self._cap_key(capability)] = {"name": capability.get_name(), "type": capability.get_type().name, "config": value, "version": plugin.version if plugin else ""}
                tmp = self._config_path() + f".{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=1)
                os.replace(tmp, self._config_path())
            return True
        except OSError:
            return False

    def storage_dir(self, plugin_key):
        path = os.path.join(self.paths.plugins, "plugin_data", plugin_key)
        os.makedirs(path, exist_ok=True)
        return path

    def register_page(self, page_id, plugin_key, capability):
        with self._lock:
            self.pages[page_id] = {"id": page_id, "plugin": plugin_key, "capability": capability}
        capability._orca_page_id = page_id

    def unregister_plugin(self, plugin_key):
        with self._lock:
            for pid in [p for p, v in self.pages.items() if v["plugin"] == plugin_key]:
                del self.pages[pid]
            for nid in [n for n, v in self.notifications.items() if v[0] == plugin_key]:
                del self.notifications[nid]
            surfaces = [s for s in self.surfaces.values() if s.plugin_key == plugin_key and s.open]
        for s in surfaces:
            self.surface_close(s.id, fire=False)

    def post_page_message(self, capability, data):
        page_id = getattr(capability, "_orca_page_id", None)
        if page_id:
            self.emit("page_post", page=page_id, data=json.loads(json.dumps(data, default=str)))

    def page_message(self, page_id, data):
        page = self.pages.get(page_id)
        if not page:
            raise KeyError("no such page")
        self.ui.submit(self.safe_invoke, page["plugin"], "on_message", page["capability"].on_message, data)

    def open_surface(self, kind, html, title, width, height, on_message, on_close, on_submit, modal=False, dock=""):
        sid = self._next()
        surface = Surface(sid, kind, _runtime.current_plugin.get(), html, title, width, height, on_message, on_close, on_submit, modal, dock)
        with self._lock:
            self.surfaces[sid] = surface
        self.emit("surface_open", surface=surface.public())
        return sid

    def surface(self, sid):
        with self._lock:
            return self.surfaces.get(int(sid))

    def surface_post(self, sid, data):
        surface = self.surface(sid)
        if surface and surface.open:
            self.emit("surface_post", surface=sid, data=json.loads(json.dumps(data, default=str)))

    def surface_is_open(self, sid):
        surface = self.surface(sid)
        return bool(surface and surface.open)

    def surface_show(self, sid, show):
        if self.surface_is_open(sid):
            self.emit("surface_show", surface=sid, show=bool(show))

    def surface_close(self, sid, fire=True):
        with self._lock:
            surface = self.surfaces.get(int(sid))
            if not surface or not surface.open:
                return
            surface.open = False
            del self.surfaces[surface.id]
        self.emit("surface_close", surface=surface.id)
        if fire and surface.on_close:
            self.ui.submit(self.safe_invoke, surface.plugin_key, "on_close", surface.on_close)

    def surface_event(self, sid, kind, data):
        surface = self.surface(sid)
        if not surface or not surface.open:
            return
        if kind == "message" and surface.on_message:
            self.ui.submit(self.safe_invoke, surface.plugin_key, "on_message", surface.on_message, data)
        elif kind == "submit":
            self.surface_close(sid, fire=False)
            if surface.on_submit:
                self.ui.submit(self.safe_invoke, surface.plugin_key, "on_submit", surface.on_submit, data)
        elif kind == "close":
            self.surface_close(sid)

    def message_box(self, text, title="OrcaSlicer", buttons="ok", icon="info"):
        if buttons not in BUTTONS:
            buttons = "ok"
        if icon not in ICONS:
            icon = "info"
        did = self._next()
        fut = Future()
        with self._lock:
            self.dialogs[did] = (fut, buttons)
        if self.clients == 0:
            with self._lock:
                self.dialogs.pop(did, None)
            self.log_event("info", _runtime.current_plugin.get(), f"message without an open browser: {title}: {text}")
            return NO_CLIENT[buttons]
        self.emit("message_box", id=did, text=text, title=title, buttons=BUTTONS[buttons], icon=icon, plugin=_runtime.current_plugin.get())
        try:
            return self.ui.wait(fut, DIALOG_TIMEOUT)
        except TimeoutError:
            return NO_CLIENT[buttons]
        finally:
            with self._lock:
                self.dialogs.pop(did, None)
            self.emit("dialog_closed", id=did)

    def answer_dialog(self, did, answer):
        with self._lock:
            entry = self.dialogs.get(int(did))
        if entry and not entry[0].done():
            allowed = BUTTONS[entry[1]]
            entry[0].set_result(answer if answer in allowed else NO_CLIENT[entry[1]])

    def set_clients(self, count):
        self.clients = max(0, int(count))
        if self.clients == 0:
            with self._lock:
                pending = list(self.dialogs.values())
            for fut, buttons in pending:
                if not fut.done():
                    fut.set_result(NO_CLIENT[buttons])

    def notify(self, level, text, hyper_text, on_click):
        nid = self._next()
        with self._lock:
            self.notifications[nid] = (_runtime.current_plugin.get(), on_click)
            if len(self.notifications) > 200:
                for old in sorted(self.notifications)[:-200]:
                    del self.notifications[old]
        self.emit("notification", id=nid, level=level.name, text=text, hyper_text=hyper_text, clickable=on_click is not None, plugin=_runtime.current_plugin.get())

    def click_notification(self, nid):
        with self._lock:
            entry = self.notifications.get(int(nid))
        if not entry or not entry[1]:
            return {"close": True}
        fut = self.ui.submit(self.safe_invoke, entry[0], "notification on_click", entry[1])
        result = fut.result(30)
        return {"close": result is None or bool(result)}

    def progress_open(self, title, message, maximum, style):
        pid = self._next()
        with self._lock:
            self.progress[pid] = {"cancelled": False, "open": True}
        self.emit("progress", id=pid, state="open", title=title, message=message, maximum=maximum, can_abort=bool(style & orca.host.ui.PD_CAN_ABORT))
        return pid

    def progress_update(self, pid, value, message):
        p = self.progress.get(pid)
        if not p or not p["open"]:
            return False
        self.emit("progress", id=pid, state="update", value=value, message=message)
        return not p["cancelled"]

    def progress_is_open(self, pid):
        p = self.progress.get(pid)
        return bool(p and p["open"])

    def progress_cancel(self, pid):
        p = self.progress.get(int(pid))
        if p:
            p["cancelled"] = True

    def progress_close(self, pid):
        with self._lock:
            p = self.progress.pop(pid, None)
        if p and p["open"]:
            p["open"] = False
            self.emit("progress", id=pid, state="close")

    def open_url(self, url):
        url = str(url).strip()
        if not re.match(r"(?i)^https?://", url):
            if url.startswith("file://"):
                self.log_event("info", _runtime.current_plugin.get(), f"cannot open a server file in the browser: {url}")
            return
        self.emit("open_url", url=url, plugin=_runtime.current_plugin.get())

    def app_info(self):
        return {"version": "2.5.3", "build": "pancakeslicer", "mode": "editor", "language": os.environ.get("ORCA_PLUGINHOST_LANGUAGE", "en"), "app_config_version": "", "stealth_mode": False, "is_signed_in": False, "is_bambu_signed_in": False, "network_plugin_version": "", "network_plugin_error": ""}

    def plater(self):
        raise RuntimeError("orca.host.plater() is not available in PancakeSlicer")

    def model(self):
        raise RuntimeError("orca.host.model() is not available in PancakeSlicer")

    def selected_printer(self):
        return None

    def active_pipeline(self):
        names = []
        for plugin in list(self.plugins.values()):
            for cap in plugin.capabilities:
                if isinstance(cap, orca.slicing.SlicingPipelineCapabilityBase) and plugin.enabled.get(cap.get_name(), True) and plugin.pipeline.get(cap.get_name(), False):
                    names.append(cap.get_name())
        return names

    def preset_bundle(self):
        return self.world().bundle(self.edits, {"slicing_pipeline_plugin": escape_strings(self.active_pipeline())})

    def _local_root(self):
        return os.path.join(self.paths.orca, "user", "default", "_local")

    def list_local_bundles(self):
        root = self._local_root()
        out = []
        try:
            for d in sorted(os.listdir(root)):
                meta = os.path.join(root, d, "bundle_metadata.json")
                if os.path.isdir(os.path.join(root, d)) and not d.startswith(".") and os.path.isfile(meta):
                    out.append(d)
        except OSError:
            pass
        return out

    def _read_bundle(self, bundle_id):
        base = os.path.join(self._local_root(), bundle_id)
        try:
            with open(os.path.join(base, "bundle_metadata.json"), encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Local preset bundle '{bundle_id}' has no readable bundle_metadata.json: {exc}")
        if not isinstance(meta, dict) or meta.get("id") != bundle_id:
            raise RuntimeError(f"Local preset bundle '{bundle_id}' has a bundle_metadata.json for a different id")
        presets = []
        folder = os.path.join(base, "filament")
        for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(folder, fn), encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"Local preset bundle '{bundle_id}': {fn} is not valid JSON: {exc}")
            if not isinstance(data, dict):
                raise RuntimeError(f"Local preset bundle '{bundle_id}': {fn} is not a preset object")
            presets.append((data.get("name") or fn[:-5], data))
        return presets

    def reload_local_bundle(self, bundle_id):
        if bundle_id not in self.list_local_bundles():
            raise RuntimeError(f"Local preset bundle '{bundle_id}' was not found")
        presets = self._read_bundle(bundle_id)
        opts = self._options
        out = []
        for name, data in presets:
            values = {k: opts.value(k, v) for k, v in data.items() if k not in ("name", "from", "inherits", "version", "setting_id", "instantiation", "type", "is_custom_defined")}
            vendor = (unescape_strings(values.get("filament_vendor", "")) or [""])[0]
            material = (unescape_strings(values.get("filament_type", "")) or [""])[0]
            product = self.catalog.find_product(vendor, material, name)
            colour = (unescape_strings(values.get("default_filament_colour", "")) or [""])[0]
            out.append({"name": name, "product": product, "settings": values, "colour": colour})
        result = self.channel.request("library.sync_bundle", {"bundle": bundle_id, "presets": out}, timeout=60)
        self.refresh_world()
        log.info("reload_local(%s): %d presets", bundle_id, len(out))
        return result

    def _require_worker(self, what):
        if self.ui.is_ui_thread():
            raise RuntimeError(f"{what} must not be called on the UI thread; call it from a Script capability or a background thread")

    def preset_begin(self, category, slot, name):
        self._require_worker("begin_update()")
        view = self.world()
        selection_changed, assigned = False, False
        if category == "filament":
            count = len(view.slot_names)
            if not view.printer:
                raise RuntimeError("No printer is set up in PancakeSlicer yet")
            if slot < 1 or slot > count:
                raise IndexError(f"Filament slot {slot} is out of range; slot numbers are 1-based and this printer has {count} filament slot(s)")
            target = view.slot_names[slot - 1]
            if name and name == target and not view.slot_colours[slot - 1] and view.default_colour(name) and view.filament_ref(name):
                self.channel.request("library.assign_slot", {"printer": view.printer["id"], "slot": slot, "filament": view.filament_ref(name), "colour": view.default_colour(name)}, timeout=60)
                self.refresh_world()
            if name and name != target:
                ref = view.filament_ref(name)
                if ref is None:
                    raise ValueError(f'Unknown filament preset "{name}"')
                self.channel.request("library.assign_slot", {"printer": view.printer["id"], "slot": slot, "filament": ref, "colour": view.default_colour(name)}, timeout=60)
                self.refresh_world()
                target, assigned = name, True
                self.ui.submit(self.fire_lifecycle, orca.LifecycleEvent.PresetSelected, orca.LifecycleEventContext(name=name, msg="filament", index=slot - 1))
            if not target:
                raise RuntimeError(f"Filament slot {slot} has no assigned filament preset")
        elif category == "printer":
            target = view.selected_printer
            if name and name != target:
                pid = view.printer_ids.get(name)
                if not pid:
                    raise ValueError(f'Unknown printer preset "{name}"; PancakeSlicer can only switch to printers in its library')
                self.channel.request("ui.select_printer", {"printer": pid}, timeout=30)
                self.refresh_world()
                target, selection_changed = name, True
        else:
            target = view.selected_process
            if name and name != target:
                raise RuntimeError("Switching the process preset from a plugin is not supported in PancakeSlicer")
        return {"target_name": target, "selection_changed": selection_changed, "slot_assignment_changed": assigned}

    def preset_commit(self, category, slot, target, staged):
        self._require_worker("commit()")
        if not staged:
            return {"dirty": False, "shared_slots": []}
        values = dict(staged)
        view = self.world()
        if category == "filament":
            fid = view.filament_ids.get(target)
            if fid:
                self.channel.request("library.update_filament", {"id": fid, "settings": values}, timeout=60)
                self.refresh_world()
            else:
                self.edits["filament"].setdefault(target, {}).update(values)
        else:
            self.edits[category].update(values)
            ignored = [k for k in values if k != "slicing_pipeline_plugin"]
            if ignored:
                self.log_event("info", _runtime.current_plugin.get(), f"{category} settings changed by the plugin only apply to what plugins see, not to slicing in PancakeSlicer: {', '.join(ignored)}")
        if category == "process" and "slicing_pipeline_plugin" in values:
            wanted = set(unescape_strings(values["slicing_pipeline_plugin"]))
            self.edits["process"].pop("slicing_pipeline_plugin", None)
            for plugin in self.plugins.values():
                for cap in plugin.capabilities:
                    if isinstance(cap, orca.slicing.SlicingPipelineCapabilityBase):
                        plugin.set_pipeline_active(cap.get_name(), cap.get_name() in wanted)
            self.emit("plugins")
        with self._world_lock:
            self._world_view = None
        view = self.world()
        shared = [i + 1 for i, n in enumerate(view.slot_names) if category == "filament" and n == target]
        self.emit("preset_edit", category=category, slot=slot, target=target, keys=list(values))
        return {"dirty": True, "shared_slots": shared}

    def fire_lifecycle(self, event, ctx):
        for plugin in list(self.plugins.values()):
            for cap in plugin.capabilities:
                if plugin.enabled.get(cap.get_name(), True):
                    self.safe_invoke(plugin.key, f"on_lifecycle_event({event.name})", cap.on_lifecycle_event, event, ctx)
