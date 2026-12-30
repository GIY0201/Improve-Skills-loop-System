"""Exercise setup and job creation with private configuration and no real scheduler."""

import io
from pathlib import Path
import plistlib
import sys
from types import SimpleNamespace

import pytest

from portable_skill_learning import cli, onboarding, schedule
from portable_skill_learning.store import Store


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setattr(schedule, "daily_backend", lambda: "launchd")
    monkeypatch.setattr(schedule.os, "getuid", lambda: 502, raising=False)
    calls = []

    def capture(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(schedule.subprocess, "run", capture)
    store = Store(tmp_path / ".portable-skill-learning")
    root = tmp_path / "Project folder"
    root.mkdir()
    (root / ".git").mkdir()
    return store, root, calls


def setup(store, root, *options):
    args = cli._parser().parse_args(["setup", "--target", "codex", "--project", str(root), *options])
    return cli._dispatch(args, store)["daily_review"]


def test_first_setup_prompts_validates_and_keeps_the_one_shared_task(isolated, monkeypatch):
    store, root, calls = isolated
    err = Terminal()
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdin", Terminal("24:00\n7:10\n07:10\n"))
    result = setup(store, root)
    assert result["state"] == "scheduled" and result["at"] == "07:10"
    assert "HH:MM" in err.getvalue() and "사용료" in err.getvalue() and "23:59" in err.getvalue()
    task, = calls
    assert task[:3] == ["/bin/launchctl", "bootstrap", "gui/502"]
    path = Path(task[3])
    before = path.read_bytes()
    job = plistlib.loads(before)
    assert job["StartCalendarInterval"] == {"Hour": 7, "Minute": 10}
    assert "RunAtLoad" not in job
    assert job["ProgramArguments"] == [sys.executable, "-P", "-m", "portable_skill_learning.cli",
                                       "--state", str(store.directory), "daily-review", "--profile", "traycer-ambient"]
    other = root.parent / "other"
    other.mkdir()
    err.seek(0)
    err.truncate()
    assert setup(store, other)["state"] == "existing"
    assert setup(store, root, "--daily-at", "10:00")["state"] == "existing"
    assert not err.getvalue() and path.read_bytes() == before and len(calls) == 1


def test_enter_declines_once_then_explicit_midnight_opt_in(isolated, monkeypatch):
    store, root, calls = isolated
    monkeypatch.setattr(sys, "stderr", Terminal())
    answers = Terminal("\n07:15\n")
    monkeypatch.setattr(sys, "stdin", answers)
    assert setup(store, root)["state"] == setup(store, root)["state"] == "skipped"
    assert not calls and answers.read() == "07:15\n"
    assert setup(store, root, "--daily-at", "00:00")["state"] == "scheduled"
    assert len(calls) == 1


def test_preview_noninteractive_and_eof_do_not_register(isolated, monkeypatch):
    store, root, calls = isolated
    monkeypatch.setattr(sys, "stderr", Terminal())
    monkeypatch.setattr(sys, "stdin", io.StringIO("07:10\n"))
    assert setup(store, root, "--dry-run", "--daily-at", "07:10")["state"] == "preview"
    assert not store.directory.exists()
    assert setup(store, root)["state"] == "not-requested"
    assert sys.stdin.tell() == 0 and not calls
    monkeypatch.setattr(sys, "stdin", Terminal())
    assert setup(store, root)["state"] == "not-requested"
    assert schedule.offer_daily(store) and not calls
    assert setup(store, root, "--skip-daily")["state"] == "skipped"
    assert not schedule.offer_daily(store) and not calls


@pytest.mark.parametrize("args", [["--daily-at", "5:00"], ["--daily-at", "24:01"], ["--daily-at", "12:60"],
                                   ["--daily-at", "10:00", "--skip-daily"], ["--daily-at", "０７:００"]])
def test_invalid_options_rejected_before_install(isolated, args):
    store, root, calls = isolated
    with pytest.raises(SystemExit):
        setup(store, root, *args)
    assert not store.directory.exists() and not calls


def test_registration_failure_preserves_setup_and_can_retry(isolated, monkeypatch):
    store, root, calls = isolated
    with monkeypatch.context() as m:
        m.setattr(schedule.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=1))
        assert setup(store, root, "--daily-at", "08:00")["state"] == "error"
    assert store.route(root) and not schedule.daily_exists(store)
    assert setup(store, root, "--daily-at", "08:00")["state"] == "scheduled"
    assert len(calls) == 1


@pytest.mark.parametrize("tool", ["codex", "claude"])
def test_onboarding_asks_for_opt_in_not_a_default(isolated, tool):
    store, root, calls = isolated
    event = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(root)}
    def hint():
        return onboarding.hint(store, tool, event)["hookSpecificOutput"]["additionalContext"]
    assert "--daily-at" in hint() and "model charges" in hint() and "--skip-daily" in hint()
    assert not calls and not store.directory.exists()
    schedule.setup_daily(store, skip=True)
    assert "--daily-at" not in hint()


def test_windows_honors_interactive_user_and_never_forces_existing_tasks(isolated, monkeypatch):
    store, root, _ = isolated
    recorded = []
    monkeypatch.setattr(schedule, "daily_backend", lambda: "windows")
    monkeypatch.setattr(schedule.getpass, "getuser", lambda: "tester")
    monkeypatch.setenv("USERDOMAIN", "domain")
    monkeypatch.setattr(schedule, "_register", lambda *args, **kw: recorded.append(args) or args[1])
    assert schedule.setup_daily(store, at="05:00")["state"] == "existing"
    assert not recorded
    monkeypatch.setattr(schedule.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    assert schedule.setup_daily(store, at="23:59")["state"] == "scheduled"
    assert recorded[0][3] == "domain\\tester" and recorded[0][4].endswith("T23:59:00")
    assert "daily-review" in recorded[0][2]


def test_systemd_user_timer_uses_local_time_and_does_not_run_the_service(isolated, monkeypatch):
    store, root, calls = isolated
    store = Store(root / "space 50% $path")
    monkeypatch.setattr(schedule, "daily_backend", lambda: "systemd")
    job = schedule.setup_daily(store, at="08:03")
    service, timer = schedule._units(job["task"], "systemd")
    assert "08:03:00" in timer.read_text()
    assert '50%% $$path"' in service.read_text() and '"daily-review"' in service.read_text()
    assert calls == [["systemctl", "--user", "daemon-reload"],
                     ["systemctl", "--user", "enable", "--now", timer.name]]
    assert schedule.setup_daily(store, at="06:00")["state"] == "existing"
