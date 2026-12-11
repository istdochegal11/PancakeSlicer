import itertools
import json
import math
import logging
import os
import sys
import threading
import traceback
from concurrent.futures import Future, ThreadPoolExecutor

log = logging.getLogger("pluginhost.rpc")


class RpcError(Exception):
    pass


def jsonable(value):
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    return str(value)


def _finite(value):
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_finite(v) for v in value]
    return value


class Channel:
    def __init__(self, handlers, workers=32):
        self._handlers = handlers
        self._in = os.fdopen(os.dup(0), "rb", buffering=0)
        self._out = os.fdopen(os.dup(1), "wb", buffering=0)
        devnull = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull, 0)
        os.close(devnull)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        self._write_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._pending = {}
        self._pending_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rpc")
        self.closed = threading.Event()

    def start(self):
        threading.Thread(target=self._read_loop, name="rpc-reader", daemon=True).start()

    def _send(self, message):
        try:
            text = json.dumps(message, ensure_ascii=False, default=jsonable, separators=(",", ":"), allow_nan=False)
        except ValueError:
            # NaN/Infinity from a plugin: Go's decoder rejects them, so send null like JSON.stringify would
            text = json.dumps(_finite(json.loads(json.dumps(message, default=jsonable))), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        data = text.encode("utf-8") + b"\n"
        with self._write_lock:
            try:
                view = memoryview(data)
                while view:
                    written = self._out.write(view)
                    if not written:
                        raise OSError("short write")
                    view = view[written:]
            except OSError:
                self.closed.set()

    def notify(self, method, params=None):
        self._send({"method": method, "params": params or {}})

    def request_future(self, method, params=None):
        rid = next(self._ids)
        fut = Future()
        with self._pending_lock:
            self._pending[rid] = fut
        fut.add_done_callback(lambda _: self._forget(rid))
        if self.closed.is_set():
            fut.set_exception(RpcError("connection closed"))
            return fut
        self._send({"id": rid, "method": method, "params": params or {}})
        return fut

    def _forget(self, rid):
        with self._pending_lock:
            self._pending.pop(rid, None)

    def request(self, method, params=None, timeout=60):
        fut = self.request_future(method, params)
        try:
            return fut.result(timeout)
        except TimeoutError:
            fut.cancel()
            raise

    def _read_loop(self):
        buf = bytearray()
        while True:
            try:
                chunk = self._in.read(1 << 20)
            except OSError:
                chunk = b""
            if not chunk:
                break
            # buf never holds a complete line here, so only the new chunk needs searching
            nl = chunk.find(b"\n")
            nl = -1 if nl < 0 else len(buf) + nl
            buf += chunk
            while nl >= 0:
                line = bytes(buf[:nl])
                del buf[:nl + 1]
                if line.strip():
                    self._dispatch(line)
                nl = buf.find(b"\n")
        self.closed.set()
        with self._pending_lock:
            pending = list(self._pending.values())
        for fut in pending:
            if not fut.done():
                try:
                    fut.set_exception(RpcError("connection closed"))
                except Exception:
                    pass

    def _dispatch(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            log.error("invalid rpc line: %r", line[:200])
            return
        if "method" not in msg:
            with self._pending_lock:
                fut = self._pending.get(msg.get("id"))
            if fut and not fut.done():
                try:
                    if "error" in msg:
                        fut.set_exception(RpcError((msg.get("error") or {}).get("message", "error")))
                    else:
                        fut.set_result(msg.get("result"))
                except Exception:
                    pass
            return
        method, params, rid = msg["method"], msg.get("params") or {}, msg.get("id")
        handler = self._handlers.get(method)
        if handler is None:
            if rid is not None:
                self._send({"id": rid, "error": {"message": f"unknown method {method}"}})
            return
        mode = getattr(handler, "rpc_mode", "pool")
        if mode == "inline":
            self._run(handler, params, rid)
        else:
            self._pool.submit(self._run, handler, params, rid)

    def _run(self, handler, params, rid):
        try:
            result = handler(params)
            if isinstance(result, Future):
                result.add_done_callback(lambda f: self._reply_future(f, rid))
                return
            if rid is not None:
                self._send({"id": rid, "result": result if result is not None else {}})
        except Exception as exc:
            log.error("rpc handler failed: %s", traceback.format_exc())
            if rid is not None:
                self._send({"id": rid, "error": {"message": str(exc) or exc.__class__.__name__}})

    def _reply_future(self, fut, rid):
        if rid is None:
            return
        try:
            result = fut.result()
            self._send({"id": rid, "result": result if result is not None else {}})
        except Exception as exc:
            self._send({"id": rid, "error": {"message": str(exc) or exc.__class__.__name__}})


def inline(fn):
    fn.rpc_mode = "inline"
    return fn
