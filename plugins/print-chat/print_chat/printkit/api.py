import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid


class ApiError(RuntimeError):
    pass


def server_url():
    url = (os.environ.get("PANCAKE_URL") or "").rstrip("/")
    if not url:
        raise ApiError("PANCAKE_URL is not set")
    return url


def request(url, method="GET", body=None, headers=None, timeout=30, raw=False):
    data = None
    hdrs = {"Accept": "application/json"}
    hdrs.update(headers or {})
    if body is not None and not isinstance(body, (bytes, bytearray)):
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = bytes(body)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:2000]
        raise ApiError(f"{method} {url} -> HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise ApiError(f"{method} {url} failed: {exc.reason}") from None
    if raw:
        return payload
    text = payload.decode("utf-8", "replace")
    try:
        return json.loads(text) if text.strip() else None
    except ValueError:
        return text


def pancake(path, method="GET", body=None, timeout=30):
    headers = {}
    token = os.environ.get("PANCAKE_TOKEN") or ""
    if token:
        headers["Authorization"] = "Bearer " + token
    return request(server_url() + path, method, body, headers, timeout)


def multipart(fields, files):
    boundary = "printkit" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
    for name, (filename, content) in files.items():
        out += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
        out += content + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def quote(path, safe="/"):
    return urllib.parse.quote(path, safe=safe)
