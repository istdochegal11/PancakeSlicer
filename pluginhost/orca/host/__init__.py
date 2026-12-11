from .. import _runtime
from . import plugin, preset, ui
from ._model import BoundingBox, Model, ModelInstance, ModelObject, ModelVolume, ModelVolumeType, Plater, TriangleMesh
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
    return None


def selected_printer():
    return _runtime.require_backend().selected_printer()
