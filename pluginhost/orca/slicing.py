import enum

from . import ExecutionResult, PluginType, PythonPluginBase, _runtime


class Step(enum.IntEnum):
    posSlice = 0
    posPerimeters = 1
    posEstimateCurledExtrusions = 2
    posPrepareInfill = 3
    posInfill = 4
    posIroning = 5
    posContouring = 6
    posSupportMaterial = 7
    posDetectOverhangsForLift = 8
    posSimplifyPath = 9
    psWipeTower = 10
    psSkirtBrim = 11
    psGCodePostProcess = 12


_runtime.export_values(globals(), Step)


def unscale(coord):
    return coord * 0.000001


class SlicingPipelineContext:
    def __init__(self, step, gcode_path="", host="", output_name="", config=None, cancelled=None, orca_version=""):
        self.orca_version = orca_version
        self.step = step
        self.gcode_path = gcode_path
        self.host = host
        self.output_name = output_name
        self.print = None
        self.object = None
        self._config = config or {}
        self._cancelled = cancelled or (lambda: False)

    def config_value(self, key):
        return self._config.get(key)

    def cancelled(self):
        return bool(self._cancelled())


class SlicingPipelineCapabilityBase(PythonPluginBase):
    def get_type(self):
        return PluginType.SlicingPipeline

    def execute(self, ctx):
        return ExecutionResult.skipped("not implemented")
