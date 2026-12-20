import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
import urllib.error
from pathlib import Path
from urllib.parse import unquote

from orca import _runtime

from .environment import DEFAULT_SETTINGS, PACKAGE_DIR, Environment, describe_printers
from . import waits
from .printkit import printables
from .prompts import build_system_prompt

log = logging.getLogger("print_chat")

VERSION = "0.1.0"
CHAT_ID = re.compile(r"^[a-z0-9-]{6,64}$")
SNAP_NAME = re.compile(r"^[a-f0-9]{16,64}(\.preview|\.gcode)?\.[a-z0-9]{1,8}$")
LINK = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>\n]+)>|((?:[^\s()]|\([^\s()]*\))+))(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)")
URI_RESERVED = re.compile(r"%(?=(?:23|24|26|2[bBcCfF]|3[aAbBdDfF]|40))")
MODEL_EXT = {"stl", "3mf", "obj", "ply", "glb", "gltf", "step", "stp"}
IMAGE_EXT = {"png", "jpg", "jpeg", "webp", "gif", "svg"}
GCODE_EXT = {"gcode", "gcode.3mf"}
IMAGE_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}
MAX_INLINE_IMAGE = 4 * 1024 * 1024
MAX_INLINE_PDF = 24 * 1024 * 1024
MAX_UPLOAD = 1024 * 1024 * 1024
SAVE_EVERY = 2.0
PRINTERS_TTL = 60
WAIT_TICK = 2.0


def now():
    return time.time()


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def ext_of(name):
    lower = name.lower()
    if lower.endswith(".gcode.3mf"):
        return "gcode.3mf"
    return lower.rsplit(".", 1)[-1] if "." in lower else ""


def decode_uri(text):
    return unquote(URI_RESERVED.sub("\x00", text)).replace("\x00", "%")


def snap_ext(name):
    ext = ext_of(name)
    return ext if re.fullmatch(r"(gcode\.)?[a-z0-9]{1,8}", ext or "") else "bin"


def kind_of(ext):
    if ext in MODEL_EXT:
        return "model"
    if ext in GCODE_EXT:
        return "gcode"
    if ext in IMAGE_EXT:
        return "image"
    if ext == "pdf":
        return "pdf"
    return "other"


def safe_name(name):
    name = os.path.basename(str(name or "").replace("\\", "/")).strip()
    name = re.sub(r"[^\w.\- ()+]", "_", name)[:180].strip(" .")
    return name or "datei"


def summarize(chat_id, data, busy=False):
    project = data.get("project")
    if not (isinstance(project, dict) and project.get("id")):
        project = None
    return {"id": chat_id, "title": data.get("title") or "Neuer Chat", "created": data.get("created", 0), "updated": data.get("updated", 0), "busy": busy, "project": project}


class Chat:
    def __init__(self, root, data):
        self.root = Path(root)
        self.data = data
        self.dirty = False
        self.saved_at = 0.0
        self.busy = False
        self.deleted = False

    @property
    def id(self):
        return self.data["id"]

    @property
    def work(self):
        return self.root / "work"

    @property
    def snaps(self):
        return self.root / "snap"

    def summary(self):
        return summarize(self.id, self.data, self.busy)

    def upsert(self, item):
        items = self.data.setdefault("items", [])
        for i, existing in enumerate(items):
            if existing.get("id") == item.get("id"):
                items[i] = item
                break
        else:
            items.append(item)
        self.data["updated"] = now()
        self.dirty = True

    def find(self, item_id):
        for item in self.data.get("items", []):
            if item.get("id") == item_id:
                return item
        return None

    def save(self, force=False):
        if self.deleted or not (self.dirty or force):
            return
        tmp = self.root / f"chat.json.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(self.data, ensure_ascii=False))
        os.replace(tmp, self.root / "chat.json")
        self.dirty = False
        self.saved_at = time.monotonic()


