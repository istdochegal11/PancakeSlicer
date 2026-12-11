import json

from . import PluginType, PythonPluginBase, _runtime


class PagesPluginCapabilityBase(PythonPluginBase):
    def get_type(self):
        return PluginType.Pages

    def get_ui(self):
        return ""

    def get_icon(self):
        return ""

    def on_message(self, arg0):
        pass

    def post_message(self, data):
        _runtime.require_backend().post_page_message(self, json.loads(json.dumps(data, default=str)))
