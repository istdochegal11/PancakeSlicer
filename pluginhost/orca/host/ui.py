import enum

from .. import _runtime

PD_CAN_ABORT = 0x0001
PD_APP_MODAL = 0x0002
PD_AUTO_HIDE = 0x0004
PD_ELAPSED_TIME = 0x0008
PD_ESTIMATED_TIME = 0x0010
PD_REMAINING_TIME = 0x0040
PD_CAN_SKIP = 0x0080
WINDOW_MODELESS = 0
WINDOW_MODAL = 1
DOCKS = ("left", "right", "bottom", "float")


class NotificationLevel(enum.IntEnum):
    ProgressBarNotificationLevel = 1
    HintNotificationLevel = 2
    RegularNotificationLevel = 3
    PrintInfoNotificationLevel = 4
    PrintInfoShortNotificationLevel = 5
    ImportantNotificationLevel = 6
    WarningNotificationLevel = 7
    SeriousWarningNotificationLevel = 8
    ErrorNotificationLevel = 9


_runtime.export_values(globals(), NotificationLevel)


def message(text, title="OrcaSlicer", buttons="ok", icon="info"):
    return _runtime.require_backend().message_box(str(text), str(title), str(buttons), str(icon))


class UiWindow:
    def __init__(self, id):
        self._id = id

    @property
    def id(self):
        return self._id

    def post(self, data):
        _runtime.require_backend().surface_post(self._id, data)

    def is_open(self):
        return _runtime.require_backend().surface_is_open(self._id)

    def close(self):
        _runtime.require_backend().surface_close(self._id)


class UiDockPanel(UiWindow):
    def show(self):
        _runtime.require_backend().surface_show(self._id, True)

    def hide(self):
        _runtime.require_backend().surface_show(self._id, False)


def _size(width, height):
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    return width, height


def create_window(html, title="OrcaSlicer", width=820, height=600, on_message=None, on_close=None, style=WINDOW_MODELESS, on_submit=None):
    style = int(style)
    if style & ~WINDOW_MODAL:
        raise ValueError("style must be WINDOW_MODELESS or WINDOW_MODAL")
    width, height = _size(width, height)
    sid = _runtime.require_backend().open_surface("window", str(html), str(title), width, height, on_message, on_close, on_submit, modal=bool(style & WINDOW_MODAL))
    return UiWindow(sid)


def create_dock_panel(html, title="OrcaSlicer", width=320, height=480, on_message=None, on_close=None, dock="right"):
    if dock not in DOCKS:
        raise ValueError("dock must be one of 'left', 'right', 'bottom', 'float'")
    width, height = _size(width, height)
    sid = _runtime.require_backend().open_surface("dock", str(html), str(title), width, height, on_message, on_close, None, dock=dock)
    return UiDockPanel(sid)


class ProgressDialog:
    def __init__(self, title, message, maximum=100, style=PD_APP_MODAL | PD_AUTO_HIDE):
        maximum = int(maximum)
        self._id = _runtime.require_backend().progress_open(str(title), str(message), maximum if maximum > 0 else 100, int(style))

    @property
    def id(self):
        return self._id

    def pulse(self, message=""):
        return _runtime.require_backend().progress_update(self._id, None, str(message))

    def update(self, value, message=""):
        return _runtime.require_backend().progress_update(self._id, int(value), str(message))

    def start_pulse(self, interval_ms=100, message=""):
        _runtime.require_backend().progress_update(self._id, None, str(message))

    def stop_pulse(self):
        pass

    def is_open(self):
        return _runtime.require_backend().progress_is_open(self._id)

    def close(self):
        _runtime.require_backend().progress_close(self._id)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def create_progress_dialog(title, message, maximum=100, style=PD_APP_MODAL | PD_AUTO_HIDE):
    return ProgressDialog(title, message, maximum, style)


def push_notification(notification_level, text, hyper_text="", on_click=None):
    _runtime.require_backend().notify(NotificationLevel(int(notification_level)), str(text), str(hyper_text or ""), on_click)
