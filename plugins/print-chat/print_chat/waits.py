import json
import re
import secrets
from urllib.parse import quote

MAX_ACTIVE = 10
MAX_SECONDS = 7 * 86400
DEFAULT_TIMEOUT = 86400
POLL_SECONDS = {"printer": 10, "slice": 5}
OPS = ("eq", "ne", "in", "not_in", "gt", "gte", "lt", "lte", "changed")
NUMERIC = ("gt", "gte", "lt", "lte")
FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")
SYMBOL = {"eq": "=", "ne": "≠", "in": "∈", "not_in": "∉", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "changed": "ändert sich"}

SCHEMA = {
    "type": "object",
    "properties": {
        "note": {"type": "string", "description": "What you want to do when it fires. It comes back to you in the trigger message."},
        "after_seconds": {"type": "number", "description": "Without printer or slice: a plain timer. With one: start checking only after this delay."},
        "printer": {"type": "string", "description": "Printer id or name, as the pancakeslicer tools use it. Polls GET /api/v1/printers/{printer}/status."},
        "slice": {"type": "string", "description": "Slice job id. Polls GET /api/v1/slices/{slice}."},
        "field": {"type": "string", "description": "Dotted path into that JSON, e.g. state, progress, layer, nozzle.actual, bed.actual. Default: state."},
        "op": {"type": "string", "enum": list(OPS), "description": "Comparison. Default: in for a list value, else eq. changed fires when the field differs from its value now."},
        "value": {"description": "Value to compare with: string, number or list of them."},
        "timeout_seconds": {"type": "number", "description": f"Give up after this many seconds (default {DEFAULT_TIMEOUT}, max {MAX_SECONDS}). A timeout also fires, so you can react."},
    },
    "required": ["note"],
}

DESCRIPTION = (
    "Register a trigger instead of waiting. Returns at once; end your turn afterwards. When the condition holds (or the timer runs out, or it times out), "
    "you get a new message in this chat with your note and the current value, and can continue from there. "
    "Conditions compare one field of a printer status or a slice job. The user sees pending waits and can cancel them."
)


class WaitError(ValueError):
    pass


def _seconds(value, name):
    if value in (None, ""):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise WaitError(f"{name} must be a number of seconds.")
    if not 0 < out <= MAX_SECONDS:
        raise WaitError(f"{name} must be between 1 and {MAX_SECONDS} seconds.")
    return out


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def build(args, now):
    note = str(args.get("note") or "").strip()
    if not note:
        raise WaitError("note is required: say what you want to do when it fires.")
    printer = str(args.get("printer") or "").strip()
    slice_id = str(args.get("slice") or "").strip()
    if printer and slice_id:
        raise WaitError("Give either printer or slice, not both.")
    after = _seconds(args.get("after_seconds"), "after_seconds")
    timeout = _seconds(args.get("timeout_seconds"), "timeout_seconds")
    w = {"id": "w-" + secrets.token_hex(4), "created": now, "note": note[:2000], "status": "pending"}
    if not (printer or slice_id):
        if not after:
            raise WaitError("Give after_seconds for a plain timer, or printer/slice with a condition.")
        w.update(source={"kind": "time"}, at=now + after)
        return w
    field = str(args.get("field") or "state").strip()
    if not FIELD.match(field):
        raise WaitError("field must be a dotted path such as state, progress or nozzle.actual.")
    value = args.get("value")
    op = str(args.get("op") or ("in" if isinstance(value, list) else "eq")).strip()
    if op not in OPS:
        raise WaitError(f"op must be one of {', '.join(OPS)}.")
    if op != "changed" and value is None:
        raise WaitError(f"value is required for op {op}.")
    if op in ("in", "not_in") and not isinstance(value, list):
        value = [value]
    if op in ("eq", "ne") and isinstance(value, list):
        raise WaitError("Use op in or not_in for a list of values.")
    if op in NUMERIC and _number(value) is None:
        raise WaitError(f"op {op} needs a number as value.")
    if op == "changed":
        value = None
    not_before = now + (after or 0)
    expires = now + timeout if timeout else not_before + DEFAULT_TIMEOUT
    if expires <= not_before:
        raise WaitError("timeout_seconds must be longer than after_seconds.")
    w.update(source={"kind": "printer" if printer else "slice", "id": printer or slice_id}, field=field, op=op, value=value, not_before=not_before, expires=expires)
    return w


