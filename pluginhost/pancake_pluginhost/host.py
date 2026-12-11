import asyncio
import inspect
import json
import logging
import os
import sys
import threading
import time

import orca
from orca import _runtime

from . import loader, shims
from .backend import Backend
from .catalog import Catalog
from .rpc import Channel, inline
from .uiloop import UiLoop

log = logging.getLogger("pluginhost")


def read_ini(path):
    out = {}
    if not path:
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line or line[0] in "#;" or " = " not in line and "=" not in line:
                continue
            key, _, value = line.partition("=")
            out[key.strip()] = value[1:] if value.startswith(" ") else value
    return out


class Host:
    def __init__(self, root, catalog_dir):
        self.paths = loader.Paths(root)
        os.environ["XDG_CONFIG_HOME"] = self.paths.root
        os.environ["HOME"] = self.paths.root
        self.ui = UiLoop()
        self.channel = Channel(self.handlers())
        started = time.time()
        self.catalog = Catalog(catalog_dir)
        log.info("catalog: %d printers, %d processes, %d filaments in %.1fs", len(self.catalog.printers), len(self.catalog.prints), len(self.catalog.filaments), time.time() - started)
        self.backend = Backend(self.paths, self.catalog, self.ui, self.channel)
        _runtime.backend = self.backend
        shims.install(self.backend, os.path.join(self.paths.run, "bin"), os.path.join(self.paths.run, "open_url"))
        shims.watch_downloads(self.backend, os.path.join(self.paths.root, "Downloads"))
        try:
            linked = loader.link_system_profiles(self.paths, os.environ.get("ORCA_PLUGINHOST_PROFILES", ""))
            if linked:
                log.info("linked %d vendor profile entries into %s", linked, os.path.join(self.paths.orca, "system"))
        except OSError as exc:
            log.warning("could not link the vendor profiles: %s", exc)
        self.ready = threading.Event()
        self.plugins = []
        self.scripts = {}
        self._scripts_lock = threading.Lock()
        self.cancels = {}
        self._rescan_lock = threading.Lock()

    def handlers(self):
        return {
            "host.state": self.state,
            "page.html": self.page_html,
            "page.icon": self.page_icon,
            "page.message": self.page_message,
            "surface.html": self.surface_html,
            "surface.event": self.surface_event,
            "dialog.answer": self.dialog_answer,
            "notification.click": self.notification_click,
            "progress.cancel": self.progress_cancel,
            "script.run": self.script_run,
            "script.cancel": self.script_cancel,
            "pipeline.run": self.pipeline_run,
            "pipeline.cancel": self.pipeline_cancel,
            "lifecycle.fire": self.lifecycle_fire,
            "plugin.set_enabled": self.set_enabled,
            "plugin.set_pipeline": self.set_pipeline,
            "config.get": self.config_get,
            "config.save": self.config_save,
            "plugins.rescan": self.rescan,
            "plugins.unload": self.unload,
            "world.update": self.world_update,
            "context.rev": self.context_rev,
            "clients": self.clients,
            "agent.list": self.agent_list,
            "agent.print": self.agent_print,
        }

    def _plugin(self, key):
        plugin = self.backend.plugins.get(key)
        if plugin is None:
            raise KeyError(f"plugin {key} is not loaded")
        return plugin

    def _capability(self, key, name):
        cap = self._plugin(key).capability(name)
        if cap is None:
            raise KeyError(f"capability {name} not found")
        return cap

    def state(self, params):
        pages = []
        with self.backend._lock:
            items = list(self.backend.pages.items())
        for pid, page in items:
            plugin = self.backend.plugins.get(page["plugin"])
            if plugin and plugin.enabled.get(page["capability"].get_name(), True):
                pages.append({"id": pid, "plugin": page["plugin"], "name": page["capability"].get_name(), "has_icon": bool(self._icon_path(pid))})
        return {"plugins": [p.public() for p in self.plugins], "pages": pages}

    def page_html(self, params):
        page = self.backend.pages.get(params.get("page"))
        plugin = self.backend.plugins.get(page["plugin"]) if page else None
        if not page or not plugin or not plugin.enabled.get(page["capability"].get_name(), True):
            raise KeyError("no such page")
        html = self.ui.call(self.backend.safe_invoke, page["plugin"], "get_ui", page["capability"].get_ui, timeout=60)
        return {"html": html if isinstance(html, str) and html else "<p>This plugin page failed to load. See the plugin log.</p>"}

    def _icon_path(self, page_id):
        page = self.backend.pages.get(page_id)
        if not page:
            return ""
        path = self.ui.call(self.backend.safe_invoke, page["plugin"], "get_icon", page["capability"].get_icon, timeout=30)
        if not isinstance(path, str) or not path:
            return ""
        real = os.path.realpath(path)
        root = os.path.realpath(self.paths.root)
        if not real.startswith(root + os.sep) or not os.path.isfile(real) or os.path.splitext(real)[1].lower() not in (".png", ".svg", ".jpg", ".jpeg", ".webp", ".gif", ".ico"):
            return ""
        return real

    def page_icon(self, params):
        return {"path": self._icon_path(params.get("page"))}

    def page_message(self, params):
        if params.get("page") not in self.backend.pages:
            self.ready.wait(25)  # plugins are (re)loading; Go gives up on this request after 30 s
        self.backend.page_message(params.get("page"), params.get("data"))
        return {}

    def surface_html(self, params):
        surface = self.backend.surface(params.get("surface"))
        if not surface or not surface.open:
            raise KeyError("no such surface")
        return {"html": surface.html, "kind": surface.kind}

    def surface_event(self, params):
        self.backend.surface_event(params.get("surface"), params.get("kind"), params.get("data"))
        return {}

    @inline
    def dialog_answer(self, params):
        self.backend.answer_dialog(params.get("id"), params.get("answer"))
        return {}

    def notification_click(self, params):
        return self.backend.click_notification(params.get("id"))

    @inline
    def progress_cancel(self, params):
        self.backend.progress_cancel(params.get("id"))
        return {}

    def script_run(self, params):
        key, name = params.get("plugin"), params.get("capability")
        cap = self._capability(key, name)
        if not isinstance(cap, orca.script.ScriptPluginCapabilityBase):
            raise ValueError(f"{name} is not a Script capability")
        if not self._plugin(key).enabled.get(name, True):
            raise ValueError(f"{name} is disabled")
        ident = (key, name)
        with self._scripts_lock:
            if ident in self.scripts:
                raise RuntimeError(f"{name} is already running")
            self.scripts[ident] = (None, None, cap)
        token = _runtime.current_plugin.set(key)
        try:
            result = cap.execute()
            if inspect.isawaitable(result):
                loop = asyncio.new_event_loop()
                task = loop.create_task(result)
                with self._scripts_lock:
                    self.scripts[ident] = (loop, task, cap)
                try:
                    result = loop.run_until_complete(task)
                except asyncio.CancelledError:
                    return {"status": "Skipped", "message": "Cancelled", "data": ""}
                finally:
                    with self._scripts_lock:
                        self.scripts[ident] = None
                    loop.close()
            if result is None:
                result = orca.ExecutionResult.success()
            status = orca.PluginResult(int(result.status)).name
            if status in ("RecoverableError", "FatalError"):
                self.backend.ui.submit(self.backend.message_box, f"{name}\n\n{result.message}", "Script Plugin Failed", "ok", "error")
            return {"status": status, "message": result.message, "data": result.data}
        except Exception as exc:
            self.backend.log_event("error", key, f"{name}: {exc!r}")
            self.backend.ui.submit(self.backend.message_box, f"{name}\n\n{exc}", "Script Plugin Failed", "ok", "error")
            return {"status": "FatalError", "message": str(exc), "data": ""}
        finally:
            with self._scripts_lock:
                self.scripts.pop(ident, None)
            _runtime.current_plugin.reset(token)

    @inline
    def script_cancel(self, params):
        ident = (params.get("plugin"), params.get("capability"))
        with self._scripts_lock:
            entry = self.scripts.get(ident)
        if not entry:
            return {"cancelled": False}
        loop, task, cap = entry

        def cancel():
            if hasattr(cap, "on_cancelled"):
                self.backend.safe_invoke(ident[0], "on_cancelled", cap.on_cancelled)
            if loop is not None:
                try:
                    loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    pass

        threading.Thread(target=cancel, name="script-cancel", daemon=True).start()
        return {"cancelled": True}

    def pipeline_run(self, params):
        step_name = params.get("step", "psGCodePostProcess")
        step = orca.slicing.Step[step_name]
        config = read_ini(params.get("config_path")) if params.get("config_path") else dict(self.backend.preset_bundle()._full_config)
        from .world import escape_strings, unescape_strings
        for key, value in self.backend.world().connection_config().items():
            if not config.get(key):
                config[key] = value
        listed = set(unescape_strings(config["slicing_pipeline_plugin"])) if config.get("slicing_pipeline_plugin") else set()
        config["slicing_pipeline_plugin"] = escape_strings(sorted(listed | set(self.backend.active_pipeline())))
        job = params.get("job", "")
        cancel = threading.Event()
        self.cancels[job] = cancel
        only = set(params.get("capabilities") or [])
        results, failed, message = [], False, ""
        try:
            for plugin in list(self.backend.plugins.values()):
                for cap in plugin.capabilities:
                    name = cap.get_name()
                    if not isinstance(cap, orca.slicing.SlicingPipelineCapabilityBase) or not plugin.enabled.get(name, True):
                        continue
                    if only and name not in only:
                        continue
                    if not (plugin.pipeline.get(name, False) or name in listed):
                        continue
                    if cancel.is_set():
                        break
                    ctx = orca.slicing.SlicingPipelineContext(step, gcode_path=params.get("gcode_path", "") if step == orca.slicing.Step.psGCodePostProcess else "",
                                                              host=params.get("host", "") if step == orca.slicing.Step.psGCodePostProcess else "",
                                                              output_name=params.get("output_name", "") if step == orca.slicing.Step.psGCodePostProcess else "",
                                                              config=config, cancelled=cancel.is_set, orca_version="2.5.3")
                    token = _runtime.current_plugin.set(plugin.key)
                    try:
                        r = cap.execute(ctx)
                        if r is None:
                            r = orca.ExecutionResult.success()
                        status = orca.PluginResult(int(r.status)).name
                        results.append({"plugin": plugin.key, "capability": name, "status": status, "message": r.message})
                        if status in ("RecoverableError", "FatalError"):
                            failed, message = True, f"{name}: {r.message}"
                            if status == "FatalError":
                                return {"results": results, "failed": True, "message": message}
                    except Exception as exc:
                        log.exception("pipeline %s failed", name)
                        self.backend.log_event("error", plugin.key, f"{name}: {exc!r}")
                        results.append({"plugin": plugin.key, "capability": name, "status": "FatalError", "message": str(exc)})
                        return {"results": results, "failed": True, "message": f"{name}: {exc}"}
                    finally:
                        _runtime.current_plugin.reset(token)
        finally:
            self.cancels.pop(job, None)
        return {"results": results, "failed": failed, "message": message}

    @inline
    def pipeline_cancel(self, params):
        ev = self.cancels.get(params.get("job", ""))
        if ev:
            ev.set()
        return {}

    @inline
    def lifecycle_fire(self, params):
        event = orca.LifecycleEvent[params["event"]]
        c = params.get("ctx") or {}
        ctx = orca.LifecycleEventContext(name=str(c.get("name", "")), code=orca.LifecycleEvtCode[c.get("code", "Ok")], msg=str(c.get("msg", "")), id=str(c.get("id", "")),
                                         previous_name=str(c.get("previous_name", "")), device_id=str(c.get("device_id", "")), job_id=str(c.get("job_id", "")),
                                         source=str(c.get("source", "")), index=int(c.get("index", -1)), dirty=bool(c.get("dirty", False)))
        self.ui.submit(self.backend.fire_lifecycle, event, ctx)
        return {}

    def set_enabled(self, params):
        plugin = self._plugin(params.get("plugin"))
        name = params.get("capability")
        cap = plugin.capability(name)
        if cap is None:
            raise KeyError(f"capability {name} not found")
        enabled = bool(params.get("enabled"))
        was = plugin.enabled.get(name, True)
        plugin.set_enabled(name, enabled)
        agent = isinstance(cap, orca.printer_agent.PrinterAgentBase)
        if was and not enabled:
            if agent:
                self.backend.unregister_agent(plugin.key, name)
            self.ui.call(self.backend.safe_invoke, plugin.key, "on_unload", cap.on_unload, timeout=60)
        elif enabled and not was:
            self.ui.call(self.backend.safe_invoke, plugin.key, "on_load", cap.on_load, timeout=60)
            if agent:
                self.backend.register_agent(plugin.key, cap)
        self.backend.emit("plugins")
        return {}

    def set_pipeline(self, params):
        plugin = self._plugin(params.get("plugin"))
        plugin.set_pipeline_active(params.get("capability"), bool(params.get("active")))
        self.backend.emit("plugins")
        return {}

    def config_get(self, params):
        key, name = params.get("plugin"), params.get("capability")
        cap = self._capability(key, name)

        def read():
            default = cap.get_default_config()
            if isinstance(default, str):
                try:
                    default = json.loads(default or "{}")
                except ValueError:
                    default = {}
            has_ui = bool(cap.has_config_ui())
            html = cap.get_config_ui() if has_ui else ""
            stored = self.backend.capability_config(cap)
            return {"config": stored["config"], "version": stored["version"], "default": default if isinstance(default, dict) else {}, "has_ui": has_ui, "html": html if isinstance(html, str) else ""}

        return self.ui.call(lambda: self.backend.invoke(key, read), timeout=60)

    def config_save(self, params):
        cap = self._capability(params.get("plugin"), params.get("capability"))
        value = params.get("config")
        if not isinstance(value, dict):
            raise ValueError("config must be a JSON object")
        return {"ok": self.backend.save_capability_config(cap, value)}

    def load_all(self):
        with self._rescan_lock:
            self.ready.clear()
            try:
                for plugin in list(self.backend.plugins.values()):
                    loader.unload(plugin, self.backend)
                self.plugins = loader.discover(self.paths)
                for plugin in self.plugins:
                    log.info("loading %s (%s)", plugin.key, plugin.entry)
                    loader.load(plugin, self.backend)
                    log.info("%s: %s", plugin.key, plugin.status)
                    if plugin.error:
                        log.info("%s error: %s", plugin.key, plugin.error)
            finally:
                self.ready.set()
        self.backend.emit("plugins")
        self.channel.notify("host.ready", {})

    def watch_user_presets(self, interval=3.0):
        self.ready.wait()
        while not self.channel.closed.is_set():
            try:
                self.backend.sync_user_presets()
            except Exception:
                log.exception("syncing user presets failed")
            self.channel.closed.wait(interval)

    def agent_list(self, params):
        return self.backend.agent_list()

    def agent_print(self, params):
        return {"code": self.backend.agent_print(params.get("plugin"), params.get("capability"), params.get("params") or {})}

    def rescan(self, params):
        self.load_all()
        return {}

    def unload(self, params):
        plugin = self.backend.plugins.get(params.get("plugin"))
        if plugin:
            with self._rescan_lock:
                loader.unload(plugin, self.backend)
        self.plugins = [p for p in self.plugins if p.key != params.get("plugin")]
        self.backend.emit("plugins")
        return {}

    @inline
    def world_update(self, params):
        self.backend.set_world(params)
        return {}

    @inline
    def context_rev(self, params):
        self.backend.set_rev(params.get("rev"), params.get("seq"))
        return {}

    @inline
    def clients(self, params):
        self.backend.set_clients(params.get("count", 0))
        return {}


