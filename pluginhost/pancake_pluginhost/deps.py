import glob
import hashlib
import importlib.util
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys

log = logging.getLogger("pluginhost")

TIMEOUT = 600
EXTRA = re.compile(r";.*\bextra\s*==")
MARKER = ".requirements-sha256"


def requirements(plugin):
    out = []
    for req in plugin.dependencies or []:
        req = str(req).strip()
        if req and not EXTRA.search(req) and req not in out:
            out.append(req)
    return out


def pip_command():
    if importlib.util.find_spec("pip") is not None:
        return [sys.executable, "-m", "pip"]
    spec = importlib.util.find_spec("ensurepip")
    if spec is not None and spec.origin:
        wheels = sorted(glob.glob(os.path.join(os.path.dirname(spec.origin), "_bundled", "pip-*.whl")))
        if wheels:
            return [sys.executable, os.path.join(wheels[-1], "pip")]
    return None


def _digest(reqs):
    key = {"requirements": reqs, "python": sys.version, "platform": platform.platform(), "machine": platform.machine()}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode("utf-8")).hexdigest()


def _tail(text, limit=4000):
    text = (text or "").strip()
    return text[-limit:]


def ensure(plugin, work_dir):
    reqs = requirements(plugin)
    if not reqs:
        return None
    target = os.path.join(plugin.folder, "__deps__")
    digest = _digest(reqs)
    try:
        with open(os.path.join(target, MARKER), encoding="utf-8") as fh:
            if fh.read().strip() == digest:
                return target
    except OSError:
        pass
    pip = pip_command()
    if pip is None:
        raise RuntimeError("Failed to install plugin dependencies: pip is not available in the plugin Python runtime")
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    links = []
    if any(f.endswith(".whl") and os.path.join(plugin.folder, f) != plugin.entry for f in os.listdir(plugin.folder)):
        links = ["--find-links", plugin.folder]
    cmd = pip + ["install", "--disable-pip-version-check", "--no-input", "--target", tmp] + links + reqs
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}
    env.update({"PIP_NO_INPUT": "1", "PYTHONNOUSERSITE": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"})
    log.info("%s: installing dependencies %s", plugin.key, ", ".join(reqs))
    try:
        proc = subprocess.run(cmd, cwd=work_dir, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"Failed to install plugin dependencies: pip install timed out after {TIMEOUT}s")
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"Failed to install plugin dependencies: {exc}")
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        detail = _tail(proc.stderr) or _tail(proc.stdout) or f"exit code {proc.returncode}"
        raise RuntimeError(f"Failed to install plugin dependencies (pip exit code {proc.returncode}): {detail}")
    with open(os.path.join(tmp, MARKER), "w", encoding="utf-8") as fh:
        fh.write(digest)
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)
    log.info("%s: dependencies installed into %s", plugin.key, target)
    return target
