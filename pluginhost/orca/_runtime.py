import contextvars
import threading

lock = threading.RLock()
load_lock = threading.Lock()
_local = threading.local()
pending_package = {}
pending_capabilities = {}
pending_permissions = {}
current_plugin = contextvars.ContextVar("orca_current_plugin", default="")
backend = None


def active_key():
    return getattr(_local, "key", "")


def set_active_key(key):
    _local.key = key


def require_backend():
    if backend is None:
        raise RuntimeError("OrcaSlicer host is not available")
    return backend


def plugin_key_for(capability):
    key = getattr(capability, "_orca_plugin_key", "")
    if not key:
        raise RuntimeError("This capability is not registered with the host yet; call this from on_load() or later")
    return key


def export_values(module_globals, enum_cls):
    for name, member in enum_cls.__members__.items():
        module_globals.setdefault(name, member)
