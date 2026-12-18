import base64
import hashlib
import html
import http.client
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.printables.com/graphql/"
SITE = "https://www.printables.com"
MEDIA = "https://media.printables.com/"
ACCOUNT = "https://account.prusa3d.com"
CLIENT_ID = "oamhmhZez7opFosnwzElIgE2oGgI2iJORSkw587O"
REDIRECT_URI = "prusaslicer://login"
USER_AGENT = "PancakeSlicer-printkit/1.0"
AUTH_ENV = "PRINTKIT_PRINTABLES_AUTH"

SORTS = {"best": "best_match", "popular": "popular", "latest": "latest", "makes": "makes_count", "rating": "rating"}
GROUPS = (("stls", "model"), ("gcodes", "gcode"), ("slas", "sla"), ("otherFiles", "other"))
FILE_TYPES = {"model": "stl", "gcode": "gcode", "sla": "sla", "other": "other", "pack": "pack"}
PREVIEW_DIRS = {"model": "stls", "gcode": "gcodes", "sla": "slas", "other": "other_files"}


class PrintablesError(RuntimeError):
    pass


class LoginRequired(PrintablesError):
    pass


def _http(url, data=None, headers=None, timeout=30):
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()[:2000].decode("utf-8", "replace")
        if "<html" in body.lower():
            body = "blocked by Cloudflare" if "cloudflare" in body.lower() else "HTML error page"
        raise PrintablesError(f"HTTP {exc.code} from {urllib.parse.urlsplit(url).netloc}: {body}") from None
    except urllib.error.URLError as exc:
        raise PrintablesError(f"{urllib.parse.urlsplit(url).netloc} unreachable: {exc.reason}") from None
    except TimeoutError:
        raise PrintablesError(f"{urllib.parse.urlsplit(url).netloc} timed out") from None
    except (OSError, http.client.HTTPException) as exc:
        raise PrintablesError(f"{urllib.parse.urlsplit(url).netloc} failed: {exc!r}") from None


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _jwt_exp(token):
    try:
        payload = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
        return float(payload["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return 0.0


def _token_request(fields):
    body = urllib.parse.urlencode({"client_id": CLIENT_ID, **fields}).encode()
    try:
        raw = _http(ACCOUNT + "/o/token/", body, {"Content-Type": "application/x-www-form-urlencoded"})
    except PrintablesError as exc:
        if "invalid_grant" in str(exc):
            raise LoginRequired("invalid_grant") from None
        raise
    data = json.loads(raw)
    if not data.get("access_token"):
        raise PrintablesError(f"Prusa Account returned no token: {data}")
    return data


def _write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class Auth:
    def __init__(self, path, access_path):
        self.path = Path(path)
        self.access_path = Path(access_path)
        self.lock = threading.Lock()

    def _read(self):
        data = _read_json(self.path)
        return data if data and data.get("refresh_token") else None

    def _publish(self, data):
        _write_private(self.access_path, {"access_token": data["access_token"], "expires_at": data["expires_at"], "user": data.get("user")})

    def _clear(self):
        self.path.unlink(missing_ok=True)
        self.access_path.unlink(missing_ok=True)

    def store(self, login):
        tokens, user = login["tokens"], login["user"]
        data = {
            "access_token": tokens["access_token"],
            "refresh_token": tokens["refresh_token"],
            "expires_at": _jwt_exp(tokens["access_token"]) or time.time() + float(tokens.get("expires_in") or 3600),
            "user": user,
            "connected_at": time.time(),
        }
        with self.lock:
            _write_private(self.path, data)
            self._publish(data)
        return data

    def status(self):
        data = self._read()
        if not data:
            return {"connected": False}
        return {"connected": True, "user": (data.get("user") or {}).get("name") or "", "connected_at": data.get("connected_at")}

    def refresh(self, margin=900):
        with self.lock:
            data = self._read()
            if not data:
                self.access_path.unlink(missing_ok=True)
                return False
            if float(data.get("expires_at") or 0) - margin > time.time():
                if not self.access_path.exists():
                    self._publish(data)
                return True
            try:
                tokens = _token_request({"grant_type": "refresh_token", "refresh_token": data["refresh_token"]})
            except LoginRequired:
                self._clear()
                return False
            data = {**data, "access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token") or data["refresh_token"],
                    "expires_at": _jwt_exp(tokens["access_token"]) or time.time() + float(tokens.get("expires_in") or 3600)}
            _write_private(self.path, data)
            self._publish(data)
            return True

    def logout(self):
        with self.lock:
            self._clear()


def finish_login(verifier, pasted):
    code = code_from(pasted)
    if not code:
        raise PrintablesError("Kein Code gefunden. Erwartet wird die Adresse prusaslicer://login?code=… oder nur der Code.")
    try:
        tokens = _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI, "code_verifier": verifier})
    except LoginRequired:
        raise PrintablesError("Prusa hat den Code abgelehnt: Er ist abgelaufen (nur etwa eine Minute gültig), wurde schon benutzt oder stammt von einem älteren Link. Konto noch einmal wählen und den neuen Code sofort einfügen.") from None
    if not tokens.get("refresh_token"):
        raise PrintablesError("Prusa hat kein Refresh-Token geliefert.")
    user = {"id": None, "name": ""}
    try:
        me = Printables(token=tokens["access_token"]).gql("query { me { id publicUsername handle } }").get("me") or {}
        user = {"id": me.get("id"), "name": me.get("publicUsername") or me.get("handle") or ""}
    except PrintablesError:
        pass
    return {"tokens": tokens, "user": user}


