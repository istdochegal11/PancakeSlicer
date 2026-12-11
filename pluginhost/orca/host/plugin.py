from .. import _runtime


def storage():
    key = _runtime.current_plugin.get()
    if not key:
        raise RuntimeError("plugin.storage() must be called from a plugin callback")
    return _runtime.require_backend().storage_dir(key)