def source_path(w):
    src = w["source"]
    if src["kind"] == "printer":
        return f"/api/v1/printers/{quote(src['id'], safe='')}/status"
    return f"/api/v1/slices/{quote(src['id'], safe='')}?request=0"


def lookup(data, field):
    cur = data
    for key in field.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            return None
    return cur


def _same(a, b):
    na, nb = _number(a), _number(b)
    if na is not None and nb is not None and not isinstance(a, str) and not isinstance(b, str):
        return na == nb
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return a == b


def matches(w, current, baseline=None):
    op, value = w["op"], w.get("value")
    if op == "eq":
        return _same(current, value)
    if op == "ne":
        return not _same(current, value)
    if op == "in":
        return any(_same(current, v) for v in value)
    if op == "not_in":
        return not any(_same(current, v) for v in value)
    if op == "changed":
        return not _same(current, baseline)
    cur, ref = _number(current), _number(value)
    if cur is None or ref is None:
        return False
    return {"gt": cur > ref, "gte": cur >= ref, "lt": cur < ref, "lte": cur <= ref}[op]


def _show(value):
    return json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value


def describe(w):
    src = w["source"]
    if src["kind"] == "time":
        return "Timer"
    who = f"Drucker „{src['id']}“" if src["kind"] == "printer" else f"Slice {src['id']}"
    if w["op"] == "changed":
        return f"{who}: {w['field']} ändert sich"
    value = ", ".join(_show(v) for v in w["value"]) if isinstance(w["value"], list) else _show(w["value"])
    return f"{who}: {w['field']} {SYMBOL[w['op']]} {value}"


def _condition(w):
    src = w["source"]
    if src["kind"] == "time":
        return "timer"
    what = f'printer "{src["id"]}"' if src["kind"] == "printer" else f'slice "{src["id"]}"'
    if w["op"] == "changed":
        return f"{what} {w['field']} changed"
    return f"{what} {w['field']} {w['op']} {json.dumps(w['value'], ensure_ascii=False)}"


def view(w, last=None, error=None):
    out = {"id": w["id"], "text": describe(w), "note": w["note"], "status": w.get("status", "pending"), "created": w["created"]}
    for key in ("at", "not_before", "expires"):
        if key in w:
            out[key] = w[key]
    if last is not None:
        out["last"] = last
    if error:
        out["error"] = error
    return out


def _ago(seconds):
    seconds = int(max(0, seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def listing(w, now, last=None, error=None):
    line = f"- {w['id']}: {_condition(w)}"
    if w["source"]["kind"] == "time":
        line += f", fires in {_ago(w['at'] - now)}"
    else:
        if w.get("not_before", 0) > now:
            line += f", checks from {_ago(w['not_before'] - now)} on"
        line += f", expires in {_ago(w['expires'] - now)}"
        if last is not None:
            line += f", current value {_show(last)}"
        if error:
            line += f", last poll failed: {error}"
    if w.get("status") == "due":
        line += ", fired, waiting for delivery"
    return line + f". Note: {w['note']}"


def fired_text(w):
    fired = w.get("fired") or {}
    outcome = fired.get("outcome")
    if outcome == "timer":
        return "Timer abgelaufen"
    if outcome == "timeout":
        return f"Wartezeit überschritten: {describe(w)}"
    if outcome == "error":
        return f"Warten abgebrochen: {describe(w)}"
    return f"Trigger ausgelöst: {describe(w)}"


def agent_message(w, now):
    fired = w.get("fired") or {}
    outcome = fired.get("outcome")
    head = {"timer": "timer ran out", "timeout": "timed out before the condition held", "error": "was stopped because the source failed"}.get(outcome, "fired")
    lines = [f"[Wait trigger {w['id']} {head}]", f"Condition: {_condition(w)}."]
    if "value" in fired and fired["value"] is not None:
        lines.append(f"Current value: {_show(fired['value'])}.")
    if fired.get("detail"):
        lines.append(f"Detail: {fired['detail']}")
    lines.append(f"Registered {_ago(now - w['created'])} ago with your note: {w['note']}")
    lines.append("This message comes from the wait trigger, not from the user.")
    return "\n".join(lines)


def remaining(waits):
    return sum(1 for w in waits if w.get("status") == "pending")
