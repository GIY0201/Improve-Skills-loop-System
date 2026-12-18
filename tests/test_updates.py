import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from portable_skill_learning import cli, updates
from portable_skill_learning.adapters.codex import EVALUATION
from portable_skill_learning.store import Store


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.delenv(EVALUATION, raising=False)
    prefix = tmp_path / "tools" / updates.PACKAGE
    prefix.mkdir(parents=True)
    launcher = tmp_path / ("skill-learning.exe" if os.name == "nt" else "skill-learning")
    launcher.touch()
    receipt = prefix / "uv-receipt.toml"
    receipt.write_text(f"""[tool]
requirements = [{{name = "{updates.PACKAGE}"}}]
entrypoints = [{{name = "skill-learning", install-path = '{launcher}', from = "{updates.PACKAGE}"}}]
""", encoding="utf-8")
    monkeypatch.setattr(updates, "PREFIX", prefix)
    monkeypatch.setattr(updates, "__file__", str(prefix / "updates.py"))
    monkeypatch.setattr(updates, "ROOT", tmp_path / "settings")
    monkeypatch.setattr(updates, "_current", lambda: "0.1.9")
    (tmp_path / "uv").touch(mode=0o700)
    monkeypatch.setattr(updates.shutil, "which", lambda _: str(tmp_path / "uv"))
    calls = []

    def fetch(url, limit=None):
        calls.append(url)
        if url.startswith("https://files.pythonhosted.org/"):
            return url.split("/")[-1].encode()
        if url.startswith(updates.RELEASES):
            version = "0.1.10" if url.endswith("/latest") else "0.1.9"
        else:
            assert url.startswith(f"https://pypi.org/pypi/{updates.PACKAGE}/")
            version = url.split("/")[-2]
        name = f"improve_skills_loop_system-{version}-py3-none-any.whl"
        digest = hashlib.sha256(name.encode()).hexdigest()
        if url.startswith(updates.RELEASES):
            doc = {"tag_name": "v" + version, "draft": False, "prerelease": False,
                   "assets": [{"name": name, "digest": "sha256:" + digest}]}
        else:
            doc = {"urls": [{"filename": name, "url": "https://files.pythonhosted.org/" + name,
                              "digests": {"sha256": digest}, "packagetype": "bdist_wheel", "yanked": False}]}
        return json.dumps(doc).encode()

    monkeypatch.setattr(updates, "_get", fetch)
    installed = []

    def install(uv, path, wheel, version):
        assert Path(uv) == tmp_path / "uv" and path == launcher
        assert wheel.read_bytes() == wheel.name.encode()
        installed.append(version)

    monkeypatch.setattr(updates, "_install", install)
    return receipt, calls, installed


def test_cli_manual_check_and_opt_in_are_independent_of_project_state(tool, tmp_path):
    _, calls, installed = tool
    store = Store(tmp_path / "project-data")

    def command(*options):
        return cli._dispatch(cli._parser().parse_args(["update", *options]), store)

    assert not command()["enabled"] and not calls
    assert updates.run("background")["state"] == "skipped" and not calls
    assert command("--check") == {"installed": "0.1.9", "latest": "0.1.10", "available": True}
    assert len(calls) == 1 and not installed
    assert command("--now")["state"] == "updated"
    assert installed == ["0.1.10"] and not command("--status")["enabled"]
    assert not store.directory.exists()


def test_auto_launch_is_detached_throttled_and_respects_disable(tool, monkeypatch):
    _, calls, installed = tool
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: started.append((args, kw)))
    updates.launch_if_due()
    assert not started
    updates.run("enable")
    updates.launch_if_due()
    (cmd, kwargs), = started
    assert cmd == [sys.executable, "-I", "-m", "portable_skill_learning.updates"]
    assert kwargs["cwd"] == updates.ROOT and kwargs["stdout"] == subprocess.DEVNULL and not calls
    assert updates.run("background")["state"] == "updated"
    assert installed == ["0.1.10"]
    updates.launch_if_due()
    assert len(started) == 1 and updates.run("background")["state"] == "skipped"
    os.utime(updates.ROOT / "last.json", (100, 100))
    updates.launch_if_due()
    assert len(started) == 2
    updates.run("disable")
    assert updates.run("background")["state"] == "skipped" and installed == ["0.1.10"]


@pytest.mark.parametrize("tag", ["v1", "1.0.0", "v01.1.0", "v2.0.0rc1", "v1.1.1+git", "v1.2.3/../../", None])
def test_unexpected_version_is_rejected(tool, monkeypatch, tag):
    monkeypatch.setattr(updates, "_get", lambda *_: json.dumps(
        {"tag_name": tag, "draft": False, "prerelease": False}).encode())
    assert updates.run("now")["state"] == "error" and not tool[2]


@pytest.mark.parametrize("fault", ["draft", "prerelease", "missing", "mismatch", "yanked", "host",
                                   "corrupt", "offline", "no-recovery", "opt-out", "changed-pin"])
