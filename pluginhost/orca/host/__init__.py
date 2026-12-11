from .. import _runtime
from . import plugin, preset, ui
from ._presets import Preset, PresetBundle, PresetCollection, PresetType


def preset_bundle():
    return _runtime.require_backend().preset_bundle()


def plater():
    return _runtime.require_backend().plater()


def model():
    return _runtime.require_backend().model()


def app_info():
    return _runtime.require_backend().app_info()


def gl_info():
    return {"vendor": "", "renderer": "", "version": "", "glsl_version": "", "core_profile": False}


def selected_printer():
    return _runtime.require_backend().selected_printer()
