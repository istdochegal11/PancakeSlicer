import _thread
import contextvars
import json
import os
import stat
import sys
import threading
import time
import webbrowser

_SHIM = """#!{python}
import json, os, sys, uuid
args = [a for a in sys.argv[1:] if not a.startswith("-")]
if os.path.basename(sys.argv[0]) == "gio" and args[:1] == ["open"]:
    args = args[1:]
if args:
    spool = {spool!r}
    tmp = os.path.join(spool, "." + uuid.uuid4().hex)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({{"url": args[0]}}, fh)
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
    for name in ("xdg-open", "open", "gio", "sensible-browser", "x-www-browser"):
        path = os.path.join(shim_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_SHIM.format(python=sys.executable, spool=spool_dir))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    os.environ["PATH"] = shim_dir + os.pathsep + os.environ.get("PATH", "")
    os.environ["BROWSER"] = os.path.join(shim_dir, "xdg-open")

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
                    backend.open_url(url)
            time.sleep(0.5)

    threading.Thread(target=watch, name="open-url", daemon=True).start()
