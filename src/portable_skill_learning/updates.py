"""Opt-in updates for the unpinned uv tool, independent of project learning state."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from http.client import HTTPException
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .adapters.codex import EVALUATION
from .replay import _review_lock
from .store import atomic_write, json_text

PACKAGE = "improve-skills-loop-system"
RELEASES = "https://api.github.com/repos/GIY0201/Improve-Skills-loop-System/releases"
DAY = 86400
ROOT = Path.home() / ".portable-skill-learning" / "updates"
PREFIX = Path(sys.prefix).resolve()
FAILURES = (OSError, ValueError, HTTPException, subprocess.SubprocessError, RecursionError)


def _version(text):
    number = r"(?:0|[1-9][0-9]{0,8})"
    if not isinstance(text, str) or not re.fullmatch(rf"{number}\.{number}\.{number}", text):
        raise ValueError("Expected a stable X.Y.Z version")
    return tuple(map(int, text.split(".")))


def _current():
    if not Path(__file__).resolve().is_relative_to(PREFIX):
        project = Path(__file__).resolve().parents[2] / "pyproject.toml"
        if project.is_file():
            return tomllib.loads(project.read_text("utf-8"))["project"]["version"]
    try:
        return metadata.version(PACKAGE)
    except metadata.PackageNotFoundError as error:
        raise ValueError("Cannot identify the installed package") from error


def _get(url, limit=1024 * 1024):
    request = Request(url, headers={"User-Agent": PACKAGE})
    with urlopen(request, timeout=10) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected release redirect")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Download exceeds size limit")
    return data


def _release(ref="latest"):
    doc = json.loads(_get(f"{RELEASES}/{ref}"))
    if (not isinstance(doc, dict) or doc.get("draft") is not False or doc.get("prerelease") is not False
            or not isinstance(doc.get("tag_name"), str) or not doc["tag_name"].startswith("v")):
        raise ValueError("Expected a published GitHub release")
    version = doc["tag_name"][1:]
    _version(version)
    return version, doc


def _wheel(folder, version, release):
    """Accept only the same universal wheel published by both release channels."""
    name = f"{PACKAGE.replace('-', '_')}-{version}-py3-none-any.whl"
    assets = release.get("assets")
    if not isinstance(assets, list) or release.get("tag_name") != "v" + version:
        raise ValueError("Wrong GitHub release")
    hashes = [a.get("digest") for a in assets if isinstance(a, dict) and a.get("name") == name]
    if len(hashes) != 1 or not re.fullmatch("sha256:[a-f0-9]{64}", str(hashes[0])):
        raise ValueError("GitHub wheel checksum unavailable")
    doc = json.loads(_get(f"https://pypi.org/pypi/{PACKAGE}/{version}/json"))
    urls = doc.get("urls") if isinstance(doc, dict) else None
    if not isinstance(urls, list):
        raise ValueError("Invalid PyPI release")
    files = [f for f in urls if isinstance(f, dict) and f.get("filename") == name]
    if len(files) != 1 or files[0].get("yanked") is not False or files[0].get("packagetype") != "bdist_wheel":
        raise ValueError("PyPI wheel unavailable or withdrawn")
    file = files[0]
    if not isinstance(file.get("digests"), dict) or file["digests"].get("sha256") != hashes[0][7:]:
        raise ValueError("GitHub and PyPI wheel checksums disagree")
    url = file.get("url")
    parts = urlsplit(url) if isinstance(url, str) else None
    if (not parts or parts.scheme != "https" or parts.netloc != "files.pythonhosted.org"
            or not parts.path.endswith("/" + name) or parts.query or parts.fragment):
        raise ValueError("Unexpected PyPI file URL")
    data = _get(url, 8 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != hashes[0][7:]:
        raise ValueError("Downloaded wheel checksum mismatch")
    path = folder / name
    path.write_bytes(data)
    return path


def _entrypoint():
    receipt = PREFIX / "uv-receipt.toml"
    if (PREFIX.name != PACKAGE or not Path(__file__).resolve().is_relative_to(PREFIX)
            or not receipt.is_file() or receipt.is_symlink()):
        raise ValueError("Updates require a standard uv tool installation")
    tool = tomllib.loads(receipt.read_text("utf-8")).get("tool")
    if (not isinstance(tool, dict) or tool.get("requirements") != [{"name": PACKAGE}]
            or any(tool.get(k) for k in ("constraints", "overrides", "options", "with-editable"))):
        raise ValueError("Pinned, Git and customized installations require manual updates")
    entries = tool.get("entrypoints")
    if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
        raise ValueError("Unexpected uv entry points")
    path = Path(str(entries[0].get("install-path")))
    name = "skill-learning.exe" if os.name == "nt" else "skill-learning"
    if (not path.is_absolute() or path.name != name or not path.is_file()
            or (path.is_symlink() and not path.resolve().is_relative_to(PREFIX))
            or entries[0].get("from") != PACKAGE):
        raise ValueError("Unexpected uv launcher")
    return path


def _install(uv, launcher, wheel, version):
    # Supply a one-time wheel reference. --find-links would permanently change uv's receipt.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PYTHON", "PIP_"))}
    env.update(UV_TOOL_DIR=str(PREFIX.parent), UV_TOOL_BIN_DIR=str(launcher.parent))
    options = dict(env=env, cwd=wheel.parent, stdin=subprocess.DEVNULL, capture_output=True,
                   timeout=60, check=True)
    subprocess.run([uv, "tool", "upgrade", "--no-config", "--offline", "--no-cache",
                    "--no-python-downloads", f"{PACKAGE} @ {wheel.as_uri()}"], **options)
    if _entrypoint() != launcher:
        raise ValueError("The uv launcher changed")
    probe = subprocess.run([sys.executable, "-I", "-c",
                            f"from importlib.metadata import version; print(version('{PACKAGE}'))"], **options)
    if probe.stdout.strip() != version.encode():
        raise ValueError("Installed version did not match the release")
    subprocess.run([sys.executable, "-I", "-m", "portable_skill_learning.cli", "--help"], **options)


def _read(name):
    try:
        doc = json.loads((ROOT / name).read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(doc, dict):
        raise ValueError("Invalid updater settings")
    return doc


def _write(name, data):
    atomic_write(ROOT / name, json_text(data).encode(), mode=0o600)


def _settings():
    doc = _read("enabled.json")
    return doc if doc.get("prefix") == str(PREFIX) else {}


def _due():
    try:
        return time.time() - (ROOT / "last.json").stat().st_mtime >= DAY
    except FileNotFoundError:
        return True


def _apply(current, target, release, uv, consent):
    launcher = _entrypoint()
    if not Path(uv).is_file() or not os.access(uv, os.X_OK):
        raise ValueError("uv is unavailable. Run update --enable again after restoring uv")
    with TemporaryDirectory(dir=ROOT) as directory:
        folder = Path(directory)
        new = _wheel(folder, target, release)
        _, previous = _release("tags/v" + current)
        old = _wheel(folder, current, previous)
        if _entrypoint() != launcher or _current() != current or (consent and _settings() != consent):
            raise ValueError("Installation or consent changed during download")
        try:
            _install(uv, launcher, new, target)
        except FAILURES as error:
            try:
                _install(uv, launcher, old, current)
            except FAILURES as recovery:
                raise ValueError("Recovery failed. Reinstall the uv tool manually") from recovery
            raise ValueError("Upgrade failed. Restored the previous release") from error


def run(action):
    if os.environ.get(EVALUATION):
        raise ValueError("Updates are disabled during evaluation")
    current = _current()
    if action == "disable":
        (ROOT / "enabled.json").unlink(missing_ok=True)
        return {"enabled": False}
    if action == "status":
        return {"enabled": bool(_settings()), "installed": current, "last": _read("last.json")}
    _version(current)
    if action in ("enable", "now"):
        _entrypoint()
        uv = shutil.which("uv")
        if not uv or not Path(uv).is_absolute():
            raise ValueError("uv must be on PATH")
        if action == "enable":
            # Retain stable package manager symlinks across upgrades of uv itself.
            _write("enabled.json", {"prefix": str(PREFIX), "uv": uv})
            return {"enabled": True, "interval_hours": 24}
    if action == "check":
        try:
            target, _ = _release()
        except FAILURES as error:
            raise ValueError("Could not check the stable GitHub release") from error
        return {"installed": current, "latest": target, "available": _version(target) > _version(current)}
    if action not in ("now", "background"):
        raise ValueError("Unknown update action")
    with _review_lock(ROOT / "update.lock"):
        consent = None
        if action == "background":
            consent = _settings()
            if not consent or not _due():
                return {"state": "skipped"}
            uv = consent.get("uv")
            if not isinstance(uv, str) or not Path(uv).is_absolute():
                raise ValueError("Enable automatic updates again to locate uv")
        result = {"installed": current, "checked_at": int(time.time())}
        try:
            if consent:
                _entrypoint()
            target, release = _release()
            result.update(latest=target, state="current")
            if _version(target) > _version(current):
                _apply(current, target, release, uv, consent)
                result.update(state="updated", previous=current, installed=target)
        except FAILURES as error:
            result.update(state="error", reason=str(error) if isinstance(error, ValueError)
                          else "Release download or update failed")
        _write("last.json", result)
        return result


def launch_if_due():
    """On connected use, keep network and installation work out of the hook."""
    try:
        if (os.environ.get(EVALUATION) or PREFIX.name != PACKAGE
                or not (ROOT / "enabled.json").is_file() or not _due() or not _settings()):
            return
        flags = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                 else {"start_new_session": True})
        subprocess.Popen([sys.executable, "-I", "-m", "portable_skill_learning.updates"],
                         cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **flags)
    except FAILURES:
        pass


if __name__ == "__main__":
    run("background")
