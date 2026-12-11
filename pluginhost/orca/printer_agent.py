import enum
import json

from . import PluginType, PythonPluginBase

ORCA_NETWORK_ERR_CMD_NOT_SUPPORTED = -7010


class FilamentSyncMode(enum.IntEnum):
    None_ = 0
    Subscription = 1
    Pull = 2


class CameraStreamMode(enum.IntEnum):
    None_ = 0
    HTTP = 1
    HTTPS = 2
    HTTP_SNAPSHOT = 5
    RTSP = 3


for _enum in (FilamentSyncMode, CameraStreamMode):
    for _name, _member in _enum.__members__.items():
        globals()[_name] = _member
del _enum, _name, _member


class _Field:
    def __init__(self, kind, default):
        self.kind = kind
        self.default = default

    def __set_name__(self, owner, name):
        self.name = name
        self.slot = "_f_" + name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return getattr(obj, self.slot, self.default)

    def __set__(self, obj, value):
        object.__setattr__(obj, self.slot, _coerce(self.kind, value, f"{type(obj).__name__}.{self.name}"))


def _coerce(kind, value, what):
    if kind is str:
        if isinstance(value, bytes):
            return value.decode("utf-8")
        if isinstance(value, str):
            return value
    elif kind is bool:
        if isinstance(value, bool) or value is None:
            return bool(value)
        if hasattr(value, "__bool__") and not isinstance(value, (str, bytes)):
            return bool(value)
    elif kind is int:
        if isinstance(value, int):
            return int(value)
        if hasattr(value, "__index__") and not isinstance(value, float):
            return int(value.__index__())
    raise TypeError(f"{what}: incompatible value {value!r}; expected {kind.__name__}")


class _Struct:
    _fields = ()

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            if key not in self._fields:
                raise TypeError(f"{type(self).__name__}() got an unexpected keyword argument '{key}'")
            setattr(self, key, value)

    def __setattr__(self, name, value):
        if name not in self._fields:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        object.__setattr__(self, name, value)

    def _values(self):
        return {f: getattr(self, f) for f in self._fields}

    def __repr__(self):
        return f"<orca.printer_agent.{type(self).__name__} {self._values()!r}>"


def _struct(name, fields):
    attrs = {"_fields": tuple(f for f, _ in fields), "__module__": __name__}
    for field, kind in fields:
        attrs[field] = _Field(kind, kind())
    return type(name, (_Struct,), attrs)


class AgentInfo(_Struct):
    _fields = ("id", "name", "version", "description")
    id = _Field(str, "")
    name = _Field(str, "")
    version = _Field(str, "")
    description = _Field(str, "")

    def __init__(self, *args, **kwargs):
        if args or kwargs:
            names = list(self._fields)
            if len(args) > 4:
                raise TypeError("AgentInfo() takes id, name, version, description")
            values = dict(zip(names, args))
            for key, value in kwargs.items():
                if key not in names or key in values:
                    raise TypeError(f"AgentInfo() got an unexpected keyword argument '{key}'")
                values[key] = value
            missing = [n for n in names if n not in values]
            if missing:
                raise TypeError(f"AgentInfo() missing arguments: {', '.join(missing)}")
            super().__init__(**values)


DetectResult = _struct("DetectResult", [(f, str) for f in ("result_msg", "command", "dev_id", "model_id", "dev_name", "version", "bind_state", "connect_type")])

PRINT_PARAMS_FIELDS = [
    ("dev_id", str), ("task_name", str), ("project_name", str), ("preset_name", str), ("filename", str), ("config_filename", str),
    ("plate_index", int), ("ftp_folder", str), ("ftp_file", str), ("ftp_file_md5", str), ("nozzle_mapping", str), ("ams_mapping", str),
    ("ams_mapping2", str), ("ams_mapping_info", str), ("nozzles_info", str), ("connection_type", str), ("comments", str),
    ("origin_profile_id", int), ("stl_design_id", int), ("origin_model_id", str), ("print_type", str), ("dst_file", str), ("dev_name", str),
    ("dev_ip", str), ("use_ssl_for_ftp", bool), ("use_ssl_for_mqtt", bool), ("username", str), ("password", str),
    ("task_bed_leveling", bool), ("task_flow_cali", bool), ("task_vibration_cali", bool), ("task_layer_inspect", bool),
    ("task_record_timelapse", bool), ("task_use_ams", bool), ("task_bed_type", str), ("extra_options", str),
    ("auto_bed_leveling", int), ("auto_flow_cali", int), ("auto_offset_cali", int), ("task_ext_change_assist", bool), ("try_emmc_print", bool),
]

PrintParams = _struct("PrintParams", PRINT_PARAMS_FIELDS)

PrinterConnectionParams = _struct("PrinterConnectionParams", [("dev_id", str), ("host", str), ("port", str), ("username", str), ("password", str), ("use_ssl", bool), ("ca_file", str)])


