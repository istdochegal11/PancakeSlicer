import contextvars
import queue
import threading
import time
from concurrent.futures import Future


class UiLoop:
    def __init__(self):
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="orca-ui", daemon=True)
        self._thread.start()

    def is_ui_thread(self):
        return threading.current_thread() is self._thread

    def _run(self):
        while True:
            self._step(None)

    def _step(self, timeout):
        try:
            fut, ctx, fn, args = self._queue.get(timeout=timeout)
        except queue.Empty:
            return
        if not fut.set_running_or_notify_cancel():
            return
        try:
            fut.set_result(ctx.run(fn, *args))
        except BaseException as exc:
            fut.set_exception(exc)

    def submit(self, fn, *args):
        fut = Future()
        self._queue.put((fut, contextvars.copy_context(), fn, args))
        return fut

    def call(self, fn, *args, timeout=None):
        if self.is_ui_thread():
            return fn(*args)
        return self.submit(fn, *args).result(timeout)

    def wait(self, fut, timeout=None):
        if not self.is_ui_thread():
            return fut.result(timeout)
        deadline = None if timeout is None else time.monotonic() + timeout
        while not fut.done():
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError()
            self._step(0.05)
        return fut.result()