class Controller:
    def __init__(self, capability, storage, plugin_key):
        self.cap = capability
        self.key = plugin_key
        self.env = Environment(storage)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, name="print-chat", daemon=True)
        self.chats = {}
        self.uploads = {}
        self.offers = {}
        self.worker = None
        self.worker_reader = None
        self.worker_starting = None
        self.auth = {"state": "checking"}
        self.setup = {"state": "ready" if self.env.ready() else "idle"}
        self.setup_task = None
        self.printers_cache = (0.0, "")
        self.pending_turns = {}
        self.previews = {}
        self.project = None
        self.project_known = False
        self.stopped = False
        self.printables = printables.Auth(self.env.printables_auth, self.env.printables_access)
        self.printables_login = None
        self.printables_busy = None
        self.wait_next = {}
        self.wait_last = {}
        self.wait_error = {}

    def start(self):
        self.thread.start()
        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self._startup()))

    def stop(self):
        self.stopped = True
        if self.loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
            try:
                fut.result(10)
            except Exception:
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, data):
        if self.stopped:
            return
        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self._handle_safe(data)))

    def project_hint(self):
        if self.stopped:
            return
        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self._project_burst()))

    def post(self, msg):
        try:
            self.cap.post_message(msg)
        except Exception as exc:
            log.warning("post failed: %s", exc)

    def settings(self):
        try:
            raw = json.loads(self.cap.get_config() or "{}")
        except (ValueError, RuntimeError):
            raw = {}
        out = dict(DEFAULT_SETTINGS)
        if isinstance(raw, dict):
            for k in out:
                if k in raw and raw[k] is not None:
                    out[k] = raw[k]
        try:
            out["cleanup_days"] = max(0, int(out.get("cleanup_days") or 0))
        except (TypeError, ValueError):
            out["cleanup_days"] = DEFAULT_SETTINGS["cleanup_days"]
        return out

    def env_info(self):
        return {"bash": bool(self.env.bash()), "server": bool(self.env.server_bin and self.env.server_url), "version": VERSION}

    async def _startup(self):
        try:
            self.env.install_skills()
        except OSError as exc:
            log.warning("skills: %s", exc)
        await asyncio.to_thread(self._cleanup_old)
        if self.setup["state"] == "ready":
            self.env.install_launchers()
            await self._ensure_worker()
        else:
            self._start_setup()
        self.loop.create_task(self._autosave())
        self.loop.create_task(self._printables_refresh_loop())
        for chat_id in await asyncio.to_thread(self._waiting_chats):
            self._load(chat_id)
        self.loop.create_task(self._wait_loop())

    async def _shutdown(self):
        self.env.cancel()
        for chat in self.chats.values():
            chat.save()
        await self._stop_worker()

    async def _project_burst(self):
        for delay in (0, 0.5, 1.5):
            await asyncio.sleep(delay)
            await self._refresh_project()

    def _read_project(self):
        try:
            p = _runtime.require_backend().current().get("project") or {}
        except Exception as exc:
            log.debug("project: %s", exc)
            return self.project
        pid = str(p.get("id") or "")
        if not pid:
            return None
        return {"id": pid, "name": str(p.get("name") or "").strip() or "Unbenanntes Projekt"}

    async def _refresh_project(self):
        project = await asyncio.to_thread(self._read_project)
        if self.project_known and project == self.project:
            return
        self.project, self.project_known = project, True
        if project:
            for chat in self.chats.values():
                bound = chat.data.get("project") or {}
                if bound.get("id") == project["id"] and bound.get("name") != project["name"]:
                    chat.data["project"] = dict(project)
                    chat.dirty = True
        self.post({"t": "project", "project": project})
        self.post({"t": "chats", "chats": self._list_chats()})

    def _bind(self, chat, bind):
        chat.data["project"] = dict(self.project) if bind and self.project else None
        chat.dirty = True
        chat.save()

    async def _autosave(self):
        while not self.stopped:
            await asyncio.sleep(SAVE_EVERY)
            await self._refresh_project()
            for chat in list(self.chats.values()):
                try:
                    chat.save()
                except OSError as exc:
                    log.warning("save %s: %s", chat.id, exc)

    def _cleanup_old(self):
        days = self.settings().get("cleanup_days") or 0
        if days <= 0:
            return
        limit = now() - days * 86400
        for entry in self.env.chats.iterdir():
            try:
                data = json.loads((entry / "chat.json").read_text())
                if data.get("updated", 0) < limit:
                    shutil.rmtree(entry, ignore_errors=True)
            except (OSError, ValueError):
                continue

    def _start_setup(self):
        if self.setup_task and not self.setup_task.done():
            return
        self.setup_task = self.loop.create_task(self._setup())

    async def _setup(self):
        self._set_setup({"state": "installing", "message": "Einrichtung startet …"})
        try:
            def progress(text):
                self.loop.call_soon_threadsafe(self._set_setup, {"state": "installing", "message": text})

            await asyncio.to_thread(self.env.bootstrap, progress)
        except Exception as exc:
            text = str(exc)
            self._set_setup({"state": "error", "message": text.splitlines()[0][:300], "log": text[-6000:]})
            self._set_auth({"state": "error", "message": "Die Einrichtung ist fehlgeschlagen."})
            return
        self._set_setup({"state": "ready"})
        await self._ensure_worker()

    def _set_setup(self, state):
        self.setup = state
        self.post({"t": "setup", "setup": state})

    def _set_auth(self, state):
        self.auth = state
        self.post({"t": "auth", "auth": state})

    async def _ensure_worker(self):
        if self.worker and self.worker.returncode is None:
            return True
        if self.setup.get("state") != "ready":
            self._start_setup()
            return False
        if self.worker_starting:
            return await self.worker_starting
        self.worker_starting = self.loop.create_future()
        ok = False
        proc = None
        try:
            env = self.env.agent_env({**self.settings(), "token": ""})
            proc = await asyncio.create_subprocess_exec(str(self.env.python), "-u", str(PACKAGE_DIR / "worker.py"), stdin=asyncio.subprocess.PIPE,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=str(self.env.home),
                                                        limit=256 * 1024 * 1024)
            self.worker = proc
            ready = self.loop.create_future()
            self.worker_reader = self.loop.create_task(self._read_worker(proc, ready))
            self.loop.create_task(self._read_worker_err(proc))
            await asyncio.wait_for(ready, 60)
            ok = True
        except Exception as exc:
            log.error("worker start failed: %s", exc)
            if self.worker is proc:
                self.worker = None
            if proc and proc.returncode is None:
                proc.kill()
                try:
                    await asyncio.wait_for(proc.wait(), 10)
                except asyncio.TimeoutError:
                    pass
            self._set_auth({"state": "error", "message": f"Agent-Prozess startet nicht: {exc}"})
        finally:
            fut, self.worker_starting = self.worker_starting, None
            fut.set_result(ok)
        if ok:
            await self._write_worker({"op": "auth.status"})
        return ok

    async def _stop_worker(self):
        proc, self.worker = self.worker, None
        if proc and proc.returncode is None:
            try:
                proc.stdin.close()
                await asyncio.wait_for(proc.wait(), 5)
            except Exception:
                proc.kill()

    async def _to_worker(self, op):
        if not await self._ensure_worker():
            return False
        return await self._write_worker(op)

    async def _write_worker(self, op):
        proc = self.worker
        if not proc or proc.returncode is not None or proc.stdin is None:
            return False
        try:
            proc.stdin.write((json.dumps(op, ensure_ascii=False) + "\n").encode())
            await proc.stdin.drain()
            return True
        except (OSError, RuntimeError) as exc:
            log.warning("worker write failed: %s", exc)
            return False

    async def _read_worker_err(self, proc):
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            log.info("worker: %s", line.decode("utf-8", "replace").rstrip())

    async def _read_worker(self, proc, ready):
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("ev") == "ready" and not ready.done():
                ready.set_result(True)
                continue
            try:
                self._on_worker(ev)
            except Exception as exc:
                log.exception("worker event failed: %s", exc)
        await proc.wait()
        if not ready.done():
            ready.set_exception(RuntimeError(f"exit {proc.returncode}"))
        if proc is not self.worker:
            return
        self.worker = None
        for chat_id, item_id in list(self.pending_turns.items()):
            chat = self.chats.get(chat_id)
            if chat:
                item = chat.find(item_id) or {"id": item_id, "role": "assistant", "parts": [], "refs": {}, "at": now()}
                if not item.get("done"):
                    item["done"] = True
                    item["error"] = "Der Agent-Prozess wurde beendet."
                    chat.upsert(item)
                    self.post({"t": "item", "chat": chat_id, "item": item})
                self._set_busy(chat, False)
        self.pending_turns.clear()

    def _on_worker(self, ev):
        kind = ev.get("ev")
        if kind == "auth":
            self._set_auth(ev.get("auth") or {"state": "error"})
        elif kind == "item":
            chat = self.chats.get(ev.get("chat"))
            item = ev.get("item")
            if chat and item:
                prev = chat.find(item.get("id"))
                if prev and prev.get("refs"):
                    item["refs"] = prev["refs"]
                chat.upsert(item)
                self.post({"t": "item", "chat": chat.id, "item": item})
        elif kind == "segment":
            self.loop.create_task(self._segment_end(ev))
        elif kind == "turn.end":
            self.loop.create_task(self._turn_end(ev))
        elif kind == "call":
            self.loop.create_task(self._worker_call(ev))

    async def _finish_item(self, chat, item_id):
        item = chat.find(item_id)
        if not item:
            return True
        refs = await asyncio.to_thread(self._snapshot_refs, chat, item)
        if chat.deleted:
            await asyncio.to_thread(shutil.rmtree, chat.root, True)
            return False
        item["refs"] = refs
        chat.upsert(item)
        self.post({"t": "item", "chat": chat.id, "item": item})
        return True

    async def _segment_end(self, ev):
        chat = self.chats.get(ev.get("chat"))
        if chat and not chat.deleted:
            await self._finish_item(chat, ev.get("item_id"))

    async def _turn_end(self, ev):
        chat = self.chats.get(ev.get("chat"))
        if self.pending_turns.get(ev.get("chat")) in [ev.get("item_id"), *(ev.get("dropped") or [])]:
            self.pending_turns.pop(ev.get("chat"), None)
        if not chat or chat.deleted:
            return
        if ev.get("session_id"):
            chat.data["session_id"] = ev["session_id"]
        if not await self._finish_item(chat, ev.get("item_id")):
            return
        if chat.id not in self.pending_turns:
            self._set_busy(chat, False)
        chat.save(force=True)
        if ev.get("auth_required"):
            await self._to_worker({"op": "auth.status"})

    def _snapshot_refs(self, chat, item):
        refs = dict(item.get("refs") or {})
        text = "\n".join(p.get("text", "") for p in item.get("parts", []) if p.get("type") == "text")
        for m in LINK.finditer(text):
            ref = decode_uri((m.group(1) or m.group(2) or "").strip().split("?", 1)[0])
            while ref.startswith("./"):
                ref = ref[2:]
            if not ref or re.match(r"^[a-z][a-z0-9+.-]*:", ref, re.I) or ref.startswith("#") or ref in refs:
                continue
            path = self._work_path(chat, ref)
            if not path or not path.is_file():
                continue
            try:
                refs[ref] = self._snapshot(chat, path)
            except OSError as exc:
                log.warning("snapshot %s: %s", ref, exc)
        return refs

    def _snapshot(self, chat, path):
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        name = f"{h.hexdigest()[:32]}.{snap_ext(path.name)}"
        chat.snaps.mkdir(parents=True, exist_ok=True)
        target = chat.snaps / name
        if not target.exists():
            tmp = target.with_suffix(target.suffix + ".tmp")
            shutil.copyfile(path, tmp)
            os.replace(tmp, target)
        return name

    def _work_path(self, chat, ref):
        ref = str(ref or "").strip()
        if not ref:
            return None
        work = chat.work.resolve()
        candidate = Path(ref)
        candidate = candidate if candidate.is_absolute() else work / candidate
        try:
            real = candidate.resolve()
        except OSError:
            return None
        if real != work and work not in real.parents:
            return None
        return real

    def _set_busy(self, chat, busy):
        chat.busy = busy
        self.post({"t": "busy", "chat": chat.id, "busy": busy})

    def _list_chats(self):
        out = []
        for entry in self.env.chats.iterdir():
            if not CHAT_ID.match(entry.name):
                continue
            chat = self.chats.get(entry.name)
            if chat:
                out.append(chat.summary())
                continue
            try:
                data = json.loads((entry / "chat.json").read_text())
                out.append(summarize(entry.name, data))
            except (OSError, ValueError):
                continue
        if self.project:
            for c in out:
                if c["project"] and c["project"]["id"] == self.project["id"]:
                    c["project"] = dict(self.project)
        out.sort(key=lambda c: c.get("updated", 0), reverse=True)
        return out

    def _load(self, chat_id):
        if not CHAT_ID.match(str(chat_id or "")):
            return None
        chat = self.chats.get(chat_id)
        if chat:
            return chat
        root = self.env.chats / chat_id
        try:
            data = json.loads((root / "chat.json").read_text())
        except (OSError, ValueError):
            return None
        chat = Chat(root, data)
        chat.work.mkdir(parents=True, exist_ok=True)
        self.chats[chat_id] = chat
        return chat

    def _new_chat(self, bind=True):
        chat_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        root = self.env.chats / chat_id
        (root / "work" / "uploads").mkdir(parents=True, exist_ok=True)
        (root / "snap").mkdir(parents=True, exist_ok=True)
        project = dict(self.project) if bind and self.project else None
        chat = Chat(root, {"id": chat_id, "title": "", "created": now(), "updated": now(), "session_id": None, "project": project, "items": []})
        chat.save(force=True)
        self.chats[chat_id] = chat
        return chat

    def _state(self):
        settings = self.settings()
        return {"t": "state", "auth": self.auth, "setup": self.setup, "chats": self._list_chats(), "settings": settings, "env": self.env_info(), "project": self.project,
                "printables": self._printables_state()}

    def _printables_state(self, extra=None):
        state = self.printables.status()
        login = self.printables_login
        if login and not state.get("connected"):
            state["url"] = login[1]
            if self.printables_busy is login:
                state["busy"] = True
        state.update(extra or {})
        return state

    def _post_printables(self, extra=None):
        self.post({"t": "printables", "printables": self._printables_state(extra)})

    async def _printables_code(self, code):
        login = self.printables_login
        if not login:
            self._post_printables({"error": "Bitte zuerst „Mit Printables verbinden“ wählen."})
            return
        if self.printables_busy is login:
            return
        self.printables_busy = login
        self._post_printables()
        result, error = None, None
        try:
            result = await asyncio.to_thread(printables.finish_login, login[0], code)
        except printables.PrintablesError as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("printables login failed")
            error = f"Anmeldung fehlgeschlagen: {exc}"
        if self.printables_busy is login:
            self.printables_busy = None
        if self.printables_login is not login:
            return
        if error is None:
            try:
                await asyncio.to_thread(self.printables.store, result)
            except OSError as exc:
                error = f"Anmeldung konnte nicht gespeichert werden: {exc}"
        if error is not None:
            self._post_printables({"error": error})
            return
        self.printables_login = None
        self._post_printables()
        name = result["user"].get("name") or ""
        self.post({"t": "toast", "level": "info", "text": f"Printables verbunden{' als ' + name if name else ''}."})

    async def _refresh_printables(self):
        was = self.printables.status().get("connected")
        try:
            ok = await asyncio.to_thread(self.printables.refresh)
        except Exception as exc:
            log.warning("printables refresh: %s", exc)
            return
        if was and not ok:
            self._post_printables()
            self.post({"t": "toast", "level": "error", "text": "Die Printables-Anmeldung ist abgelaufen. Bitte in den Einstellungen neu verbinden."})

    async def _printables_refresh_loop(self):
        while not self.stopped:
            await self._refresh_printables()
            await asyncio.sleep(60)

    async def _handle_safe(self, data):
        try:
            await self._handle(data if isinstance(data, dict) else {})
        except Exception as exc:
            log.exception("message %s failed", (data or {}).get("t") if isinstance(data, dict) else "?")
            self.post({"t": "toast", "level": "error", "text": f"Fehler: {exc}"})

    async def _handle(self, msg):
        t = msg.get("t")
        if t == "hello":
            if not self.project_known:
                self.project, self.project_known = await asyncio.to_thread(self._read_project), True
            self.post(self._state())
            if self.setup.get("state") == "ready":
                if await self._ensure_worker():
                    await self._to_worker({"op": "auth.status"})
            else:
                self._start_setup()
        elif t == "setup.retry":
            self._start_setup()
        elif t == "auth.status":
            await self._to_worker({"op": "auth.status"})
        elif t in ("auth.login", "auth.cancel", "auth.logout"):
            if self.setup.get("state") != "ready":
                self._set_auth({"state": "error", "message": "Die Einrichtung läuft noch. Bitte kurz warten."})
                self._start_setup()
                return
            await self._to_worker({"op": t})
        elif t == "auth.code":
            await self._to_worker({"op": "auth.code", "code": str(msg.get("code") or "")})
        elif t == "chat.new":
            await self._refresh_project()
            chat = self._new_chat(msg.get("project", True) is not False)
            self.post({"t": "chat", "chat": chat.summary(), "items": [], "waits": [], "req": str(msg.get("req") or "")})
            self.post({"t": "chats", "chats": self._list_chats()})
        elif t == "chat.open":
            chat = self._load(msg.get("chat"))
            if not chat:
                self.post({"t": "toast", "level": "error", "text": "Chat nicht gefunden."})
                self.post({"t": "chats", "chats": self._list_chats()})
                return
            self.post({"t": "chat", "chat": chat.summary(), "items": chat.data.get("items", []), "waits": self._wait_views(chat)})
        elif t == "chat.delete":
            chat_id = str(msg.get("chat") or "")
            if CHAT_ID.match(chat_id):
                gone = self.chats.pop(chat_id, None)
                if gone:
                    gone.deleted = True
                self.pending_turns.pop(chat_id, None)
                for uid in [u for u, up in self.uploads.items() if up["chat"] == chat_id]:
                    self._upload_cancel(uid)
                if self.worker and self.worker.returncode is None:
                    await self._write_worker({"op": "close", "chat": chat_id})
                await asyncio.to_thread(shutil.rmtree, self.env.chats / chat_id, True)
                self.chats.pop(chat_id, None)
            self.post({"t": "chats", "chats": self._list_chats()})
        elif t == "chat.rename":
            chat = self._load(msg.get("chat"))
            if chat:
                chat.data["title"] = str(msg.get("title") or "").strip()[:120]
                chat.dirty = True
                chat.save()
                self.post({"t": "chats", "chats": self._list_chats()})
        elif t == "chat.project":
            chat = self._load(msg.get("chat"))
            if chat:
                await self._refresh_project()
                if msg.get("bind") and not self.project:
                    self.post({"t": "toast", "level": "error", "text": "Im Slicer ist kein gespeichertes Projekt geöffnet."})
                    return
                self._bind(chat, bool(msg.get("bind")))
                self.post({"t": "chats", "chats": self._list_chats()})
        elif t == "send":
            await self._send(msg)
        elif t == "wait.cancel":
            chat = self._load(msg.get("chat"))
            if chat:
                self._wait_remove(chat, str(msg.get("id") or ""))
        elif t == "interrupt":
            chat_id = str(msg.get("chat") or "")
            if self.worker and self.worker.returncode is None:
                await self._to_worker({"op": "interrupt", "chat": chat_id})
        elif t == "upload.begin":
            self._upload_begin(msg)
        elif t == "upload.chunk":
            await self._upload_chunk(msg)
        elif t == "upload.end":
            await self._upload_end(msg)
        elif t == "upload.cancel":
            self._upload_cancel(msg.get("uid"))
        elif t == "file.resolve":
            await self._resolve(msg)
        elif t == "printables.status":
            self._post_printables()
        elif t == "printables.login":
            self.printables_login = printables.login_start()
            self._post_printables()
        elif t == "printables.code":
            await self._printables_code(str(msg.get("code") or ""))
        elif t == "printables.cancel":
            self.printables_login = None
            self._post_printables()
        elif t == "printables.logout":
            self.printables_login = None
            await asyncio.to_thread(self.printables.logout)
            self._post_printables()
        elif t == "settings.get":
            self.post({"t": "settings", "settings": self.settings()})
        elif t == "settings.save":
            await self._save_settings(msg.get("settings") or {})

    async def _save_settings(self, incoming):
        settings = self.settings()
        for k in DEFAULT_SETTINGS:
            if k in incoming:
                settings[k] = incoming[k]
        settings["instructions"] = str(settings.get("instructions") or "")[:20000]
        settings["model"] = str(settings.get("model") or "").strip()[:100]
        settings["token"] = str(settings.get("token") or "").strip()[:500]
        try:
            settings["cleanup_days"] = max(0, int(settings.get("cleanup_days") or 0))
        except (TypeError, ValueError):
            settings["cleanup_days"] = DEFAULT_SETTINGS["cleanup_days"]
        ok = await asyncio.to_thread(self.cap.save_config, json.dumps(settings))
        self.printers_cache = (0.0, "")
        self.post({"t": "settings", "settings": self.settings()})
        self.post({"t": "toast", "level": "info" if ok else "error", "text": "Einstellungen gespeichert." if ok else "Speichern fehlgeschlagen."})

    def _upload_begin(self, msg):
        uid = str(msg.get("uid") or "")
        chat = self._load(msg.get("chat"))
        size = int(msg.get("size") or 0)
        if not uid or not chat:
            self.post({"t": "upload.error", "uid": uid, "message": "Chat nicht gefunden."})
            return
        if size > MAX_UPLOAD:
            self.post({"t": "upload.error", "uid": uid, "message": "Datei ist größer als 1 GB."})
            return
        if uid in self.uploads:
            self.post({"t": "upload.error", "uid": uid, "message": "Upload läuft bereits."})
            return
        folder = chat.work / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / f".partial-{hashlib.sha256(uid.encode()).hexdigest()[:16]}"
        part.write_bytes(b"")
        self.uploads[uid] = {"chat": chat.id, "name": safe_name(msg.get("name")), "size": size, "part": part, "seq": -1, "written": 0, "file": None}
        self.post({"t": "upload.ready", "uid": uid})

    async def _upload_chunk(self, msg):
        uid = str(msg.get("uid") or "")
        up = self.uploads.get(uid)
        if not up or up.get("final") or up.get("busy"):
            self.post({"t": "upload.error", "uid": uid, "message": "Unbekannter Upload."})
            return
        seq = int(msg.get("seq") or 0)
        if seq != up["seq"] + 1:
            if seq <= up["seq"]:
                self.post({"t": "upload.ack", "uid": uid, "seq": seq})
                return
            self._upload_fail(uid, "Upload-Teil fehlt.")
            return
        try:
            raw = base64.b64decode(msg.get("data") or "", validate=False)
        except (ValueError, TypeError):
            self._upload_fail(uid, "Ungültige Daten.")
            return
        if up["written"] + len(raw) > max(up["size"], 0) or up["written"] + len(raw) > MAX_UPLOAD:
            self._upload_fail(uid, "Datei ist größer als angekündigt.")
            return

        def write():
            if up.get("cancelled"):
                return
            with open(up["part"], "ab") as fh:
                fh.write(raw)

        up["busy"] = True
        try:
            await asyncio.to_thread(write)
        except OSError as exc:
            up["busy"] = False
            self._upload_fail(uid, f"Schreiben fehlgeschlagen: {exc}")
            return
        up["busy"] = False
        if up.get("cancelled"):
            self._discard(up)
            return
        up["written"] += len(raw)
        up["seq"] = seq
        self.post({"t": "upload.ack", "uid": uid, "seq": seq})

    async def _upload_end(self, msg):
        uid = str(msg.get("uid") or "")
        up = self.uploads.get(uid)
        if not up or up.get("final") or up.get("busy"):
            self.post({"t": "upload.error", "uid": uid, "message": "Unbekannter Upload."})
            return
        chat = self._load(up["chat"])
        if not chat:
            self._upload_fail(uid, "Chat nicht gefunden.")
            return
        if up["written"] != up["size"]:
            self._upload_fail(uid, "Upload unvollständig.")
            return
        folder = chat.work / "uploads"
        name = up["name"]
        stem, dot, ext = name.partition(".")
        target = folder / name
        n = 2
        while target.exists():
            target = folder / (f"{stem}-{n}{dot}{ext}")
            n += 1
        os.replace(up["part"], target)
        up["target"] = target
        up["file"] = {"name": target.name, "path": f"uploads/{target.name}", "size": up["written"]}
        up["final"] = True
        self.post({"t": "upload.done", "uid": uid, "file": up["file"]})

    def _discard(self, up):
        path = up.get("target") if up.get("final") else up.get("part")
        if path:
            try:
                path.unlink()
            except OSError:
                pass

    def _upload_fail(self, uid, message):
        self._upload_cancel(uid)
        self.post({"t": "upload.error", "uid": uid, "message": message})

    def _upload_cancel(self, uid):
        up = self.uploads.pop(str(uid or ""), None)
        if not up:
            return
        up["cancelled"] = True
        if not up.get("busy"):
            self._discard(up)

    async def _printers(self, settings):
        at, text = self.printers_cache
        if text and time.monotonic() - at < PRINTERS_TTL:
            return text
        text = await asyncio.to_thread(describe_printers, self.env, settings)
        self.printers_cache = (time.monotonic(), text)
        return text

    def _content(self, chat, text, files):
        lines = [text.strip()] if text.strip() else []
        blocks = []
        if files:
            lines.append("\nAttached files (in the working directory):")
            for f in files:
                lines.append(f"- {f['path']} ({human_size(f['size'])})")
        for f in files:
            ext = ext_of(f["name"])
            path = chat.work / f["path"]
            try:
                size = path.stat().st_size
                if ext in IMAGE_MEDIA and size <= MAX_INLINE_IMAGE:
                    blocks.append({"type": "image", "source": {"type": "base64", "media_type": IMAGE_MEDIA[ext], "data": base64.b64encode(path.read_bytes()).decode()}})
                elif ext == "pdf" and size <= MAX_INLINE_PDF:
                    blocks.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(path.read_bytes()).decode()}, "title": f["name"]})
            except OSError:
                continue
        return [{"type": "text", "text": "\n".join(lines) or "(no text)"}] + blocks

    async def _send(self, msg):
        chat = self._load(msg.get("chat"))
        if not chat:
            self.post({"t": "toast", "level": "error", "text": "Chat nicht gefunden."})
            return
        steer = chat.busy and chat.id in self.pending_turns
        if self.auth.get("state") != "signed_in":
            self.post({"t": "toast", "level": "error", "text": "Bitte zuerst bei Claude anmelden."})
            return
        text = str(msg.get("text") or "")
        files = []
        for uid in msg.get("uploads") or []:
            up = self.uploads.pop(str(uid), None)
            if up and up.get("file") and up["chat"] == chat.id:
                files.append(up["file"])
        if not text.strip() and not files:
            return
        user_item = {"id": "u-" + secrets.token_hex(6), "role": "user", "text": text, "files": files, "at": now()}
        if not chat.data.get("title"):
            title = re.sub(r"\s+", " ", text).strip() or (files[0]["name"] if files else "Neuer Chat")
            chat.data["title"] = title[:60] + ("…" if len(title) > 60 else "")
        await self._start_turn(chat, user_item, steer, lambda: self._content(chat, text, files))

    async def _start_turn(self, chat, user_item, steer, make_content):
        chat.upsert(user_item)
        self.post({"t": "item", "chat": chat.id, "item": user_item})
        item_id = "a-" + secrets.token_hex(6)
        pending = {"id": item_id, "role": "assistant", "parts": [], "refs": {}, "at": now(), "done": False}
        chat.upsert(pending)
        self.post({"t": "item", "chat": chat.id, "item": pending})
        self._set_busy(chat, True)
        self.post({"t": "chats", "chats": self._list_chats()})
        chat.save(force=True)
        error = "Der Agent ist nicht bereit."
        sent = False
        try:
            await self._refresh_printables()
            settings = self.settings()
            printers = await self._printers(settings)
            content = await asyncio.to_thread(make_content)
            agent = self.env.agent_env(settings)
            op = {
                "op": "turn",
                "chat": chat.id,
                "item_id": item_id,
                "session_id": chat.data.get("session_id"),
                "cwd": str(chat.work),
                "snap_dir": str(chat.snaps),
                "system": build_system_prompt(printers, settings.get("instructions"), chat.data.get("project"), self.project),
                "model": settings.get("model") or "",
                "mcp": self.env.mcp_servers(settings),
                "env": {"PANCAKE_URL": agent.get("PANCAKE_URL", ""), "PANCAKE_TOKEN": agent.get("PANCAKE_TOKEN", "")},
                "content": content,
                "steer": steer,
            }
            if chat.deleted:
                return
            self.pending_turns[chat.id] = item_id
            sent = await self._to_worker(op)
        except Exception as exc:
            log.exception("send failed")
            error = f"Senden fehlgeschlagen: {exc}"
        if sent or chat.deleted:
            return
        if self.pending_turns.get(chat.id) == item_id:
            self.pending_turns.pop(chat.id, None)
        pending.update({"done": True, "error": error})
        chat.upsert(pending)
        self.post({"t": "item", "chat": chat.id, "item": pending})
        if not steer:
            self._set_busy(chat, False)

    async def _resolve(self, msg):
        req = str(msg.get("req") or "")
        chat = self._load(msg.get("chat"))
        if not chat:
            self.post({"t": "file", "req": req, "ok": False, "message": "Chat nicht gefunden."})
            return
        snap = str(msg.get("snap") or "")
        display = str(msg.get("path") or snap)
        if snap:
            if not SNAP_NAME.match(snap):
                self.post({"t": "file", "req": req, "ok": False, "message": "Ungültiger Verweis."})
                return
            path = chat.snaps / snap
        else:
            path = self._work_path(chat, display)
        if not path or not path.is_file():
            self.post({"t": "file", "req": req, "ok": False, "message": "Datei nicht verfügbar."})
            return
        name = os.path.basename(display) or path.name
        ext = ext_of(name) or ext_of(path.name)
        kind = kind_of(ext)
        try:
            offer = await self._offer(path, name)
            out = {"t": "file", "req": req, "ok": True, "id": offer, "name": name, "size": path.stat().st_size, "kind": kind, "ext": ext}
            if ext in ("step", "stp"):
                preview = await self._step_preview(chat, path)
                if preview:
                    out["previewId"] = await self._offer(preview, Path(name).stem + ".stl")
            self.post(out)
        except Exception as exc:
            self.post({"t": "file", "req": req, "ok": False, "message": f"Datei kann nicht bereitgestellt werden: {exc}"})

    async def _offer(self, path, name):
        st = path.stat()
        key = (str(path), st.st_size, st.st_mtime_ns, name)
        cached = self.offers.get(key)
        if cached and time.monotonic() - cached[1] < 6 * 3600:
            return cached[0]
        backend = _runtime.require_backend()
        result = await asyncio.to_thread(backend.channel.request, "files.offer", {"path": str(path), "name": name, "plugin": self.key, "silent": True}, 60)
        offer_id = (result or {}).get("id")
        if not offer_id:
            raise RuntimeError("no offer id")
        self.offers[key] = (offer_id, time.monotonic())
        return offer_id

    async def _step_preview(self, chat, path):
        digest = hashlib.sha256(f"{path}:{path.stat().st_size}:{path.stat().st_mtime_ns}".encode()).hexdigest()[:32]
        target = chat.snaps / f"{digest}.preview.stl"
        if target.exists():
            return target
        if not self.env.ready():
            return None
        running = self.previews.get(target)
        if running:
            return await asyncio.shield(running)
        task = self.loop.create_task(self._build_preview(path, target))
        self.previews[target] = task
        try:
            return await asyncio.shield(task)
        finally:
            if task.done():
                self.previews.pop(target, None)

    async def _build_preview(self, path, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.stem}.{secrets.token_hex(4)}.stl")
        proc = await asyncio.create_subprocess_exec(str(self.env.venv / "bin" / "printkit"), "preview", str(path), str(tmp), stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.PIPE, env=self.env.agent_env(self.settings()))
        try:
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 180)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return None
            if proc.returncode != 0 or not tmp.exists():
                log.warning("step preview failed: %s", (err or b"").decode("utf-8", "replace")[-500:])
                return None
            os.replace(tmp, target)
            return target
        finally:
            self.previews.pop(target, None)
            try:
                tmp.unlink()
            except OSError:
                pass

    def _waiting_chats(self):
        out = []
        for entry in self.env.chats.iterdir():
            if not CHAT_ID.match(entry.name):
                continue
            try:
                data = json.loads((entry / "chat.json").read_text())
            except (OSError, ValueError):
                continue
            if data.get("waits"):
                out.append(entry.name)
        return out

    def _wait_views(self, chat):
        return [waits.view(w, self.wait_last.get(w["id"]), self.wait_error.get(w["id"])) for w in chat.data.get("waits") or []]

    def _post_waits(self, chat):
        self.post({"t": "waits", "chat": chat.id, "waits": self._wait_views(chat)})

    def _wait_forget(self, wait_id):
        for d in (self.wait_next, self.wait_last, self.wait_error):
            d.pop(wait_id, None)

    def _wait_remove(self, chat, wait_id):
        before = chat.data.get("waits") or []
        kept = [w for w in before if w.get("id") != wait_id]
        if len(kept) == len(before):
            return False
        chat.data["waits"] = kept
        self._wait_forget(wait_id)
        chat.dirty = True
        chat.save()
        self._post_waits(chat)
        return True

    async def _wait_fetch(self, w):
        try:
            return await asyncio.to_thread(self.env.api_get, waits.source_path(w), self.settings()), None, False
        except urllib.error.HTTPError as exc:
            return None, f"HTTP {exc.code}", exc.code in (400, 404, 410)
        except (OSError, ValueError, RuntimeError) as exc:
            return None, str(exc) or type(exc).__name__, False

    async def _worker_call(self, ev):
        try:
            ok, text = await self._wait_call(self._load(ev.get("chat")), str(ev.get("method") or ""), ev.get("args") or {})
        except waits.WaitError as exc:
            ok, text = False, str(exc)
        except Exception as exc:
            log.exception("worker call failed")
            ok, text = False, f"{type(exc).__name__}: {exc}"
        await self._write_worker({"op": "reply", "id": ev.get("id"), "ok": ok, "text": text})

    async def _wait_call(self, chat, method, args):
        if not chat or chat.deleted:
            return False, "This chat no longer exists."
        t = now()
        items = chat.data.setdefault("waits", [])
        if method == "wait.list":
            if not items:
                return True, "No pending waits."
            return True, "\n".join(waits.listing(w, t, self.wait_last.get(w["id"]), self.wait_error.get(w["id"])) for w in items)
        if method == "wait.cancel":
            wait_id = str(args.get("id") or "")
            if self._wait_remove(chat, wait_id):
                return True, f"Cancelled {wait_id}."
            return False, f"No pending wait with id {wait_id}."
        if method != "wait.add":
            return False, f"Unknown method {method}."
        if waits.remaining(items) >= waits.MAX_ACTIVE:
            raise waits.WaitError(f"This chat already has {waits.MAX_ACTIVE} pending waits; cancel one first.")
        w = waits.build(args if isinstance(args, dict) else {}, t)
        note = ""
        if w["source"]["kind"] != "time":
            data, error, fatal = await self._wait_fetch(w)
            if fatal:
                raise waits.WaitError(f"Cannot read {waits.source_path(w)}: {error}. Check the printer or slice id.")
            if error:
                if w["op"] == "changed":
                    raise waits.WaitError(f"Cannot read the current value to compare against: {error}")
                note = f" The first poll failed ({error}); it keeps trying."
            else:
                current = waits.lookup(data, w["field"])
                if w["op"] == "changed":
                    w["baseline"] = current
                elif w["not_before"] <= t and waits.matches(w, current):
                    raise waits.WaitError(f"The condition already holds now ({w['field']} = {json.dumps(current, ensure_ascii=False)}); nothing was registered.")
                self.wait_last[w["id"]] = current
                note = f" Current value: {json.dumps(current, ensure_ascii=False)}."
                if current is None:
                    note += f" The field {w['field']} is missing or empty in that JSON right now; check the path if that is unexpected."
            self.wait_next[w["id"]] = max(t, w["not_before"]) + waits.POLL_SECONDS[w["source"]["kind"]]
        if chat.deleted:
            return False, "This chat no longer exists."
        items = chat.data.setdefault("waits", [])
        items.append(w)
        chat.dirty = True
        chat.save(force=True)
        self._post_waits(chat)
        kind = w["source"]["kind"]
        when = f"fires in {round(w['at'] - t)} s" if kind == "time" else f"polls every {waits.POLL_SECONDS[kind]} s, expires in {round((w['expires'] - t) / 60)} min"
        return True, f"Registered {w['id']} ({when}).{note} End your turn now; a new message arrives when it fires."

    async def _wait_loop(self):
        while not self.stopped:
            await asyncio.sleep(WAIT_TICK)
            try:
                await self._check_waits()
            except Exception:
                log.exception("waits failed")

    async def _check_waits(self):
        polled = {}
        for chat in list(self.chats.values()):
            if chat.deleted or not chat.data.get("waits"):
                continue
            changed = False
            for w in list(chat.data["waits"]):
                if w.get("status") != "pending":
                    continue
                t = now()
                kind = w["source"]["kind"]
                if kind == "time":
                    if t >= w["at"]:
                        changed = self._wait_due(chat, w, "timer")
                    continue
                if t >= w["expires"]:
                    changed = self._wait_due(chat, w, "timeout", self.wait_last.get(w["id"]), self.wait_error.get(w["id"]))
                    continue
                if t < w["not_before"] or t < self.wait_next.get(w["id"], 0):
                    continue
                self.wait_next[w["id"]] = t + waits.POLL_SECONDS[kind]
                key = waits.source_path(w)
                if key not in polled:
                    polled[key] = await self._wait_fetch(w)
                if chat.deleted:
                    break
                data, error, fatal = polled[key]
                if error:
                    if fatal:
                        changed = self._wait_due(chat, w, "error", None, error)
                    elif self.wait_error.get(w["id"]) != error:
                        self.wait_error[w["id"]] = error
                        changed = True
                    continue
                current = waits.lookup(data, w["field"])
                if self.wait_last.get(w["id"]) != current or w["id"] in self.wait_error:
                    self.wait_last[w["id"]] = current
                    self.wait_error.pop(w["id"], None)
                    changed = True
                if waits.matches(w, current, w.get("baseline")):
                    changed = self._wait_due(chat, w, "met", current)
            if chat.deleted:
                continue
            if changed:
                self._post_waits(chat)
            await self._deliver_waits(chat)

    def _wait_due(self, chat, w, outcome, value=None, detail=None):
        w["status"] = "due"
        w["fired"] = {"outcome": outcome, "value": value, "detail": detail, "at": now()}
        chat.dirty = True
        return True

    async def _deliver_waits(self, chat):
        if self.auth.get("state") != "signed_in" or self.setup.get("state") != "ready":
            return
        for w in [w for w in chat.data.get("waits") or [] if w.get("status") == "due"]:
            if chat.deleted:
                return
            chat.data["waits"] = [x for x in chat.data.get("waits") or [] if x is not w]
            self._wait_forget(w["id"])
            chat.dirty = True
            self._post_waits(chat)
            item = {"id": "t-" + secrets.token_hex(6), "role": "trigger", "text": waits.fired_text(w), "wait": w["id"], "note": w["note"], "at": now()}
            message = waits.agent_message(w, now())
            steer = chat.busy and chat.id in self.pending_turns
            await self._start_turn(chat, item, steer, lambda m=message: [{"type": "text", "text": m}])