def print_params_from(values):
    params = PrintParams()
    kinds = dict(PRINT_PARAMS_FIELDS)
    for key, value in (values or {}).items():
        kind = kinds.get(key)
        if kind is None or value is None:
            continue
        if kind is int and not isinstance(value, int):
            value = int(float(value))
        elif kind is bool and not isinstance(value, bool):
            value = str(value).strip().lower() in ("1", "true", "yes", "on") if isinstance(value, str) else bool(value)
        elif kind is str and not isinstance(value, str):
            value = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
        setattr(params, key, value)
    return params


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class PrinterAgentBase(PythonPluginBase):
    def get_type(self):
        return PluginType.PrinterConnection

    def get_agent_info(self):
        return AgentInfo()

    def connect_printer(self, params):
        return -1

    def disconnect_printer(self):
        return -1

    def send_message(self, dev_id, json_str, qos, flag):
        return -1

    def send_message_to_printer(self, dev_id, json_str, qos, flag):
        return -1

    def command_ams_refresh_rfid(self, dev_id, ams_id, slot_id, sequence_id, lan_mode):
        return ORCA_NETWORK_ERR_CMD_NOT_SUPPORTED

    def command_ams_calibrate(self, dev_id, ams_id, sequence_id, lan_mode):
        return ORCA_NETWORK_ERR_CMD_NOT_SUPPORTED

    def command_ams_select_tray(self, dev_id, tray_id, sequence_id, lan_mode):
        return ORCA_NETWORK_ERR_CMD_NOT_SUPPORTED

    def command_start_camera(self, dev_id):
        return ORCA_NETWORK_ERR_CMD_NOT_SUPPORTED

    def _publish(self, dev_id, data, lan_mode):
        if lan_mode:
            return self.send_message_to_printer(dev_id, _json(data), 0, 0)
        return self.send_message(dev_id, _json(data), 0, 0)

    def command_xyz_abs(self, dev_id, sequence_id, lan_mode):
        return self._publish(dev_id, {"print": {"command": "gcode_line", "param": "G90 \n", "sequence_id": str(sequence_id)}}, lan_mode)

    def command_auto_leveling(self, dev_id, sequence_id, lan_mode):
        return self._publish(dev_id, {"print": {"command": "gcode_line", "param": "G29 \n", "sequence_id": str(sequence_id)}}, lan_mode)

    def command_go_home(self, dev_id, is_printing, supports_mqtt_homing, sequence_id, lan_mode):
        body = {"sequence_id": str(sequence_id)}
        if supports_mqtt_homing:
            body["command"] = "back_to_center"
        else:
            body["command"] = "gcode_line"
            body["param"] = "G28 X\n" if is_printing else "G28 \n"
        return self._publish(dev_id, {"print": body}, lan_mode)

    def command_set_bed(self, dev_id, temp, supports_mqtt_bed_ctrl, sequence_id, lan_mode):
        body = {"sequence_id": str(sequence_id)}
        if supports_mqtt_bed_ctrl:
            body["command"] = "set_bed_temp"
            body["temp"] = int(temp)
        else:
            body["command"] = "gcode_line"
            body["param"] = f"M140 S{int(temp)}\n"
        return self._publish(dev_id, {"print": body}, lan_mode)

    def command_set_nozzle(self, dev_id, temp, sequence_id, lan_mode):
        return self._publish(dev_id, {"print": {"command": "gcode_line", "param": f"M104 S{int(temp)}\n", "sequence_id": str(sequence_id)}}, lan_mode)

    def command_axis_control(self, dev_id, axis, unit, input_val, speed, is_core_xy, supports_mqtt_axis_control, sequence_id, lan_mode):
        value = float(input_val)
        if not is_core_xy and axis in ("Y", "Z"):
            value = -value
        text = "%.1f" % (value * float(unit))
        if axis in ("X", "Y", "Z"):
            gcode = f"G91 \nG1 {axis}{text} F{int(speed)}\nG90 \n"
        elif axis == "E":
            gcode = f"M83 \nG0 {axis}{text} F{int(speed)}\n"
        else:
            return -1
        return self._publish(dev_id, {"print": {"command": "gcode_line", "param": gcode, "sequence_id": str(sequence_id)}}, lan_mode)

    def start_discovery(self, start, sending):
        return False

    def bind_detect(self, dev_ip, sec_link, detect):
        return -1

    def get_user_selected_machine(self):
        return ""

    def set_user_selected_machine(self, dev_id):
        return -1

    def start_send_gcode_to_sdcard(self, params, update_fn, cancel_fn, wait_fn):
        return -1

    def start_local_print(self, params, update_fn, cancel_fn):
        return -1

    def get_filament_sync_mode(self):
        return FilamentSyncMode.None_

    def get_camera_stream_mode(self):
        return CameraStreamMode.None_

    def fetch_filament_info(self, dev_id, sync_mode):
        return False

    def get_camera_url(self):
        return ""

    def check_cert(self):
        return -1

    def install_device_cert(self, dev_id, lan_only):
        return None

    def ping_bind(self, ping_code):
        return -1

    def bind(self, dev_ip, dev_id, dev_model, sec_link, timezone, improved, update_fn):
        return -1

    def unbind(self, dev_id):
        return -1

    def start_print(self, params, update_fn, cancel_fn, wait_fn):
        return -1

    def start_local_print_with_record(self, params, update_fn, cancel_fn, wait_fn):
        return -1

    def start_sdcard_print(self, params, update_fn, cancel_fn):
        return -1

    def set_server_callback(self, fn):
        return -1

    def set_on_ssdp_msg_fn(self, fn):
        return -1

    def set_on_printer_connected_fn(self, fn):
        return -1

    def set_on_subscribe_failure_fn(self, fn):
        return -1

    def set_on_message_fn(self, fn):
        return -1

    def set_on_user_message_fn(self, fn):
        return -1

    def set_on_local_connect_fn(self, fn):
        return -1

    def set_on_local_message_fn(self, fn):
        return -1

    def set_queue_on_main_fn(self, fn):
        return -1
