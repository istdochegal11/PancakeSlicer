import json
import logging
from pathlib import Path

import orca
from orca import _runtime

from .controller import Controller
from .environment import DEFAULT_SETTINGS

HERE = Path(__file__).resolve().parent
log = logging.getLogger("print_chat")

PROJECT_EVENTS = {"NewProject", "ProjectOpened", "ProjectClosed", "ProjectAfterSave", "ProjectDirtyChanged"}
FALLBACK = "<!doctype html><meta charset=utf-8><body style='font-family:var(--orca-font);color:var(--orca-fg);background:var(--orca-bg);padding:24px'>Die Oberfläche fehlt (ui.html wurde nicht gebaut).</body>"


class PrintChat(orca.pages.PagesPluginCapabilityBase):
    def __init__(self):
        super().__init__()
        self.controller = None

    def get_name(self):
        return "Druck-Chat"

    def get_ui(self):
        try:
            return (HERE / "ui.html").read_text(encoding="utf-8")
        except OSError:
            return FALLBACK

    def get_icon(self):
        return str(HERE / "icon.svg")

    def has_config_ui(self):
        return True

    def get_config_ui(self):
        return (HERE / "config.html").read_text(encoding="utf-8")

    def get_default_config(self):
        return json.dumps(DEFAULT_SETTINGS)

    def on_load(self):
        key = _runtime.plugin_key_for(self)
        storage = _runtime.require_backend().storage_dir(key)
        self.controller = Controller(self, storage, key)
        self.controller.start()

    def on_unload(self):
        if self.controller:
            self.controller.stop()
            self.controller = None

    def on_lifecycle_event(self, event, ctx):
        if self.controller and getattr(event, "name", "") in PROJECT_EVENTS:
            self.controller.project_hint()

    def on_message(self, data):
        if self.controller:
            self.controller.submit(data)