def _prefer_oom_kill():
    """Under memory pressure the kernel should end this process (Go restarts it) rather than the server.
    Raising one's own score needs no privileges; elsewhere than Linux there is no such file."""
    try:
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")
    except OSError:
        pass


def main():
    _prefer_oom_kill()
    root = os.environ.get("ORCA_PLUGINHOST_DATA") or os.path.abspath("plugins-data")
    catalog_dir = os.environ.get("ORCA_PLUGINHOST_CATALOG", "/app/engine/resources/catalog")
    os.makedirs(root, exist_ok=True)
    log_dir = os.path.join(root, "OrcaSlicer", "log")
    os.makedirs(log_dir, exist_ok=True)
    handlers = [logging.StreamHandler(sys.stderr), logging.FileHandler(os.path.join(log_dir, time.strftime("python_%a_%b_%d_%H_%M_%S_") + f"{os.getpid()}.log"))]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(threadName)s %(message)s", handlers=handlers)
    host = Host(root, catalog_dir)
    host.channel.start()
    threading.Thread(target=host.load_all, name="plugin-loader", daemon=True).start()
    threading.Thread(target=host.watch_user_presets, name="user-presets", daemon=True).start()
    try:
        host.ui.run(host.channel.closed)
    except KeyboardInterrupt:
        pass
    log.info("parent closed the connection; exiting")
    for plugin in list(host.backend.plugins.values()):
        loader.unload(plugin, host.backend)
    os._exit(0)
