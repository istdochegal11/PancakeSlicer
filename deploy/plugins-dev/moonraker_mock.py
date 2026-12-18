import base64
import hashlib
import json
import re
import os
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = os.environ.get("MOONRAKER_HOST", "0.0.0.0")
PORT = int(os.environ.get("MOONRAKER_PORT", "7125"))
SPOOLMAN_URL = os.environ.get("SPOOLMAN_URL", "").strip().rstrip("/")
PRINTER = os.environ.get("MOCK_PRINTER", "u1").strip().lower()
PRINTER_NAME = os.environ.get("MOCK_PRINTER_NAME", "Snapmaker U1").strip()
API_KEY = os.environ.get("MOONRAKER_API_KEY", "")
MOONRAKER_SPOOLMAN = os.environ.get("MOCK_MOONRAKER_SPOOLMAN", "1").strip().lower() not in ("0", "false", "no", "off")
PRINT_SECONDS = max(1.0, float(os.environ.get("MOCK_PRINT_SECONDS", "20")))
U1 = PRINTER in ("u1", "u1-stock")
SPOOL_MACRO = PRINTER == "u1"
TOOLS = 4 if U1 else 1
EXTRUDERS = ["extruder"] + [f"extruder{n}" for n in range(1, TOOLS)]
CACHE_SECONDS = 5.0
PROXY_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


