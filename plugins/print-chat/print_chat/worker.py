import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from collections import deque
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

import waits

LOGIN_URL = re.compile(r"https://(?:claude\.ai|platform\.claude\.com|console\.anthropic\.com)/oauth/authorize\S*")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
AUTH_HINT = re.compile(r"/login|not logged in|invalid api key|oauth token|authentication_error|401|token has expired|please run", re.I)
IDLE_SECONDS = 20 * 60
OUTPUT_LIMIT = 6000
INPUT_LIMIT = 6000
FLUSH_EVERY = 0.15

_out_lock = asyncio.Lock()
CALLS = {}
CALL_TIMEOUT = 30


async def emit(obj):
    data = json.dumps(obj, ensure_ascii=False) + "\n"
    async with _out_lock:
        sys.stdout.write(data)
        sys.stdout.flush()


def log(text):
    sys.stderr.write(text.rstrip() + "\n")
    sys.stderr.flush()


async def call(chat, method, args):
    rid = secrets.token_hex(8)
    fut = asyncio.get_running_loop().create_future()
    CALLS[rid] = fut
    try:
        await emit({"ev": "call", "id": rid, "chat": chat, "method": method, "args": args})
        return await asyncio.wait_for(fut, CALL_TIMEOUT)
    finally:
        CALLS.pop(rid, None)