class AgentToken:
    def __init__(self, path=None):
        path = path or os.environ.get(AUTH_ENV) or ""
        self.path = Path(path) if path else None

    def _data(self):
        data = _read_json(self.path) if self.path else None
        return data if data and data.get("access_token") else None

    def status(self):
        data = self._data()
        if not data:
            return {"connected": False}
        valid = float(data.get("expires_at") or 0) - 30 > time.time()
        return {"connected": True, "valid": valid, "user": (data.get("user") or {}).get("name") or ""}

    def token(self):
        data = self._data()
        if not data:
            return None
        if float(data.get("expires_at") or 0) - 30 <= time.time():
            raise LoginRequired("the Printables sign-in has expired and the plugin could not renew it; the user must connect Printables again in the chat settings (gear icon)")
        return data["access_token"]


def login_start():
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    query = urllib.parse.urlencode({"client_id": CLIENT_ID, "response_type": "code", "code_challenge": challenge, "code_challenge_method": "S256",
                                    "scope": "basic_info", "redirect_uri": REDIRECT_URI})
    return verifier, f"{ACCOUNT}/o/authorize/?{query}&choose_account=1"


def code_from(text):
    text = (text or "").strip()
    match = re.search(r"[?&]code=([^&#\s]+)", text)
    if match:
        return urllib.parse.unquote(match.group(1))
    return text if re.fullmatch(r"[A-Za-z0-9._~-]{8,200}", text) else ""


def model_id(ref):
    text = str(ref or "").strip()
    match = re.search(r"printables\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?model/(\d+)", text) or re.fullmatch(r"(?:printables:)?(\d+)(?:-[\w-]*)?", text)
    if not match:
        raise PrintablesError(f"not a Printables model id or URL: {ref!r}")
    return match.group(1)


def model_url(mid, slug=""):
    return f"{SITE}/model/{mid}" + (f"-{slug}" if slug else "")


def media_url(path, thumb=None):
    if not path:
        return ""
    if thumb:
        head, _, name = path.rpartition("/")
        stem, _, ext = name.rpartition(".")
        if stem and ext:
            return f"{MEDIA}{head}/thumbs/inside/{thumb}/{ext.lower()}/{stem}.webp"
    return MEDIA + path


