import itertools
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import Future

import orca
from orca import _runtime

from .project import Projects
from .rpc import jsonable
from .world import Options, WorldView, escape_strings, unescape_strings

log = logging.getLogger("pluginhost")

BUTTONS = {"ok": ["ok"], "ok_cancel": ["ok", "cancel"], "yes_no": ["yes", "no"], "yes_no_cancel": ["yes", "no", "cancel"]}
NO_CLIENT = {"ok": "ok", "ok_cancel": "cancel", "yes_no": "no", "yes_no_cancel": "cancel"}
ICONS = ("info", "warning", "error", "question")
DIALOG_TIMEOUT = 15 * 60
PRESET_META = ("name", "from", "inherits", "version", "setting_id", "instantiation", "type", "is_custom_defined", "base_id", "filament_settings_id", "user_id", "updated_time")
MAX_OFFER_COPY = 1 << 30
OFFER_DEDUPE = 30.0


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


def _seq(current):
    try:
        return int(current.get("seq") or 0)
    except (TypeError, ValueError):
        return 0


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
        self.project = Projects(self)
        self._plater = None
        self.agents = {}
        self.user_files = {}
        self._offered = {}
        self._offer_lock = threading.Lock()
        self._user_lock = threading.Lock()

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
            old = (self._world or {}).get("current") or {}
            new = data.get("current") or {}
            if _seq(old) > _seq(new):
                # a snapshot taken before a newer context.rev: keep the newer document revision
                data = {**data, "current": {**new, "rev": old.get("rev"), "seq": old.get("seq")}}
            self._world = data
            self._world_view = None

    def set_rev(self, rev, seq):
        with self._world_lock:
            if self._world is not None:
                current = dict(self._world.get("current") or {})
                if _seq(current) < _seq({"seq": seq}):
                    current["rev"], current["seq"] = rev, seq
                    self._world = {**self._world, "current": current}

    def world(self):
        with self._world_lock:
            missing = self._world is None
        if missing:
            self.refresh_world()
        with self._world_lock:
            if self._world_view is None:
                self._world_view = WorldView(self._world or {}, self.catalog, self._options, self.user_files)
            return self._world_view

    def refresh_world(self):
        self.set_world(self.request("world.get", {}, timeout=30) or {})

    def current(self):
        with self._world_lock:
            missing = self._world is None
        if missing:
            self.refresh_world()
        with self._world_lock:
            return dict((self._world or {}).get("current") or {})

    def request(self, method, params=None, timeout=60):
        fut = self.channel.request_future(method, params)
        try:
            return self.ui.wait(fut, timeout)
        except TimeoutError:
            fut.cancel()
            raise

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
            for ident in [a for a in self.agents if a[0] == plugin_key]:
                del self.agents[ident]
        for s in surfaces:
            self.surface_close(s.id, fire=False)

    def post_page_message(self, capability, data):
        page_id = getattr(capability, "_orca_page_id", None)
        if page_id:
            self.emit("page_post", page=page_id, data=json.loads(json.dumps(data, default=jsonable)))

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
            self.emit("surface_post", surface=sid, data=json.loads(json.dumps(data, default=jsonable)))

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
        plugin = _runtime.current_plugin.get()
        if re.match(r"(?i)^https?://", url):
            self.emit("open_url", url=url, plugin=plugin)
            return
        if re.match(r"(?i)^file:", url):
            parts = urllib.parse.urlsplit(url)
            if parts.netloc not in ("", "localhost"):
                self.log_event("info", plugin, f"cannot open {url}: not a local file")
                return
            path = urllib.parse.unquote(parts.path)
        elif url and (os.path.isabs(url) or not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", url)):
            path = url
        else:
            self.log_event("info", plugin, f"cannot open {url} in the browser")
            return
        self.offer_path(path, plugin)

    def offer_path(self, path, plugin=None):
        plugin = _runtime.current_plugin.get() if plugin is None else plugin
        real = os.path.realpath(os.path.expanduser(str(path)))
        if os.path.isdir(real):
            log.info("not offering folder %s", real)
            self.log_event("info", plugin, f"cannot show the folder {path} in the browser")
            return False
        if not os.path.isfile(real):
            self.log_event("info", plugin, f"cannot open {path}: there is no such file")
            return False
        if not plugin:
            plugin = self._owner_of(real)
        threading.Thread(target=self._offer, args=(real, plugin), name="file-offer", daemon=True).start()
        return True

    def _owner_of(self, real):
        for base in (os.path.join(self.paths.plugins, "plugin_data"), self.paths.plugins):
            base = os.path.realpath(base)
            if real.startswith(base + os.sep):
                head = os.path.relpath(real, base).split(os.sep)[0]
                if head in self.plugins:
                    return head
        return ""

    def _offer(self, real, plugin):
        try:
            st = os.stat(real)
            sig = (real, st.st_size, st.st_mtime_ns)
            now = time.monotonic()
            with self._offer_lock:
                for key in [k for k, t in self._offered.items() if now - t > OFFER_DEDUPE]:
                    del self._offered[key]
                if sig in self._offered:
                    return
                self._offered[sig] = now
            root = os.path.realpath(self.paths.root)
            path = real
            if not real.startswith(root + os.sep):
                # outside the data folder only scratch files are copied over, and only up to a size
                temp = os.path.realpath(tempfile.gettempdir())
                if not real.startswith(temp + os.sep):
                    raise ValueError("only files in the plugin data folder or the temp folder can be offered")
                if st.st_size > MAX_OFFER_COPY:
                    raise ValueError(f"the file is larger than {MAX_OFFER_COPY >> 20} MB")
                folder = os.path.join(self.paths.run, "offers", f"{int(time.time() * 1000)}-{self._next()}")
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, os.path.basename(real))
                shutil.copyfile(real, path)
                self._prune_offers()
            params = {"path": path, "name": os.path.basename(real)}
            if plugin:
                params["plugin"] = plugin
            result = self.channel.request("files.offer", params, timeout=60)
            log.info("offered %s to the browser: %s", path, result)
        except Exception as exc:
            log.warning("offering %s failed: %s", real, exc)
            self.log_event("error", plugin, f"could not offer {os.path.basename(real)} for download: {exc}")

    def _prune_offers(self, keep=20):
        base = os.path.join(self.paths.run, "offers")
        try:
            names = sorted(os.listdir(base), key=lambda n: os.path.getmtime(os.path.join(base, n)))
        except OSError:
            return
        for name in names[:-keep]:
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)

    def app_info(self):
        return {"version": "2.5.3", "build": "pancakeslicer", "mode": "editor", "language": os.environ.get("ORCA_PLUGINHOST_LANGUAGE", "en"), "app_config_version": "", "stealth_mode": False, "is_signed_in": False, "is_bambu_signed_in": False, "network_plugin_version": "", "network_plugin_error": ""}

    def _require_ui(self, what):
        if not self.ui.is_ui_thread():
            raise RuntimeError(f"{what}() must be called from the UI thread")

    def plater(self):
        if self._plater is None:
            self._plater = orca.host.Plater()
        return self._plater

    def model(self):
        return self.project.model()

    def project_dirty(self):
        return bool((self.current().get("project") or {}).get("dirty"))

    def presets_dirty(self):
        return any(bool(v) for v in self.edits.values())

    def project_path(self):
        self._require_ui("project_path")
        return self.project.project_path()

    def export_3mf_copy(self, path):
        self._require_ui("export_3mf_copy")
        if not path.lower().endswith(".3mf"):
            raise ValueError("export_3mf_copy() needs a path ending in .3mf")
        self.project.export_copy(path)

    def selected_printer(self):
        self._require_ui("selected_printer")
        view = self.world()
        if not view.printer:
            return None
        agent = str(self.preset_bundle().full_config_value("printer_agent") or "").strip().strip('"')
        connected = bool(view.connection_config().get("print_host"))
        return {"agent": agent or "orca", "model_id": "", "connection": "lan", "online": connected, "connected": connected, "firmware": ""}

    def register_agent(self, plugin_key, cap):
        name = cap.get_name()

        def ignore(*args):
            return None

        def note(what):
            def fn(*args):
                log.info("%s/%s %s: %s", plugin_key, name, what, " ".join(str(a) for a in args)[:500])
            return fn

        def queue_on_main(fn):
            self.ui.submit(self.safe_invoke, plugin_key, "queue_on_main", fn)

        hooks = (("set_on_ssdp_msg_fn", ignore), ("set_on_printer_connected_fn", note("printer connected")),
                 ("set_on_subscribe_failure_fn", note("subscribe failure")), ("set_on_message_fn", ignore), ("set_on_user_message_fn", ignore),
                 ("set_on_local_connect_fn", note("local connect")), ("set_on_local_message_fn", ignore),
                 ("set_queue_on_main_fn", queue_on_main), ("set_server_callback", note("server error")))
        for method, fn in hooks:
            hook = getattr(cap, method, None)
            if hook is not None:
                self.safe_invoke(plugin_key, method, hook, fn)
        with self._lock:
            self.agents[(plugin_key, name)] = cap

    def unregister_agent(self, plugin_key, name):
        with self._lock:
            self.agents.pop((plugin_key, name), None)

    def agent_list(self):
        with self._lock:
            agents = list(self.agents.items())
        out = []
        for (plugin_key, name), cap in agents:
            plugin = self.plugins.get(plugin_key)
            if plugin is None or not plugin.enabled.get(name, True):
                continue
            info = self.safe_invoke(plugin_key, "get_agent_info", cap.get_agent_info)
            ident = getattr(info, "id", "")
            if not isinstance(ident, str) or not ident:
                continue
            out.append({"plugin": plugin_key, "capability": name, "info": {k: str(getattr(info, k, "") or "") for k in ("id", "name", "version", "description")}})
        return out

    def agent_print(self, plugin_key, name, values):
        with self._lock:
            cap = self.agents.get((plugin_key, name))
        plugin = self.plugins.get(plugin_key)
        if cap is None or plugin is None:
            raise KeyError(f"printer agent {name} of {plugin_key} is not loaded")
        if not plugin.enabled.get(name, True):
            raise ValueError(f"{name} is disabled")
        params = orca.printer_agent.print_params_from(values)

        def update(status, code, msg=""):
            log.info("%s/%s print: status %s code %s %s", plugin_key, name, status, code, msg)
            if isinstance(code, int) and code < 0:
                self.log_event("error", plugin_key, f"{name}: {msg} ({code})")

        def cancelled():
            return False

        try:
            result = self.invoke(plugin_key, cap.start_local_print, params, update, cancelled)
        except Exception:
            text = traceback.format_exc()
            log.error("start_local_print failed for %s\n%s", plugin_key, text)
            self.log_event("error", plugin_key, f"start_local_print: {text}")
            return -1
        if not isinstance(result, int):
            log.error("start_local_print of %s returned %r, not an int", plugin_key, result)
            return -1
        return int(result)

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

    def _sync_bundle(self, bundle_id, presets, skip=PRESET_META[:8]):
        opts = self._options
        out = []
        for name, data in presets:
            values = {k: opts.value(k, v) for k, v in data.items() if k not in skip}
            vendor = (unescape_strings(values.get("filament_vendor", "")) or [""])[0]
            material = (unescape_strings(values.get("filament_type", "")) or [""])[0]
            parent = str(data.get("inherits") or "")
            product = self.catalog.filament_product.get(parent) if parent in self.catalog.filaments else ""
            product = product or self.catalog.find_product(vendor, material, name)
            colour = (unescape_strings(values.get("default_filament_colour", "")) or [""])[0]
            out.append({"name": name, "product": product, "settings": values, "colour": colour})
        result = self.channel.request("library.sync_bundle", {"bundle": bundle_id, "presets": out}, timeout=60)
        self.refresh_world()
        log.info("sync_bundle(%s): %d presets", bundle_id, len(out))
        return result

    def reload_local_bundle(self, bundle_id):
        if bundle_id not in self.list_local_bundles():
            raise RuntimeError(f"Local preset bundle '{bundle_id}' was not found")
        return self._sync_bundle(bundle_id, self._read_bundle(bundle_id))

    def _user_state_path(self):
        return os.path.join(self.paths.run, "user_presets.json")

    def _user_folders(self):
        base = os.path.join(self.paths.orca, "user")
        out = {}
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return out
        for folder in names:
            fdir = os.path.join(base, folder, "filament")
            if folder.startswith((".", "_")) or not os.path.isdir(fdir):
                continue
            files = []
            for fn in sorted(os.listdir(fdir)):
                full = os.path.join(fdir, fn)
                if fn.endswith(".json") and not fn.startswith(".") and os.path.isfile(full):
                    st = os.stat(full)
                    files.append([fn, st.st_size, st.st_mtime_ns])
            out[folder] = files
        return out

    def sync_user_presets(self):
        with self._user_lock:
            try:
                with open(self._user_state_path(), encoding="utf-8") as fh:
                    state = json.load(fh)
            except (OSError, ValueError):
                state = {}
            if not isinstance(state, dict):
                state = {}
            folders = self._user_folders()
            files = {}
            for folder, entries in folders.items():
                fdir = os.path.join(self.paths.orca, "user", folder, "filament")
                presets = []
                for fn, _, _ in entries:
                    path = os.path.join(fdir, fn)
                    try:
                        with open(path, encoding="utf-8") as fh:
                            data = json.load(fh)
                    except (OSError, ValueError) as exc:
                        log.info("user preset %s is not readable: %s", path, exc)
                        continue
                    if not isinstance(data, dict):
                        continue
                    name = str(data.get("name") or fn[:-5])
                    presets.append((name, data))
                    files[(f"user-{folder}", name)] = path
                if state.get(folder, []) != entries:
                    self._sync_bundle(f"user-{folder}", presets, PRESET_META)
                    state[folder] = entries
            for folder in [f for f in state if f not in folders]:
                self._sync_bundle(f"user-{folder}", [], PRESET_META)
                del state[folder]
            if files != self.user_files:
                self.user_files = files
                with self._world_lock:
                    self._world_view = None
            tmp = self._user_state_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(tmp, self._user_state_path())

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
        sent = {k: v for k, v in values.items() if not (category == "process" and k == "slicing_pipeline_plugin")}
        if sent or category == "filament":
            self.emit("preset_edit", category=category, slot=slot, target=target, keys=list(sent), values=sent, plugin=_runtime.current_plugin.get())
        return {"dirty": True, "shared_slots": shared}

    def fire_lifecycle(self, event, ctx):
        for plugin in list(self.plugins.values()):
            for cap in plugin.capabilities:
                if plugin.enabled.get(cap.get_name(), True):
                    self.safe_invoke(plugin.key, f"on_lifecycle_event({event.name})", cap.on_lifecycle_event, event, ctx)