class MoonrakerError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def spool_id_value(value, name):
    if value is None:
        return None
    if isinstance(value, bool):
        raise MoonrakerError(400, f"Unable to convert argument '{name}' to int: {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise MoonrakerError(400, f"Unable to convert argument '{name}' to int: {value!r}") from None


def required_str(args, name):
    value = args.get(name)
    if value is None:
        raise MoonrakerError(400, f"No data for argument: {name}")
    return str(value)


def as_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def env_spool_ids():
    text = os.environ.get("MOCK_TOOL_SPOOLS")
    if text is None:
        return None
    ids = [int(part) if part.strip().isdigit() else None for part in text.split(",")]
    return (ids + [None] * TOOLS)[:TOOLS]


state_lock = threading.Lock()
state = {
    "active_spool": spool_id_value(os.environ.get("MOCK_ACTIVE_SPOOL") or None, "MOCK_ACTIVE_SPOOL"),
    "database": {},
    "tool_spools": env_spool_ids(),
    "print": None,
}
cache_lock = threading.Lock()
cache = {"health_at": float("-inf"), "health": False, "spools_at": float("-inf"), "spools": None}


def spoolman_request(method, path, query=None, body=None, timeout=5.0):
    url = f"{SPOOLMAN_URL}/api{path}" + (f"?{query}" if query is not None else "")
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        return dict(response.headers.items()), json.loads(raw) if raw else None


def spoolman_connected():
    if not SPOOLMAN_URL:
        return False
    with cache_lock:
        if time.monotonic() - cache["health_at"] < CACHE_SECONDS:
            return cache["health"]
    try:
        spoolman_request("GET", "/v1/health", timeout=2.0)
        healthy = True
    except (OSError, ValueError):
        healthy = False
    with cache_lock:
        cache.update(health_at=time.monotonic(), health=healthy)
    return healthy


def spoolman_spools():
    if not SPOOLMAN_URL:
        return []
    with cache_lock:
        if time.monotonic() - cache["spools_at"] < CACHE_SECONDS:
            return cache["spools"] or []
    try:
        found = spoolman_request("GET", "/v1/spool", timeout=3.0)[1]
        spools = [s for s in found if isinstance(s, dict)] if isinstance(found, list) else []
    except (OSError, ValueError):
        spools = None
    with cache_lock:
        cache.update(spools_at=time.monotonic(), spools=spools)
    return spools or []


def tool_spools():
    spools = [s for s in spoolman_spools() if not s.get("archived")]
    with state_lock:
        chosen = None if state["tool_spools"] is None else list(state["tool_spools"])
    if chosen is not None:
        by_id = {s.get("id"): s for s in spools}
        return [by_id.get(spool_id) for spool_id in chosen]
    heads = []
    for number in range(1, TOOLS + 1):
        location = f"{PRINTER_NAME} T{number}".casefold()
        here = [s for s in spools if " ".join(str(s.get("location") or "").split()).casefold() == location]
        heads.append(max(here, key=lambda s: str(s.get("last_used") or "")) if here else None)
    return heads


def spool_colour(filament):
    colour = filament.get("color_hex") or str(filament.get("multi_color_hexes") or "").split(",")[0]
    colour = str(colour or "FFFFFF").lstrip("#").upper()[:6]
    return colour if len(colour) == 6 else "FFFFFF"


def sub_type(name):
    return next((word for word in ("SnapSpeed", "Matte", "Silk", "HF", "CF") if word.lower() in name.lower()), "Basic")


def print_task_config():
    fields = ("filament_vendor", "filament_type", "filament_sub_type", "filament_color", "filament_color_rgba",
              "filament_official", "filament_exist", "filament_spool_id")
    config = {field: [] for field in fields}
    for spool in tool_spools():
        filament = (spool or {}).get("filament") or {}
        colour = spool_colour(filament)
        config["filament_vendor"].append(str((filament.get("vendor") or {}).get("name") or "") if spool else "")
        config["filament_type"].append(str(filament.get("material") or "") if spool else "")
        config["filament_sub_type"].append(sub_type(str(filament.get("name") or "")) if spool else "")
        config["filament_color"].append(0xFF000000 | int(colour, 16) if spool else 0)
        config["filament_color_rgba"].append(colour + "FF" if spool else "00000000")
        config["filament_official"].append(False)
        config["filament_exist"].append(spool is not None)
        config["filament_spool_id"].append(int(spool["id"]) if spool else 0)
    if PRINTER == "u1-stock":
        del config["filament_spool_id"]
    config.update({
        "filament_color_multi": [{"nums": 1, "alpha": 255, "mode": 0, "colors": [rgba[:6]]}
                                 for rgba in config["filament_color_rgba"]],
        "filament_edit": [False] * TOOLS,
        "filament_soft": [False] * TOOLS,
        "extruder_map_table": list(range(TOOLS)) + [0] * (32 - TOOLS),
        "extruders_used": [False] * TOOLS,
        "extruders_replenished": list(range(TOOLS)),
        "auto_replenish_filament": True,
        "time_lapse_camera": False,
        "auto_bed_leveling": True,
    })
    return config


def same_location(a, b):
    return " ".join(str(a or "").split()).casefold() == " ".join(str(b or "").split()).casefold()


def set_spool_id(channel, spool_id):
    if channel < 0 or channel >= TOOLS:
        raise MoonrakerError(400, f"CHANNEL must be between 0 and {TOOLS - 1}")
    with state_lock:
        if state["tool_spools"] is not None:
            state["tool_spools"][channel] = spool_id or None
    if not SPOOLMAN_URL:
        return
    location = f"{PRINTER_NAME} T{channel + 1}"
    try:
        for spool in spoolman_request("GET", "/v1/spool")[1] or []:
            if spool.get("id") != spool_id and same_location(spool.get("location"), location):
                spoolman_request("PATCH", f"/v1/spool/{spool['id']}", body={"location": ""}, timeout=15.0)
        if spool_id:
            spoolman_request("PATCH", f"/v1/spool/{spool_id}", body={"location": location}, timeout=15.0)
    except urllib.error.HTTPError as exc:
        raise MoonrakerError(400, f"SET_SPOOL_ID: Spoolman refused it: {spoolman_error_message(exc)}") from None
    except (OSError, ValueError) as exc:
        raise MoonrakerError(503, f"SET_SPOOL_ID: Spoolman request failed: {exc}") from None
    with cache_lock:
        cache["spools_at"] = float("-inf")


def gcode_script(args):
    script = str(args.get("script", ""))
    print(f"gcode script: {script}", file=sys.stderr, flush=True)
    for line in script.splitlines():
        words = line.split()
        if not words or words[0].upper() != "SET_SPOOL_ID" or not SPOOL_MACRO:
            continue
        params = {k.upper(): v for k, _, v in (w.partition("=") for w in words[1:])}
        try:
            set_spool_id(int(params.get("CHANNEL", "")), int(params.get("SPOOL_ID", "0") or 0))
        except ValueError:
            raise MoonrakerError(400, "SET_SPOOL_ID needs CHANNEL=<n> SPOOL_ID=<id>") from None
    return "ok"


def start_print(filename, options=None):
    with state_lock:
        state["print"] = {"filename": str(filename), "started": time.monotonic()}
    print(f"print start: {filename} options={json.dumps(options or {})}", file=sys.stderr, flush=True)


def current_print():
    with state_lock:
        job = state["print"]
    if not job:
        return None, 0.0, 0.0
    elapsed = time.monotonic() - job["started"]
    return job["filename"], min(1.0, elapsed / PRINT_SECONDS), elapsed


def print_stats():
    filename, progress, elapsed = current_print()
    if filename is None:
        return {"filename": "", "total_duration": 0.0, "print_duration": 0.0, "filament_used": 0.0,
                "state": "standby", "message": "", "info": {"total_layer": None, "current_layer": None}}
    return {"filename": filename, "total_duration": round(elapsed, 2), "print_duration": round(min(elapsed, PRINT_SECONDS), 2),
            "filament_used": 0.0, "state": "printing" if progress < 1.0 else "complete", "message": "",
            "info": {"total_layer": 100, "current_layer": int(progress * 100)}}


def virtual_sdcard():
    filename, progress, _ = current_print()
    return {"file_path": filename, "progress": round(progress, 4), "is_active": filename is not None and progress < 1.0,
            "file_position": 0, "file_size": 0}


def start_local_print(args):
    start_print(required_str(args, "path"), args.get("options"))
    return {"state": "success"}


def filament_detect():
    return {"info": [{"CARD_UID": "NONE"} for _ in range(TOOLS)], "state": [0] * TOOLS,
            "config": {"startup_stay": False}}


def toolhead():
    return {"extruder": "extruder", "homed_axes": "", "print_time": 0.0, "estimated_print_time": time.monotonic(),
            "position": [0.0, 0.0, 0.0, 0.0], "max_velocity": 500.0, "max_accel": 20000.0,
            "axis_minimum": [0.0, 0.0, 0.0, 0.0], "axis_maximum": [270.0, 270.0, 270.0, 0.0]}


def heater(temperature):
    return lambda: {"temperature": temperature, "target": 0.0, "power": 0.0}


def extruder(index):
    return lambda: {"temperature": round(24.6 + index * 0.3, 2), "target": 0.0, "power": 0.0, "can_extrude": False,
                    "pressure_advance": 0.04, "smooth_time": 0.04}


OBJECTS = {
    "webhooks": lambda: {"state": "ready", "state_message": "Printer is ready"},
    "print_stats": print_stats,
    "virtual_sdcard": virtual_sdcard,
    "display_status": lambda: {"progress": 0.0, "message": None},
    "toolhead": toolhead,
    "heater_bed": heater(23.9),
    **{name: extruder(index) for index, name in enumerate(EXTRUDERS)},
    **({"print_task_config": print_task_config, "filament_detect": filament_detect} if U1 else {}),
}


def attribute_list(attrs):
    if isinstance(attrs, list):
        return [str(a) for a in attrs] or None
    names = [a.strip() for a in str(attrs or "").split(",") if a.strip()]
    return names or None


def requested_objects(args):
    objects = args.get("objects")
    if isinstance(objects, dict):
        return {str(name): attribute_list(attrs) for name, attrs in objects.items()}
    return {str(name): attribute_list(attrs) for name, attrs in args.items()}


def objects_query(args):
    status = {}
    for name, attrs in requested_objects(args).items():
        values = OBJECTS[name]() if name in OBJECTS else {}
        status[name] = values if attrs is None else {key: values[key] for key in attrs if key in values}
    return {"eventtime": round(time.monotonic(), 6), "status": status}


def objects_list(args):
    return {"objects": list(OBJECTS) + (["gcode_macro SET_SPOOL_ID"] if SPOOL_MACRO else [])}


def server_info(args):
    components = ["database", "file_manager", "klippy_apis", "machine", "data_store", "history"]
    return {"klippy_connected": True, "klippy_state": "ready",
            "components": components + (["spoolman"] if SPOOLMAN_URL and MOONRAKER_SPOOLMAN else []), "failed_components": [],
            "registered_directories": ["config", "logs", "gcodes", "config_examples", "docs"], "warnings": [],
            "websocket_count": 0, "moonraker_version": "v0.9.3-mock", "missing_klippy_requirements": [],
            "api_version": [1, 5, 0], "api_version_string": "1.5.0"}


def printer_info(args):
    return {"state": "ready", "state_message": "Printer is ready",
            "hostname": "snapmaker-u1-mock" if U1 else "klipper-mock", "software_version": "v0.12.0-mock",
            "cpu_info": "mock", "klipper_path": "/home/lava/klipper", "python_path": sys.executable,
            "log_file": "/home/lava/printer_data/logs/klippy.log",
            "config_file": "/home/lava/printer_data/config/printer.cfg", "app": "Klipper"}


def system_info(args):
    return {"system_info": {
        "cpu_info": {"cpu_count": os.cpu_count() or 1, "bits": "64bit", "processor": os.uname().machine,
                     "cpu_desc": "", "serial_number": "", "hardware_desc": "", "model": PRINTER_NAME,
                     "total_memory": 0, "memory_units": "kB"},
        "sd_info": {},
        "distribution": {"name": "Moonraker mock", "id": "mock", "version": "1", "version_parts":
                         {"major": "1", "minor": "", "build_number": ""}, "like": "", "codename": ""},
        "available_services": ["klipper", "moonraker"],
        "instance_ids": {"moonraker": "moonraker", "klipper": "klipper"},
        "service_state": {name: {"active_state": "active", "sub_state": "running"}
                          for name in ("klipper", "moonraker")},
        "virtualization": {"virt_type": "container", "virt_identifier": "docker"},
        "python": {"version": list(sys.version_info), "version_string": sys.version},
        "network": {},
        "canbus": {},
    }}


def require_spoolman():
    if not SPOOLMAN_URL or not MOONRAKER_SPOOLMAN:
        raise MoonrakerError(404, "Not Found")


def spoolman_status(args):
    require_spoolman()
    with state_lock:
        spool_id = state["active_spool"]
    return {"spoolman_connected": spoolman_connected(), "pending_reports": [], "spool_id": spool_id}


def get_spool_id(args):
    require_spoolman()
    with state_lock:
        return {"spool_id": state["active_spool"]}


def post_spool_id(args):
    require_spoolman()
    spool_id = spool_id_value(args.get("spool_id"), "spool_id")
    with state_lock:
        state["active_spool"] = spool_id
    return {"spool_id": spool_id}


def spoolman_error_message(exc):
    try:
        found = json.loads(exc.read().decode("utf-8"))
    except (OSError, ValueError):
        found = None
    return str(found.get("message")) if isinstance(found, dict) and found.get("message") else str(exc.reason)


def spoolman_proxy(args):
    require_spoolman()
    method = required_str(args, "request_method")
    path = required_str(args, "path")
    query = args.get("query")
    body = args.get("body")
    v2 = as_bool(args.get("use_v2_response", False))
    if method not in PROXY_METHODS:
        raise MoonrakerError(400, f"Invalid HTTP method: {method}")
    if body is not None and method == "GET":
        raise MoonrakerError(400, "GET requests cannot have a body")
    if len(path) < 4 or path[:4] != "/v1/":
        raise MoonrakerError(400, "Invalid path, must start with the API version, e.g. /v1")

    def failed(code, message):
        if not v2:
            raise MoonrakerError(code, message)
        return {"response": None, "error": {"status_code": code, "message": message}}

    if not spoolman_connected():
        return failed(503, "Spoolman server not available")
    try:
        headers, payload = spoolman_request(method, path, None if query is None else str(query), body)
    except urllib.error.HTTPError as exc:
        return failed(exc.code, spoolman_error_message(exc))
    except (OSError, ValueError) as exc:
        return failed(503, f"Spoolman request failed: {exc}")
    if not v2:
        return payload
    return {"response": payload, "response_headers": headers, "error": None}


def database_get(args):
    namespace = required_str(args, "namespace")
    key = args.get("key")
    with state_lock:
        if namespace not in state["database"]:
            raise MoonrakerError(404, f"Namespace '{namespace}' not found")
        data = state["database"][namespace]
        if key is None:
            return {"namespace": namespace, "key": None, "value": data}
        if key not in data:
            raise MoonrakerError(404, f"Key '{key}' in namespace '{namespace}' not found")
        return {"namespace": namespace, "key": key, "value": data[key]}


def database_post(args):
    namespace = required_str(args, "namespace")
    key = required_str(args, "key")
    if "value" not in args:
        raise MoonrakerError(400, "No data for argument: value")
    with state_lock:
        state["database"].setdefault(namespace, {})[key] = args["value"]
    return {"namespace": namespace, "key": key, "value": args["value"]}


def file_metadata(args):
    filename = required_str(args, "filename")
    raise MoonrakerError(404, f"Metadata not available for <{filename}>")


UPLOADS = []

ROUTES = {
    "/server/info": {"GET": server_info},
    "/printer/info": {"GET": printer_info},
    "/printer/objects/list": {"GET": objects_list},
    "/printer/objects/query": {"GET": objects_query, "POST": objects_query},
    "/machine/system_info": {"GET": system_info},
    "/server/spoolman/status": {"GET": spoolman_status},
    "/server/spoolman/spool_id": {"GET": get_spool_id, "POST": post_spool_id},
    "/server/spoolman/proxy": {"POST": spoolman_proxy},
    "/server/database/item": {"GET": database_get, "POST": database_post},
    "/server/files/metadata": {"GET": file_metadata},
    "/printer/gcode/script": {"POST": gcode_script},
    "/printer/print/start": {"POST": lambda args: start_print(required_str(args, "filename")) or "ok"},
}

RPC_METHODS = {
    "server.info": server_info,
    "printer.info": printer_info,
    "printer.objects.list": objects_list,
    "printer.objects.query": objects_query,
    "machine.system_info": system_info,
    "server.spoolman.status": spoolman_status,
    "server.spoolman.get_spool_id": get_spool_id,
    "server.spoolman.post_spool_id": post_spool_id,
    "server.spoolman.proxy": spoolman_proxy,
    "server.database.get_item": database_get,
    "server.database.post_item": database_post,
    "server.files.metadata": file_metadata,
    "printer.gcode.script": gcode_script,
    "server.files.start_local_print": start_local_print,
}


def jsonrpc(message):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid Request"}, "id": None}
    request_id = message.get("id")
    handler = RPC_METHODS.get(message["method"])
    if handler is None:
        return {"jsonrpc": "2.0", "error": {"code": -32601, "message": f"Method not found: {message['method']}"},
                "id": request_id}
    params = message.get("params")
    try:
        result = handler(params if isinstance(params, dict) else {})
    except MoonrakerError as exc:
        return {"jsonrpc": "2.0", "error": {"code": exc.code, "message": exc.message}, "id": request_id}
    return {"jsonrpc": "2.0", "result": result, "id": request_id}


class Handler(BaseHTTPRequestHandler):
    server_version = "MoonrakerMock/1"

    def send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, code, message):
        self.send_json(code, {"error": {"code": code, "message": message, "traceback": ""}})

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw.strip():
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise MoonrakerError(400, "Malformed JSON body") from None

    def upload(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        match = re.search(rb'filename="([^"]+)"', raw)
        name = match.group(1).decode("utf-8", "replace") if match else "upload.gcode"
        UPLOADS.append({"filename": name, "bytes": len(raw), "spooler_marked": b"Spooler" in raw[-4096:]})
        print(f"upload {name}: {len(raw)} bytes", file=sys.stderr, flush=True)
        started = re.search(rb'name="print"\r\n\r\ntrue', raw) is not None
        if started:
            start_print(name)
        return {"item": {"path": name, "root": "gcodes"}, "action": "create_file", "print_started": started}

    def read_frame(self):
        head = self.rfile.read(2)
        if len(head) < 2:
            return None
        opcode, masked, length = head[0] & 0x0F, head[1] & 0x80, head[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", self.rfile.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self.rfile.read(8))[0]
        mask = self.rfile.read(4) if masked else b""
        data = self.rfile.read(length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return opcode, data

    def write_frame(self, opcode, payload):
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack(">H", n)
        else:
            head += bytes([127]) + struct.pack(">Q", n)
        self.wfile.write(head + payload)
        self.wfile.flush()

    def websocket(self):
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        while True:
            frame = self.read_frame()
            if frame is None:
                return
            opcode, payload = frame
            if opcode == 8:
                self.write_frame(8, b"")
                return
            if opcode == 9:
                self.write_frame(10, payload)
                continue
            if opcode != 1:
                continue
            try:
                message = json.loads(payload.decode("utf-8"))
            except ValueError:
                continue
            reply = jsonrpc(message)
            if isinstance(message, dict) and message.get("id") is not None:
                self.write_frame(1, json.dumps(reply).encode("utf-8"))

    def handle_request(self, method):
        parts = urllib.parse.urlsplit(self.path)
        if API_KEY and self.headers.get("X-Api-Key") != API_KEY:
            self.send_error_json(401, "Unauthorized")
            return
        try:
            args = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
            if parts.path == "/websocket" and method == "GET" and self.headers.get("Upgrade", "").lower() == "websocket":
                self.websocket()
                return
            if parts.path == "/server/files/upload" and method == "POST":
                self.send_json(201, {"result": self.upload()})
                return
            body = self.read_body() if method == "POST" else {}
            if parts.path == "/server/jsonrpc" and method == "POST":
                self.send_json(200, jsonrpc(body))
                return
            handlers = ROUTES.get(parts.path)
            if handlers is None:
                raise MoonrakerError(404, "Not Found")
            if method not in handlers:
                raise MoonrakerError(405, "Method Not Allowed")
            if isinstance(body, dict):
                args.update(body)
            self.send_json(200, {"result": handlers[method](args)})
        except MoonrakerError as exc:
            self.send_error_json(exc.code, exc.message)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")


def main():
    server = ThreadingHTTPServer((LISTEN, PORT), Handler)
    server.daemon_threads = True
    print(f"Moonraker mock ({PRINTER}, {TOOLS} toolhead(s)) on {LISTEN}:{PORT}, Spoolman: {SPOOLMAN_URL or 'off'}",
          file=sys.stderr, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