def html_to_text(raw):
    text = re.sub(r"(?i)<br\s*/?>", "\n", raw or "")
    text = re.sub(r"(?i)</(p|div|h\d|ul|ol|tr)>", "\n\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "\n- ", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


_SUMMARY = "id name slug datePublished ratingAvg ratingCount likesCount downloadCount makesCount premium price user { publicUsername handle } license { abbreviation name } image { filePath }"

_SEARCH = """query Search($query: String!, $limit: Int, $offset: Int, $ordering: SearchChoicesEnum, $paid: PaidEnum) {
  result: searchPrints2(query: $query, printType: print, limit: $limit, offset: $offset, ordering: $ordering, paid: $paid) {
    totalCount items { %s }
  }
}""" % _SUMMARY

_MODEL = """query Model($id: ID!) {
  model: print(id: $id) {
    %s summary description displayCount commentCount mmu printDuration numPieces weight nozzleDiameters layerHeights
    category { path { name } } tags { name } materials { name } printer { name } images { filePath } pdfFilePath
    remixParents { parentPrintId parentPrintName url }
    stls { id name fileSize note filePreviewPath }
    gcodes { id name fileSize note filePreviewPath printDuration layerHeight nozzleDiameter weight printer { name } material { name } }
    slas { id name fileSize note filePreviewPath }
    otherFiles { id name fileSize note filePreviewPath }
    downloadPacks { id name fileSize fileType }
  }
}""" % _SUMMARY

_LINK = """mutation Link($id: ID!, $model: ID!, $type: DownloadFileTypeEnum!) {
  result: getDownloadLink(id: $id, printId: $model, fileType: $type, source: model_detail) { ok errors { messages } output { link } }
}"""


class Printables:
    def __init__(self, auth=None, token=None):
        self.auth = auth
        self.fixed_token = token

    def _token(self):
        if self.fixed_token:
            return self.fixed_token
        return self.auth.token() if self.auth else None

    def gql(self, query, variables=None, signed=False):
        headers = {"Content-Type": "application/json"}
        token = self._token() if signed or self.fixed_token else None
        if token:
            headers["Authorization"] = "Bearer " + token
        raw = _http(API, json.dumps({"query": query, "variables": variables or {}}).encode(), headers)
        payload = json.loads(raw)
        if payload.get("errors"):
            raise PrintablesError("; ".join(str(e.get("message")) for e in payload["errors"]))
        return payload.get("data") or {}

    def search(self, query, limit=10, offset=0, sort="best", free=False):
        variables = {"query": query, "limit": limit, "offset": offset, "ordering": SORTS.get(sort, sort)}
        if free:
            variables["paid"] = "free"
        result = self.gql(_SEARCH, variables).get("result") or {}
        return result.get("totalCount") or 0, result.get("items") or []

    def model(self, ref):
        mid = model_id(ref)
        model = self.gql(_MODEL, {"id": mid}).get("model")
        if not model:
            raise PrintablesError(f"Printables model {mid} not found")
        return model

    def files(self, model):
        out = []
        for group, kind in GROUPS:
            for f in model.get(group) or []:
                out.append({**f, "kind": kind, "name": str(f.get("name") or f"file-{f.get('id')}")})
        for p in model.get("downloadPacks") or []:
            out.append({**p, "kind": "pack", "name": p.get("name") or f"{model.get('slug') or model['id']}-{str(p.get('fileType') or 'files').lower()}.zip"})
        return out

    def link(self, model, f):
        if not self._token():
            return None, "login"
        data = self.gql(_LINK, {"id": f["id"], "model": model["id"], "type": FILE_TYPES[f["kind"]]}, signed=True).get("result") or {}
        if data.get("ok") and (data.get("output") or {}).get("link"):
            return data["output"]["link"], None
        messages = [m for e in data.get("errors") or [] for m in e.get("messages") or []]
        return None, ", ".join(messages) or "no link"

    def media_fallback(self, f):
        path = f.get("filePreviewPath") or ""
        folder = PREVIEW_DIRS.get(f.get("kind"))
        match = re.fullmatch(r"(media/prints/\d+/%s/[^/]+)/(.+)_preview\.png" % re.escape(folder or "-"), path)
        if not match or "." not in (f.get("name") or ""):
            return None
        return f"{MEDIA}{match.group(1)}/{match.group(2)}.{f['name'].rsplit('.', 1)[1].lower()}"

    def _no_download(self, f, error):
        if error == "login":
            return LoginRequired("Printables only allows downloads for signed-in users and this file has no public copy; ask the user to connect Printables in the chat settings (gear icon)")
        if isinstance(error, LoginRequired):
            return error
        if "turnstile" in str(error or ""):
            return LoginRequired("Printables blocked the download (Turnstile) and this file has no public copy; the user can download it on the files page")
        return PrintablesError(f"no download link for {f['name']}: {error}")

    def fetch(self, model, f, dest):
        try:
            link, error = self.link(model, f)
        except PrintablesError as exc:
            link, error = None, exc
        fallback = self.media_fallback(f)
        sources = [u for u in (link, fallback) if u]
        last = None
        for url in sources:
            try:
                data = _http(url, headers={"Accept": "*/*"}, timeout=300)
            except PrintablesError as exc:
                last = exc
                continue
            size = f.get("fileSize")
            if url == fallback and size and len(data) != int(size):
                last = PrintablesError(f"public copy of {f['name']} has the wrong size")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            return {"path": str(dest), "bytes": len(data), "via": "download link" if url == link else "public media copy"}
        if not link:
            raise self._no_download(f, error)
        raise last or PrintablesError(f"download of {f['name']} failed")


def safe_filename(name, fallback):
    name = re.sub(r"[^\w.+-]+", "_", Path(str(name or "")).name).strip("._")
    return name or fallback