def chat_server(chat):
    async def run(method, args):
        try:
            reply = await call(chat, method, args or {})
        except asyncio.TimeoutError:
            reply = {"ok": False, "text": "The chat host did not answer in time."}
        return {"content": [{"type": "text", "text": str(reply.get("text") or "")}], "is_error": not reply.get("ok")}

    @tool("wait_register", waits.DESCRIPTION, waits.SCHEMA)
    async def wait_register(args):
        return await run("wait.add", args)

    @tool("wait_list", "List this chat's pending wait triggers with their current values.", {"type": "object", "properties": {}})
    async def wait_list(args):
        return await run("wait.list", {})

    @tool("wait_cancel", "Cancel a pending wait trigger by id.", {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
    async def wait_cancel(args):
        return await run("wait.cancel", args)

    server = create_sdk_mcp_server("chat", tools=[wait_register, wait_list, wait_cancel])
    server["alwaysLoad"] = True
    return server


def cli_path():
    import claude_agent_sdk

    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    if bundled.is_file():
        mode = bundled.stat().st_mode
        if not mode & stat.S_IXUSR:
            bundled.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return str(bundled)
    from shutil import which

    found = which("claude")
    if not found:
        raise RuntimeError("Claude Code CLI not found")
    return found


async def run_cli(*args, timeout=60):
    proc = await asyncio.create_subprocess_exec(cli_path(), *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("Claude Code CLI did not answer in time")
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def auth_status():
    try:
        _, out, err = await run_cli("auth", "status", "--json", timeout=30)
        data = json.loads(out)
    except Exception as exc:
        return {"state": "error", "message": f"Status konnte nicht gelesen werden: {exc}"}
    if not data.get("loggedIn"):
        return {"state": "signed_out"}
    return {"state": "signed_in", "email": data.get("email") or "", "org": data.get("orgName") or "", "plan": data.get("subscriptionType") or data.get("planTier") or "",
            "expires": data.get("loginExpiresAt"), "method": data.get("authMethod") or ""}


class Login:
    def __init__(self):
        self.proc = None
        self.output = ""
        self.reader = None
        self.url_sent = False
        self.state = None

    def active(self):
        return self.proc is not None and self.proc.returncode is None and self.state is not None

    async def _emit(self, state):
        self.state = state
        await emit({"ev": "auth", "auth": state})

    async def start(self):
        await self.cancel()
        self.output = ""
        self.url_sent = False
        env = dict(os.environ)
        env["BROWSER"] = "print-chat-no-browser"
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        try:
            self.proc = await asyncio.create_subprocess_exec(cli_path(), "auth", "login", "--claudeai", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                             stderr=asyncio.subprocess.STDOUT, env=env)
        except Exception as exc:
            self.proc = None
            self.state = None
            await emit({"ev": "auth", "auth": {"state": "error", "message": f"Anmeldung startet nicht: {exc}"}})
            return
        await self._emit({"state": "starting"})
        self.reader = asyncio.create_task(self._read(self.proc))

    async def _read(self, proc):
        try:
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                self.output += ANSI.sub("", chunk.decode("utf-8", "replace"))
                if not self.url_sent:
                    m = LOGIN_URL.search(self.output)
                    if m and re.search(r"\s", self.output[m.end():m.end() + 1] or ""):
                        self.url_sent = True
                        await self._emit({"state": "login_url", "url": m.group(0)})
            code = await proc.wait()
        except asyncio.CancelledError:
            return
        if proc is not self.proc:
            return
        self.proc = None
        self.state = None
        status = await auth_status()
        if status.get("state") == "signed_in":
            await emit({"ev": "auth", "auth": status})
        elif code == 0 and not self.url_sent:
            await emit({"ev": "auth", "auth": status})
        else:
            tail = "\n".join(line for line in self.output.strip().splitlines()[-4:] if "oauth/authorize" not in line)
            await emit({"ev": "auth", "auth": {"state": "error", "message": tail or "Anmeldung fehlgeschlagen."}})

    async def code(self, code):
        proc = self.proc
        if not proc or proc.stdin is None:
            await emit({"ev": "auth", "auth": {"state": "error", "message": "Es läuft keine Anmeldung. Bitte neu starten."}})
            return
        await self._emit({"state": "verifying"})
        try:
            proc.stdin.write((code.strip() + "\n").encode())
            await proc.stdin.drain()
        except (OSError, RuntimeError) as exc:
            if proc is self.proc:
                self.proc = None
                self.state = None
                proc.kill()
            await emit({"ev": "auth", "auth": {"state": "error", "message": f"Die Anmeldung ist abgelaufen ({exc}). Bitte neu starten."}})
            return
        try:
            await asyncio.wait_for(proc.wait(), 120)
        except asyncio.TimeoutError:
            proc.kill()

    async def cancel(self):
        self.state = None
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            proc.kill()
            await proc.wait()
        if self.reader:
            self.reader.cancel()
            self.reader = None


def short_json(value, limit=INPUT_LIMIT):
    try:
        text = json.dumps(value, ensure_ascii=False, indent=1)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + " …"


def prompt(content, session_id):
    async def gen():
        yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None, "session_id": session_id or "default"}
    return gen()


def first_text(content):
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            return block.get("text") or ""
    return ""


def message_text(msg):
    if isinstance(msg.content, str):
        return msg.content
    for block in msg.content:
        if isinstance(block, TextBlock):
            return block.text
    return ""


def is_echo(msg):
    return isinstance(msg.content, str) or not any(isinstance(b, ToolResultBlock) for b in msg.content)


class Turn:
    def __init__(self, chat, item_id, snap_dir):
        self.chat = chat
        self.snap_dir = Path(snap_dir)
        self.item = {"id": item_id, "role": "assistant", "parts": [], "refs": {}, "at": time.time(), "done": False}
        self.tools = {}
        self.blocks = {}
        self.streamed = set()
        self.message = None
        self.dirty = True
        self.session_id = None
        self.auth_required = False

    def part(self, kind, **extra):
        p = {"type": kind, **extra}
        self.item["parts"].append(p)
        self.dirty = True
        return p

    def stream(self, event):
        kind = event.get("type")
        if kind == "message_start":
            self.message = (event.get("message") or {}).get("id")
            self.blocks = {}
        elif kind == "content_block_start":
            cb = event.get("content_block") or {}
            ctype = cb.get("type")
            if ctype == "text":
                p = self.part("text", text=cb.get("text") or "")
            elif ctype == "thinking":
                p = self.part("thinking", text="")
            elif ctype in ("tool_use", "server_tool_use"):
                p = self.tools.get(cb.get("id"))
                if p is None:
                    p = self.part("tool", id=cb.get("id") or "", name=cb.get("name") or "", input="", status="running")
                    self.tools[p["id"]] = p
            else:
                return
            self.blocks[event.get("index")] = p
            if self.message:
                self.streamed.add(self.message)
        elif kind == "content_block_delta":
            p = self.blocks.get(event.get("index"))
            delta = event.get("delta") or {}
            if p is None:
                return
            dtype = delta.get("type")
            if dtype == "text_delta":
                p["text"] += delta.get("text") or ""
            elif dtype == "thinking_delta":
                p["text"] += delta.get("thinking") or ""
            elif dtype == "input_json_delta" and p["type"] == "tool":
                if len(p["input"]) < INPUT_LIMIT:
                    p["input"] += delta.get("partial_json") or ""
            else:
                return
            self.dirty = True

    def assistant(self, msg):
        streamed = msg.message_id in self.streamed if getattr(msg, "message_id", None) else False
        for block in msg.content:
            if isinstance(block, ToolUseBlock):
                p = self.tools.get(block.id)
                if p is None:
                    p = self.part("tool", id=block.id, name=block.name, input="", status="running")
                    self.tools[block.id] = p
                p["input"] = short_json(block.input)
                self.dirty = True
            elif isinstance(block, TextBlock) and not streamed and block.text.strip():
                if not any(p.get("type") == "text" and p.get("text") == block.text for p in self.item["parts"]):
                    self.part("text", text=block.text)
            elif isinstance(block, ThinkingBlock) and not streamed and block.thinking.strip():
                self.part("thinking", text=block.thinking)
        if getattr(msg, "error", None):
            self.item["error"] = str(msg.error)
            if AUTH_HINT.search(str(msg.error)):
                self.auth_required = True

    def save_image(self, data, media):
        raw = base64.b64decode(data)
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}.get(media, "png")
        name = hashlib.sha256(raw).hexdigest()[:32] + "." + ext
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        target = self.snap_dir / name
        if not target.exists():
            target.write_bytes(raw)
        return name

    def user(self, msg):
        if not isinstance(msg.content, list):
            return
        for block in msg.content:
            if not isinstance(block, ToolResultBlock):
                continue
            p = self.tools.get(block.tool_use_id)
            if p is None:
                continue
            p["status"] = "error" if block.is_error else "done"
            texts, images = [], []
            content = block.content
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "text":
                        texts.append(c.get("text") or "")
                    elif c.get("type") == "image":
                        src = c.get("source") or {}
                        if src.get("type") == "base64" and src.get("data"):
                            try:
                                images.append(self.save_image(src["data"], src.get("media_type") or "image/png"))
                            except Exception as exc:
                                log(f"image save failed: {exc}")
            text = "\n".join(t for t in texts if t)
            p["output"] = text if len(text) <= OUTPUT_LIMIT else text[:OUTPUT_LIMIT] + "\n…"
            if images:
                p["images"] = images
            self.dirty = True

    def result(self, msg):
        self.item["done"] = True
        self.session_id = msg.session_id or self.session_id
        if msg.is_error:
            reason = msg.result or "; ".join(str(e) for e in (msg.errors or [])) or msg.subtype
            if msg.subtype != "error_during_execution" or reason != msg.subtype:
                self.item["error"] = str(reason)
            if AUTH_HINT.search(str(reason)) or msg.api_error_status == 401:
                self.auth_required = True
        for p in self.tools.values():
            if p["status"] == "running":
                p["status"] = "error" if msg.is_error else "done"
        self.dirty = True

    async def switch(self, item_id):
        self.item["done"] = True
        for p in self.tools.values():
            if p["status"] == "running":
                p["status"] = "done"
        await self.flush(force=True)
        await emit({"ev": "segment", "chat": self.chat, "item_id": self.item["id"]})
        self.item = {"id": item_id, "role": "assistant", "parts": [], "refs": {}, "at": time.time(), "done": False}
        self.tools = {}
        self.blocks = {}
        self.dirty = True

    async def flush(self, force=False):
        if self.dirty or force:
            self.dirty = False
            await emit({"ev": "item", "chat": self.chat, "item": self.item})


class Session:
    def __init__(self, chat):
        self.chat = chat
        self.client = None
        self.fingerprint = None
        self.lock = asyncio.Lock()
        self.used = time.monotonic()
        self.stderr = deque(maxlen=40)
        self.turn = None
        self.closed = False
        self.pending = None

    async def close(self, final=False):
        if final:
            self.closed = True
        client, self.client = self.client, None
        self.fingerprint = None
        if client:
            try:
                await client.disconnect()
            except Exception as exc:
                log(f"disconnect {self.chat}: {exc}")

    async def ensure(self, op):
        fp = hashlib.sha256(json.dumps([op.get("system"), op.get("model"), op.get("mcp"), op.get("cwd"), op.get("env")], sort_keys=True).encode()).hexdigest()
        if self.client and fp == self.fingerprint:
            return
        await self.close()
        options = ClaudeAgentOptions(
            cwd=op["cwd"],
            permission_mode="bypassPermissions",
            system_prompt={"type": "preset", "preset": "claude_code", "append": op.get("system") or ""},
            mcp_servers={**(op.get("mcp") or {}), "chat": chat_server(self.chat)},
            setting_sources=["user"],
            skills="all",
            resume=op.get("session_id") or None,
            model=op.get("model") or None,
            include_partial_messages=True,
            extra_args={"replay-user-messages": None},
            max_buffer_size=64 * 1024 * 1024,
            env=op.get("env") or {},
            cli_path=cli_path(),
            stderr=lambda line: (self.stderr.append(line), log(f"[{self.chat}] {line}")),
        )
        client = ClaudeSDKClient(options)
        await client.connect()
        if self.closed:
            try:
                await client.disconnect()
            finally:
                raise RuntimeError("Der Chat wurde gelöscht.")
        self.client = client
        self.fingerprint = fp

    async def run(self, op):
        async with self.lock:
            self.used = time.monotonic()
            turn = Turn(self.chat, op["item_id"], op["snap_dir"])
            turn.session_id = op.get("session_id")
            self.turn = turn
            ticker = asyncio.create_task(self._tick(turn))
            ok = True
            dropped = []
            try:
                await self.ensure(op)
                content = op.get("content") or [{"type": "text", "text": ""}]
                self.pending = deque([{"text": first_text(content), "item_id": None}])
                await self.client.query(prompt(content, turn.session_id))
                async for msg in self.client.receive_messages():
                    if isinstance(msg, StreamEvent):
                        if msg.parent_tool_use_id is None:
                            turn.stream(msg.event)
                    elif isinstance(msg, AssistantMessage):
                        if msg.parent_tool_use_id is None:
                            turn.assistant(msg)
                    elif isinstance(msg, UserMessage):
                        if msg.parent_tool_use_id is not None:
                            continue
                        if is_echo(msg):
                            if self.pending and message_text(msg) == self.pending[0]["text"]:
                                entry = self.pending.popleft()
                                if entry["item_id"]:
                                    await turn.switch(entry["item_id"])
                        else:
                            turn.user(msg)
                    elif isinstance(msg, SystemMessage):
                        sid = (msg.data or {}).get("session_id")
                        if msg.subtype == "init" and sid:
                            turn.session_id = sid
                    elif isinstance(msg, ResultMessage):
                        turn.result(msg)
                        if not self.pending or self.pending[0]["item_id"] is None:
                            break
            except Exception as exc:
                ok = False
                detail = "\n".join(list(self.stderr)[-6:])
                text = f"{type(exc).__name__}: {exc}"
                if detail:
                    text += "\n" + detail
                turn.item["error"] = text
                turn.item["done"] = True
                if AUTH_HINT.search(text):
                    turn.auth_required = True
                await self.close()
            finally:
                ticker.cancel()
                leftover, self.pending = list(self.pending or []), None
                for entry in leftover:
                    if entry["item_id"]:
                        dropped.append(entry["item_id"])
                        await emit({"ev": "item", "chat": self.chat, "item": {"id": entry["item_id"], "role": "assistant", "parts": [], "refs": {}, "at": time.time(),
                                                                             "done": True, "error": "Diese Nachricht wurde nicht mehr verarbeitet."}})
                turn.item["done"] = True
                for p in turn.tools.values():
                    if p["status"] == "running":
                        p["status"] = "error"
                await turn.flush(force=True)
                self.turn = None
                self.used = time.monotonic()
            await emit({"ev": "turn.end", "chat": self.chat, "item_id": turn.item["id"], "session_id": turn.session_id, "ok": ok and not turn.item.get("error"),
                        "auth_required": turn.auth_required, "dropped": dropped})

    async def _tick(self, turn):
        try:
            while True:
                await asyncio.sleep(FLUSH_EVERY)
                await turn.flush()
        except asyncio.CancelledError:
            pass

    async def steer(self, op):
        if not (self.client and self.turn and self.pending is not None):
            return False
        content = op.get("content") or [{"type": "text", "text": ""}]
        self.pending.append({"text": first_text(content), "item_id": op["item_id"]})
        await self.client.query(prompt(content, self.turn.session_id))
        return True

    async def interrupt(self):
        if self.client and self.turn:
            try:
                await self.client.interrupt()
            except Exception as exc:
                log(f"interrupt {self.chat}: {exc}")


class Worker:
    def __init__(self):
        self.sessions = {}
        self.login = Login()
        self.tasks = set()

    def session(self, chat):
        s = self.sessions.get(chat)
        if s is None:
            s = self.sessions[chat] = Session(chat)
        return s

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            exc = task.exception()
            log(f"task failed: {type(exc).__name__}: {exc}")

    async def handle(self, op):
        kind = op.get("op")
        if kind == "auth.status":
            if self.login.active():
                await emit({"ev": "auth", "auth": self.login.state})
            else:
                await emit({"ev": "auth", "auth": await auth_status()})
        elif kind == "auth.login":
            await self.login.start()
        elif kind == "auth.code":
            self.spawn(self.login.code(str(op.get("code") or "")))
        elif kind == "auth.cancel":
            await self.login.cancel()
            await emit({"ev": "auth", "auth": await auth_status()})
        elif kind == "auth.logout":
            for s in list(self.sessions.values()):
                await s.close()
            try:
                await run_cli("auth", "logout", timeout=30)
            except Exception as exc:
                log(f"logout: {exc}")
            await emit({"ev": "auth", "auth": await auth_status()})
        elif kind == "turn":
            s = self.session(op["chat"])
            if not (op.get("steer") and await s.steer(op)):
                self.spawn(s.run(op))
        elif kind == "interrupt":
            s = self.sessions.get(op.get("chat"))
            if s:
                await s.interrupt()
        elif kind == "close":
            s = self.sessions.pop(op.get("chat"), None)
            if s:
                await s.close(final=True)
        elif kind == "reply":
            fut = CALLS.get(op.get("id"))
            if fut and not fut.done():
                fut.set_result(op)
        elif kind == "ping":
            await emit({"ev": "pong"})

    async def reap(self):
        while True:
            await asyncio.sleep(60)
            now = time.monotonic()
            for chat, s in list(self.sessions.items()):
                if s.client and not s.turn and not s.lock.locked() and now - s.used > IDLE_SECONDS:
                    await s.close()

    async def main(self):
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader(limit=256 * 1024 * 1024)
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        self.spawn(self.reap())
        await emit({"ev": "ready", "pid": os.getpid()})
        while True:
            line = await reader.readline()
            if not line:
                break
            try:
                op = json.loads(line)
            except ValueError:
                continue
            try:
                await self.handle(op)
            except Exception as exc:
                log(f"op {op.get('op')} failed: {type(exc).__name__}: {exc}")
        await self.login.cancel()
        for s in list(self.sessions.values()):
            await s.close()


if __name__ == "__main__":
    asyncio.run(Worker().main())
