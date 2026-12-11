from . import ExecutionResult, PluginType, PythonPluginBase


class ScriptPluginCapabilityBase(PythonPluginBase):
    def get_type(self):
        return PluginType.Script

    def execute(self):
        return ExecutionResult.skipped("not implemented")
