import hashlib
import json
import os
import shutil
import subprocess
import threading
import sys
import urllib.error
import urllib.request
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent

REQUIREMENTS = [
    "claude-agent-sdk>=0.2.199,<0.3",
    "build123d>=0.14,<0.15",
    "bd_warehouse",
    "trimesh>=5.2",
    "manifold3d>=4.0",
    "pillow",
    "scipy",
    "lxml",
    "networkx",
    "opencv-python-headless",
    "resvg-py>=0.5,<0.6",
    "cairosvg",
    "shapely",
    "rtree",
    "python-fcl",
]

DEFAULT_SETTINGS = {"instructions": "", "model": "", "token": "", "cleanup_days": 30}


def _find_bash(path):
    for name in ("bash",):
        found = shutil.which(name, path=path)
        if found:
            return found
    return ""


class Environment:
    def __init__(self, storage):
        self.base = Path(storage)
        self.proc = None
        self.cancelled = False
        self.proc_lock = threading.Lock()
        home = os.environ.get("HOME") or ""
        cache_root = Path(home) / ".cache" / "print-chat" if home and os.access(home, os.W_OK) else self.base / "cache"
        self.cache = cache_root
        self.venv = self.cache / "venv"
        self.home = self.cache / "home"
        self.tmp = self.cache / "tmp"
        self.claude_dir = self.base / "claude"
        self.chats = self.base / "chats"
        self.state_file = self.base / "state.json"
        self.printables_auth = self.base / "printables.json"
        self.printables_access = self.base / "printables-access.json"
        self.server_bin = os.environ.get("ORCA_PLUGINHOST_SERVER_BIN") or shutil.which("pancakeslicer") or ""
        self.server_url = (os.environ.get("ORCA_PLUGINHOST_SERVER_URL") or "").rstrip("/")
        self.host_python = sys.executable
        for d in (self.cache, self.home, self.tmp, self.claude_dir, self.chats):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def python(self):
        return self.venv / "bin" / "python"

    def path_value(self):
        parts = [str(self.venv / "bin"), "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"]
        for p in (os.environ.get("PATH") or "").split(os.pathsep):
            if p and p not in parts:
                parts.append(p)
        return os.pathsep.join(parts)

    def bash(self):
        return _find_bash(self.path_value())

    def requirements_digest(self):
        key = {"req": REQUIREMENTS, "python": sys.version, "host": self.host_python}
        return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()

    def ready(self):
        marker = self.venv / ".print-chat-ready"
        try:
            return self.python.exists() and marker.read_text().strip() == self.requirements_digest()
        except OSError:
            return False

    def bootstrap(self, progress):
        marker = self.venv / ".print-chat-ready"
        env = self.agent_env({})
        created = self.venv / ".print-chat-venv"
        if not (self.python.exists() and created.exists()):
            progress("Python-Umgebung wird angelegt …")
            self._run([self.host_python, "-m", "venv", "--clear", "--system-site-packages", str(self.venv)], env, 300)
            created.write_text("ok")
        progress("Pakete werden installiert (Claude Agent SDK, build123d, trimesh …). Das dauert beim ersten Mal einige Minuten.")
        self._run([str(self.python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade", *REQUIREMENTS], env, 1800)
        progress("Werkzeuge werden eingerichtet …")
        self.install_launchers()
        marker.write_text(self.requirements_digest())

    def install_launchers(self):
        launcher = self.venv / "bin" / "printkit"
        launcher.write_text(f"#!{self.python}\nimport sys\nsys.path.insert(0, {str(PACKAGE_DIR)!r})\nfrom printkit.cli import main\nsys.exit(main())\n")
        launcher.chmod(0o755)
        if self.server_bin and os.path.isfile(self.server_bin):
            link = self.venv / "bin" / "pancakeslicer"
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(self.server_bin)

    def _run(self, cmd, env, timeout):
        with self.proc_lock:
            if self.cancelled:
                raise RuntimeError("Einrichtung abgebrochen")
            proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.proc = proc
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError(f"{' '.join(cmd[:4])} … hat zu lange gedauert")
        finally:
            with self.proc_lock:
                self.proc = None
        if self.cancelled:
            raise RuntimeError("Einrichtung abgebrochen")
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd[:4])} … fehlgeschlagen (Exit {proc.returncode})\n{(out or '')[-4000:]}")
        return out

    def cancel(self):
        with self.proc_lock:
            self.cancelled = True
            proc = self.proc
        if proc and proc.poll() is None:
            proc.kill()

    def install_skills(self):
        src = PACKAGE_DIR / "agent" / "skills"
        dst = self.claude_dir / "skills"
        if src.is_dir():
            for skill in src.iterdir():
                if skill.is_dir():
                    target = dst / skill.name
                    if target.exists():
                        shutil.rmtree(target)
                    shutil.copytree(skill, target)
        settings = self.claude_dir / "settings.json"
        if not settings.exists():
            settings.write_text(json.dumps({"autoUpdates": False}, indent=1))

    def agent_env(self, settings):
        env = {
            "PATH": self.path_value(),
            "HOME": str(self.home),
            "TMPDIR": str(self.tmp),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": os.environ.get("TZ", "UTC"),
            "CLAUDE_CONFIG_DIR": str(self.claude_dir),
            "PIP_CACHE_DIR": str(self.cache / "pip"),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONUNBUFFERED": "1",
            "MPLBACKEND": "Agg",
            "DISABLE_AUTOUPDATER": "1",
            "BASH_DEFAULT_TIMEOUT_MS": "900000",
            "BASH_MAX_TIMEOUT_MS": "3600000",
            "PRINTKIT_SERVER_BIN": self.server_bin,
            "PRINTKIT_PYTHON": str(self.python),
            "PRINTKIT_PRINTABLES_AUTH": str(self.printables_access),
        }
        for key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
            if os.environ.get(key):
                env[key] = os.environ[key]
        bash = self.bash()
        if bash:
            env["SHELL"] = bash
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            env["IS_SANDBOX"] = "1"
        if self.server_url:
            env["PANCAKE_URL"] = self.server_url
        token = (settings or {}).get("token") or ""
        if token:
            env["PANCAKE_TOKEN"] = token
        return env

    def mcp_servers(self, settings):
        if not self.server_bin or not self.server_url:
            return {}
        env = {"PANCAKE_URL": self.server_url}
        token = (settings or {}).get("token") or ""
        if token:
            env["PANCAKE_TOKEN"] = token
        return {"pancakeslicer": {"type": "stdio", "command": self.server_bin, "args": ["mcp", "--url", self.server_url], "env": env, "alwaysLoad": True}}

    def api_get(self, path, settings, timeout=10):
        if not self.server_url:
            raise RuntimeError("server URL unknown")
        req = urllib.request.Request(self.server_url + path, headers={"Accept": "application/json"})
        token = (settings or {}).get("token") or ""
        if token:
            req.add_header("Authorization", "Bearer " + token)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def describe_printers(env, settings):
    try:
        conns = env.api_get("/api/v1/printer-connections", settings).get("connections") or []
    except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
        return f"(Printer list unavailable: {exc})"
    profiles = {}
    try:
        lib = env.api_get("/api/v1/printers", settings).get("library") or []
        for p in lib:
            if isinstance(p, dict) and not p.get("archived"):
                nozzles = [n.get("diameter") for n in p.get("nozzles") or [] if isinstance(n, dict)]
                info = {"name": p.get("name") or p.get("id"), "nozzles": nozzles, "model": " ".join(x for x in (p.get("vendor"), p.get("model")) if x)}
                profiles[p.get("id")] = info
                profiles[p.get("name")] = info
    except (OSError, ValueError, RuntimeError, urllib.error.URLError):
        pass
    if not conns:
        return "No saved printer connections."
    devices = {}
    for c in conns:
        addr = c.get("url") or c.get("host") or c.get("serial") or c.get("id")
        devices.setdefault((c.get("kind"), addr), []).append(c)
    lines = []
    for (kind, addr), group in devices.items():
        lines.append(f"- Device at {addr} · {kind}" + (f" · web UI {group[0].get('web_ui')}" if group[0].get("web_ui") else ""))
        for c in group:
            prof = profiles.get(c.get("printer")) or {}
            nozzle = ", ".join(f"{d:g}" for d in prof.get("nozzles") or [] if isinstance(d, (int, float)))
            bits = [f'"{c.get("name")}"', f"id {c.get('id')}"]
            if prof:
                bits.append(f"profile {prof.get('name')}" + (f" ({prof.get('model')})" if prof.get("model") else ""))
            elif c.get("printer"):
                bits.append(f"profile {c.get('printer')}")
            if nozzle:
                bits.append(f"nozzle {nozzle} mm")
            lines.append("    · configuration " + " · ".join(bits))
    return "\n".join(lines)
