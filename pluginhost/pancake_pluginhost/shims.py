import _thread
import contextvars
import json
import logging
import os
import re
import stat
import sys
import threading
import time
import webbrowser

log = logging.getLogger("pluginhost")

APPIMAGE = "orca-slicer"
PARTIAL = re.compile(r"(?i)(^[.~]|~$|\.(part|partial|crdownload|download|tmp|temp|swp|lock)$)")

_SHIM = """#!{python}
import json, os, sys, uuid
args = [a for a in sys.argv[1:] if not a.startswith("-")]
name = os.path.basename(sys.argv[0])
if name == "gio" and args[:1] == ["open"]:
    args = args[1:]
if name != {appimage!r}:
    args = args[:1]
spool = {spool!r}
for arg in args:
    if "://" not in arg and os.path.exists(arg):
        arg = os.path.abspath(arg)
    tmp = os.path.join(spool, "." + uuid.uuid4().hex)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({{"url": arg}}, fh)
    os.replace(tmp, os.path.join(spool, uuid.uuid4().hex + ".json"))
"""


def install_thread_context():
    if getattr(_thread, "_pancake_context_shim", False):
        return
    original = _thread.start_new_thread

    def start_new_thread(function, args, kwargs=None):
        ctx = contextvars.copy_context()
        if kwargs is None:
            return original(ctx.run, (function, *args))
        return original(lambda: ctx.run(function, *args, **kwargs), ())

    _thread.start_new_thread = start_new_thread
    if hasattr(threading, "_start_new_thread"):
        threading._start_new_thread = start_new_thread
    _thread._pancake_context_shim = True


def install(backend, shim_dir, spool_dir):
    install_thread_context()

    class PancakeBrowser(webbrowser.BaseBrowser):
        def open(self, url, new=0, autoraise=True):
            backend.open_url(url)
            return True

    webbrowser.register("pancake", None, PancakeBrowser("pancake"), preferred=True)
    os.makedirs(shim_dir, exist_ok=True)
    os.makedirs(spool_dir, exist_ok=True)
    for name in ("xdg-open", "open", "gio", "sensible-browser", "x-www-browser", APPIMAGE):
        path = os.path.join(shim_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_SHIM.format(python=sys.executable, spool=spool_dir, appimage=APPIMAGE))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.environ["PATH"] = shim_dir + os.pathsep + os.environ.get("PATH", "")
    os.environ["BROWSER"] = os.path.join(shim_dir, "xdg-open")
    os.environ["APPIMAGE"] = os.path.join(shim_dir, APPIMAGE)

    def watch():
        while True:
            try:
                names = sorted(n for n in os.listdir(spool_dir) if n.endswith(".json"))
            except OSError:
                names = []
            for n in names:
                path = os.path.join(spool_dir, n)
                try:
                    with open(path, encoding="utf-8") as fh:
                        url = (json.load(fh) or {}).get("url", "")
                except (OSError, ValueError):
                    url = ""
                try:
                    os.remove(path)
                except OSError:
                    pass
                if url:
                    try:
                        backend.open_url(url)
                    except Exception:
                        log.exception("open_url failed for %s", url)
            time.sleep(0.5)

    threading.Thread(target=watch, name="open-url", daemon=True).start()


def _scan(folder):
    out = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if PARTIAL.search(name):
            continue
        try:
            st = os.lstat(os.path.join(folder, name))
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size > 0:
            out[name] = (st.st_size, st.st_mtime_ns)
    return out


def watch_downloads(backend, folder, interval=2.0):
    os.makedirs(folder, exist_ok=True)
    known = _scan(folder)

    def loop():
        pending = {}
        while True:
            time.sleep(interval)
            now = _scan(folder)
            for name, sig in now.items():
                if known.get(name) == sig:
                    pending.pop(name, None)
                elif pending.get(name) == sig:
                    known[name] = sig
                    pending.pop(name, None)
                    try:
                        backend.offer_path(os.path.join(folder, name), plugin="")
                    except Exception:
                        log.exception("offering %s failed", name)
                else:
                    pending[name] = sig
            for name in [n for n in known if n not in now]:
                known.pop(name, None)
            for name in [n for n in pending if n not in now]:
                pending.pop(name, None)

    threading.Thread(target=loop, name="downloads-watch", daemon=True).start()
