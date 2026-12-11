import enum
import json
from urllib.parse import urlsplit

from . import _runtime


class PluginType(enum.IntEnum):
    PrinterConnection = 0
    Pages = 1
    Analysis = 2
    Importer = 3
    Exporter = 4
    Visualization = 5
    Script = 6
    SlicingPipeline = 7
    ResourceTexture = 8
    Unknown = 9


class PluginResult(enum.IntEnum):
    Success = 0
    Skipped = 1
    RecoverableError = 2
    FatalError = 3


class LifecycleEvent(enum.IntEnum):
    NewProject = 0
    ProjectOpened = 1
    ProjectBeforeSave = 2
    ProjectAfterSave = 3
    ProjectClosed = 4
    ProjectDirtyChanged = 5
    SliceStarted = 6
    SliceGeometryFinished = 7
    GCodeExportStarted = 8
    GCodeExportFinished = 9
    SlicingJobComplete = 10
    ObjectAdded = 11
    ObjectDeleted = 12
    ObjectTransformed = 13
    ObjectChanged = 14
    ObjectRenamed = 15
    PlateCreated = 16
    PlateDeleted = 17
    PlateSelected = 18
    PlateRenamed = 19
    PresetSelected = 20
    PresetSaved = 21
    PrintStateChanged = 22
    DeviceOnline = 23
    DeviceOffline = 24
    DeviceDiscovered = 25
    DeviceSelected = 26
    UploadStarted = 27
    UploadFinished = 28
    PrintJobStarted = 29
    PrintJobFinished = 30
    SendJobStarted = 31
    SendJobFinished = 32


class LifecycleEvtCode(enum.IntEnum):
    Ok = 0
    Error = 1
    Warn = 2


class LifecycleEventContext:
    __slots__ = ("name", "code", "msg", "id", "previous_name", "device_id", "job_id", "source", "index", "dirty")

    def __init__(self, name="", code=LifecycleEvtCode.Ok, msg="", id="", previous_name="", device_id="", job_id="", source="", index=-1, dirty=False):
        self.name = name
        self.code = code
        self.msg = msg
        self.id = id
        self.previous_name = previous_name
        self.device_id = device_id
        self.job_id = job_id
        self.source = source
        self.index = index
        self.dirty = dirty


class PluginContext:
    def __init__(self):
        self.orca_version = ""


class ExecutionResult:
    def __init__(self, status=PluginResult.Success, message="", data=""):
        self.status = status
        self.message = message
        self.data = data

    @staticmethod
    def success(message="", data=""):
        return ExecutionResult(PluginResult.Success, message, data)

    @staticmethod
    def skipped(message=""):
        return ExecutionResult(PluginResult.Skipped, message, "")

    @staticmethod
    def failure(status, message, data=""):
        return ExecutionResult(status, message, data)

    def __repr__(self):
        return f"ExecutionResult(status={self.status!r}, message={self.message!r})"


class PythonPluginBase:
    def __init__(self):
        pass

    def get_name(self):
        return type(self).__name__

    def get_type(self):
        return PluginType.Unknown

    def on_load(self):
        pass

    def on_unload(self):
        pass

    def on_lifecycle_event(self, event, ctx):
        pass

    def has_config_ui(self):
        return False

    def get_config_ui(self):
        return ""

    def get_default_config(self):
        return "{}"

    def get_config(self):
        return json.dumps(_runtime.require_backend().capability_config(self).get("config", {}))

    def get_config_version(self):
        return _runtime.require_backend().capability_config(self).get("version", "")

    def save_config(self, config):
        if not isinstance(config, str):
            raise TypeError("save_config(): incompatible function arguments; config must be a JSON string")
        try:
            value = json.loads(config)
        except ValueError:
            return False
        return _runtime.require_backend().save_capability_config(self, value)


class base:
    def __init__(self):
        pass

    def register_capabilities(self):
        pass


def plugin(cls):
    key = _runtime.active_key()
    if not key:
        raise ValueError("@orca.plugin used outside plugin discovery context")
    if not isinstance(cls, type):
        raise ValueError("@orca.plugin must decorate a class")
    if not issubclass(cls, base):
        raise ValueError("@orca.plugin must decorate a subclass of orca.base")
    with _runtime.lock:
        if _runtime.pending_package.get(key) is not None:
            raise ValueError("multiple @orca.plugin classes registered; exactly one is allowed per plugin")
        _runtime.pending_package[key] = cls
    return cls


def register_capability(plugin_cls):
    key = _runtime.active_key()
    if not key:
        raise ValueError("register_capability() called outside plugin discovery context")
    if not (isinstance(plugin_cls, type) and issubclass(plugin_cls, PythonPluginBase)):
        raise ValueError("Registered class must inherit from a PluginCapability base")
    with _runtime.lock:
        _runtime.pending_capabilities.setdefault(key, []).append(plugin_cls)


def _origin(url):
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    netloc = parts.netloc.rsplit("@", 1)[-1]
    if netloc.startswith("["):
        host = netloc[: netloc.find("]") + 1] if "]" in netloc else ""
    else:
        host = netloc.split(":", 1)[0]
    if parts.scheme.lower() not in ("http", "https") or not host or any(c.isspace() for c in host):
        return ""
    return f"{parts.scheme.lower()}://{host.lower()}"


def request_permissions(fs_read=(), fs_readwrite=(), network_http=(), network_socket=(), process=(), threading=False, network=()):
    key = _runtime.active_key()
    if not key:
        raise ValueError("request_permissions() called outside plugin discovery context")
    buckets = {"fs_read": fs_read, "fs_readwrite": fs_readwrite, "network_http": network_http, "network_socket": network_socket, "process": process, "network": network}
    for name, targets in buckets.items():
        if isinstance(targets, (str, bytes)) or not all(isinstance(t, str) for t in targets):
            raise TypeError(f"request_permissions(): {name} must be a list of strings")
    del buckets["network"]
    for name, targets in buckets.items():
        if any(not t for t in targets):
            raise ValueError(f"request_permissions({name}=...) does not accept empty values")
    hosts = []
    for url in network:
        origin = _origin(url)
        if not origin:
            raise ValueError("request_permissions(network=...) requires an http:// or https:// URL with a host")
        if origin not in hosts:
            hosts.append(origin)
    with _runtime.lock:
        requested = _runtime.pending_permissions.setdefault(key, {"fs_read": [], "fs_readwrite": [], "network_http": [], "network_socket": [], "process": [], "threading": False})
        for name, targets in buckets.items():
            for t in targets:
                if t not in requested[name]:
                    requested[name].append(t)
        for h in hosts:
            if h not in requested["network_http"]:
                requested["network_http"].append(h)
        requested["threading"] = requested["threading"] or bool(threading)


for _enum in (PluginType, PluginResult, LifecycleEvent, LifecycleEvtCode):
    _runtime.export_values(globals(), _enum)

from . import host, pages, printer_agent, script, slicing  # noqa: E402
