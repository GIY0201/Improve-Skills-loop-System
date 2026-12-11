import json
import os
import sys
from pathlib import Path

import pytest

from portable_skill_learning import cli, guidance, install
from portable_skill_learning.cli import _dispatch, _parser
from portable_skill_learning.store import Store


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = tmp_path / "a project"
    home.mkdir()
    root.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    monkeypatch.setattr(install.shutil, "which", lambda _: None)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home, root.resolve(), Store(home / ".portable-skill-learning")


def write_codex_config(home, root, events, *, trust_folder=True):
    lines = []
    if trust_folder:
        lines += [f"[projects.'{os.path.normcase(str(root))}']", 'trust_level = "trusted"', ""]
    lines.append("[hooks.state]")
    hooks_file = root / ".codex" / "hooks.json"
    for event in events:
        lines += [f"[hooks.state.'{hooks_file}:{event}:0:0']", 'trusted_hash = "sha256:00"', "enabled = true", ""]
    (home / ".codex").mkdir(exist_ok=True)
    (home / ".codex" / "config.toml").write_text("\n".join(lines), encoding="utf-8")


def test_codex_approval_reads_folder_trust_and_each_hook(sandbox):
    home, root, store = sandbox
    (home / ".codex").mkdir()
    result = install.setup(store, root, ["codex"], codex_scope="project")
    [pending] = guidance.codex_approval(store, result["project"], root)
    assert pending["folder_trusted"] is False and pending["hooks_approved"] == 0
    assert pending["hooks_expected"] == 4 and not pending["approved"]

    write_codex_config(home, root, ["user_prompt_submit", "stop"])
    [partial] = guidance.codex_approval(store, result["project"], root)
    assert partial["folder_trusted"] is True and partial["hooks_approved"] == 2 and not partial["approved"]

    write_codex_config(home, root, ["user_prompt_submit", "stop", "subagent_stop", "post_tool_use"])
    [done] = guidance.codex_approval(store, result["project"], root)
    assert done["approved"] and done["hooks_approved"] == 4


def test_codex_approval_counts_hooks_after_existing_groups(sandbox):
    home, root, store = sandbox
    (home / ".codex").mkdir()
    hooks_file = root / ".codex" / "hooks.json"
    hooks_file.parent.mkdir()
    other = {"hooks": [{"type": "command", "command": "other-hook"}]}
    hooks_file.write_text(json.dumps({"hooks": {"Stop": [other]}}), encoding="utf-8")
    result = install.setup(store, root, ["codex"], codex_scope="project")
    keys = guidance.engine_hook_keys(hooks_file)
    assert any(key.endswith(":stop:1:0") for key in keys) and len(keys) == 4
    [status] = guidance.codex_approval(store, result["project"], root)
    assert status["hooks_expected"] == 4


def test_managed_profile_is_listed_separately(sandbox):
    home, root, store = sandbox
    (home / ".codex").mkdir()
    (home / ".traycer/host/harness-accounts/codex/account/sessions").mkdir(parents=True)
    result = install.setup(store, root, ["codex", "traycer"])
    approvals = guidance.codex_approval(store, result["project"], root)
    assert [item["profile"] for item in approvals] == [
        "Codex CLI and Traycer Codex (default profile)", "Traycer managed Codex profile (account)"]


def test_long_codex_home_adds_no_daemon():
    short = "C:/h"
    long = "C:/" + "x" * 120
    assert "--no-daemon" not in guidance.approval_command(short, "C:/p", windows=True)
    command = guidance.approval_command(long, "C:/it's", windows=True)
    assert command.startswith("$env:CODEX_HOME = ") and "codex --no-daemon;" in command
    assert "'C:/it''s'" in command and command.endswith("Remove-Item Env:CODEX_HOME")
    posix = guidance.approval_command("/home/u/.codex", "/work/p q", windows=False)
    assert posix == "cd '/work/p q' && CODEX_HOME=/home/u/.codex codex"


def test_setup_warns_when_the_folder_holds_several_projects(sandbox):
    _, root, store = sandbox
    (root / "one" / ".git").mkdir(parents=True)
    (root / "two").mkdir()
    (root / "two" / "pyproject.toml").write_text("", encoding="utf-8")
    args = _parser().parse_args(["setup", "--project", str(root), "--target", "codex", "--dry-run"])
    [warning] = _dispatch(args, store)["warnings"]
    assert "one, two" in warning and "each project folder" in warning
    (root / ".git").mkdir()
    assert _dispatch(args, store)["warnings"] == []


def test_setup_next_steps_and_stderr_text(sandbox, monkeypatch, capsys):
    home, root, store = sandbox
    (home / ".codex").mkdir()
    monkeypatch.setattr(sys, "argv", ["skill-learning", "--state", str(store.directory),
                                      "setup", "--project", str(root), "--target", "codex", "--codex-scope", "project"])
    cli.main()
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["codex_approval"][0]["approved"] is False
    assert "/hooks" in result["next_steps"][0] and "new chat" in result["next_steps"][-2]
    assert captured.err.startswith("Next steps:\n1. Approve the Codex hooks")
    assert result["codex_approval"][0]["command"] in captured.err

    write_codex_config(home, root, ["user_prompt_submit", "stop", "subagent_stop", "post_tool_use"])
    monkeypatch.setattr(sys, "argv", ["skill-learning", "--state", str(store.directory),
                                      "doctor", "--project", str(root)])
    cli.main()
    captured = capsys.readouterr()
    doctor = json.loads(captured.out)
    assert doctor["codex_approval"][0]["approved"] and doctor["next_steps"] == [] and captured.err == ""