def test_refuse_unverified_or_unwanted_installations(tool, monkeypatch, fault):
    receipt, calls, installed = tool
    fetch = updates._get

    def invalid(url, *args):
        if fault == "offline" or (fault == "no-recovery" and "tags/" in url):
            raise OSError("no network")
        raw = fetch(url, *args)
        if url.endswith("/latest"):
            doc = json.loads(raw)
            if fault in ("draft", "prerelease"):
                doc[fault] = True
            if fault == "missing":
                doc["assets"].clear()
            return json.dumps(doc).encode()
        if "pypi.org" in url:
            doc = json.loads(raw)
            wheel = doc["urls"][0]
            if fault == "mismatch":
                wheel["digests"]["sha256"] = "0" * 64
            if fault == "yanked":
                wheel["yanked"] = True
            if fault == "host":
                wheel["url"] = wheel["url"].replace(".org/", ".org.example.com/")
            return json.dumps(doc).encode()
        if fault == "opt-out":
            updates.run("disable")
        if fault == "changed-pin":
            receipt.write_text('[tool]\nrequirements = []')
        return b"tampered" if fault == "corrupt" else raw

    monkeypatch.setattr(updates, "_get", invalid)
    updates.run("enable")
    assert updates.run("background")["state"] == "error" and not installed
    assert updates.run("background")["state"] == "skipped"
    assert all("example.com" not in url for url in calls)


def test_no_downgrade_and_automatic_rollback_on_failed_health_check(tool, monkeypatch):
    _, calls, installed = tool
    monkeypatch.setattr(updates, "_current", lambda: "0.2.0")
    assert updates.run("now")["state"] == "current" and len(calls) == 1 and not installed
    monkeypatch.setattr(updates, "_current", lambda: "0.1.9")
    install = updates._install

    def unhealthy(*args):
        install(*args)
        if args[-1] == "0.1.10":
            raise subprocess.CalledProcessError(1, "health")

    monkeypatch.setattr(updates, "_install", unhealthy)
    result = updates.run("now")
    assert result["state"] == "error" and "Restored" in result["reason"]
    assert installed == ["0.1.10", "0.1.9"]


def test_missing_uv_leaves_current_installation_alone(tool, tmp_path):
    updates.run("enable")
    (tmp_path / "uv").unlink()
    assert "uv is unavailable" in updates.run("background")["reason"]
    assert not tool[2]


def test_installer_uses_exact_local_wheel_and_checks_new_cli(tmp_path, monkeypatch):
    launcher = tmp_path / "bin" / "skill-learning"
    wheel = tmp_path / "verified wheel.whl"
    prefix = tmp_path / "tools" / updates.PACKAGE
    monkeypatch.setattr(updates, "_entrypoint", lambda: launcher)
    monkeypatch.setattr(updates, "PREFIX", prefix)
    monkeypatch.setenv("UV_INDEX", "ignore-this")
    monkeypatch.setenv("PYTHONPATH", "ignore-this")
    commands = []

    def record(cmd, **kw):
        assert kw["env"]["UV_TOOL_DIR"] == str(prefix.parent)
        assert kw["env"]["UV_TOOL_BIN_DIR"] == str(launcher.parent)
        assert "UV_INDEX" not in kw["env"] and "PYTHONPATH" not in kw["env"]
        assert kw["cwd"] == tmp_path and kw["check"]
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"0.1.10\n")

    monkeypatch.setattr(subprocess, "run", record)
    updates._install("uv", launcher, wheel, "0.1.10")
    upgrade, probe, check = commands
    assert upgrade[:3] == ["uv", "tool", "upgrade"]
    assert {"--no-config", "--offline", "--no-cache", "--no-python-downloads"} <= set(upgrade)
    assert upgrade[-1] == f"{updates.PACKAGE} @ {wheel.as_uri()}"
    assert probe[:3] == [sys.executable, "-I", "-c"]
    assert check == [sys.executable, "-I", "-m", "portable_skill_learning.cli", "--help"]
    with pytest.raises(ValueError, match="Installed version"):
        updates._install("uv", launcher, wheel, "0.1.11")


@pytest.mark.parametrize("pin", ['git = "https://example.org"', 'specifier = "==0.1.9"', 'path = "."'])
def test_do_not_replace_nonstandard_installations(tool, pin):
    receipt, calls, _ = tool
    receipt.write_text(receipt.read_text("utf-8").replace("{name =", "{" + pin + ", name =", 1), "utf-8")
    for action in ("enable", "now"):
        with pytest.raises(ValueError, match="manual"):
            updates.run(action)
    assert not calls


def test_daily_dry_run_evaluation_and_lock(tool, tmp_path, monkeypatch):
    updates.run("enable")
    with updates._review_lock(updates.ROOT / "update.lock"), pytest.raises(ValueError):
        updates.run("background")
    monkeypatch.setenv(EVALUATION, "1")
    updates.launch_if_due()
    with pytest.raises(ValueError, match="evaluation"):
        updates.run("now")
    assert not tool[1]
    monkeypatch.delenv(EVALUATION)
    started = []
    monkeypatch.setattr(updates, "launch_if_due", lambda: started.append(True))
    monkeypatch.setattr(cli.daily, "run_daily", lambda *args, **kwargs: {})
    store = Store(tmp_path / "state")
    cli._dispatch(cli._parser().parse_args(["daily-review", "--dry-run"]), store)
    assert not started
    cli._dispatch(cli._parser().parse_args(["daily-review"]), store)
    cli._advance(store, "fixture")
    assert len(started) == 2
