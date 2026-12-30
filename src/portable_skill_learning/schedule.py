"""Opt-in scheduling of the shared daily job and one-off Windows reviews."""

import getpass
import os
import plistlib
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .store import digest

NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"


def task_name(state, project, skill, round_id):
    fingerprint = digest("\n".join((str(state), project, skill, round_id)).encode())
    return "PortableSkillReview-" + fingerprint[:24]


def task_xml(executable, arguments, working_directory, account, due, *, daily=False):
    moment = datetime.fromisoformat(due)
    if (not daily and moment.tzinfo is None) or not account or any(ord(char) < 32 for char in account):
        raise ValueError("Use a dated time with UTC offset and the intended interactive account")
    task = ET.Element("Task", {"version":"1.3","xmlns":NAMESPACE})

    def add(parent, key, value=None, **attributes):
        item = ET.SubElement(parent,key,attributes)
        item.text = value
        return item

    trigger = add(add(task, "Triggers"), "CalendarTrigger" if daily else "TimeTrigger")
    add(trigger, "StartBoundary", moment.isoformat(timespec="seconds"))
    if not daily:
        # Task Scheduler requires an end boundary for missed one-shot runs.
        add(trigger, "EndBoundary", "9999-12-31T00:00:00+00:00")
    add(trigger, "Enabled", "true")
    if daily:
        add(add(trigger, "ScheduleByDay"), "DaysInterval", "1")
    principal = add(add(task,"Principals"),"Principal",id="Reviewer")
    add(principal,"UserId",account)
    add(principal,"LogonType","InteractiveToken")
    add(principal,"RunLevel","LeastPrivilege")
    settings = add(task,"Settings")
    add(settings,"MultipleInstancesPolicy","IgnoreNew")
    add(settings,"DisallowStartIfOnBatteries","false")
    add(settings,"StopIfGoingOnBatteries","false")
    add(settings,"StartWhenAvailable","true")
    add(settings, "ExecutionTimeLimit", "PT4H" if daily else "PT30M")
    action = add(add(task,"Actions",Context="Reviewer"),"Exec")
    add(action,"Command",str(executable))
    add(action,"Arguments",subprocess.list2cmdline(arguments))
    add(action,"WorkingDirectory",str(working_directory))
    return ET.tostring(task,encoding="utf-16",xml_declaration=True)


def schedule_review(store, project_id, project, profile, skill, round_id, manifest, account, due, budget):
    if os.name != "nt":
        raise ValueError("Windows Task Scheduler is unavailable")
    name = task_name(store.directory,project_id,skill,round_id)
    args = ["-m","portable_skill_learning.cli","--state",str(store.directory),
            "review","--project",str(Path(project).resolve()),"--profile",profile,"--skill",skill,
            "--round",round_id,"--manifest",str(Path(manifest).resolve(strict=True)),"--budget",str(budget)]
    return _register(store, name, args, account, due)


def daily_time(at):
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
        raise ValueError("Use a local daily time in HH:MM format")
    return at


def daily_backend():
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "launchd"
    if sys.platform.startswith("linux") and shutil.which("systemctl"):
        return "systemd"
    return None


def _daily_name(store, backend):
    key = digest(str(store.directory).casefold().encode())[:12]
    if backend == "windows":
        return "PortableSkillReview-Daily-All-" + key
    name = "com.giy0201.improve-skills-loop-system.daily-review"
    return name if store.directory == (Path.home() / ".portable-skill-learning").resolve() else name + "-" + key


def _units(name, backend):
    if backend == "launchd":
        return [Path.home() / "Library/LaunchAgents" / (name + ".plist")]
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not config.is_absolute():
        raise ValueError("Daily scheduling needs an absolute config directory")
    return [config / "systemd/user" / (name + ext) for ext in (".service", ".timer")]


def daily_exists(store):
    backend = daily_backend()
    if not backend:
        return False
    name = _daily_name(store, backend)
    if backend == "windows":
        query = subprocess.run(["schtasks.exe", "/Query", "/TN", name], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return query.returncode == 0
    return any(os.path.lexists(path) for path in _units(name, backend))


def _systemd_value(value):
    if any(ord(c) < 32 for c in value):
        raise ValueError("Unsupported control character in scheduler path")
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


def _register_user_job(store, backend, name, clock, args):
    paths = _units(name, backend)
    command = [sys.executable, "-P", *args]
    # Launch agents usually lack the interactive shell's client search path.
    search = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
              "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    for tool in ("codex", "claude"):
        executable = shutil.which(tool)
        if executable and Path(executable).is_absolute():
            search.insert(0, str(Path(executable).parent))
    env_path = os.pathsep.join(dict.fromkeys(search))
    if backend == "launchd":
        data = [plistlib.dumps({
            "Label": name, "ProgramArguments": command, "WorkingDirectory": str(store.directory),
            "EnvironmentVariables": {"PATH": env_path},
            "StartCalendarInterval": {"Hour": clock.hour, "Minute": clock.minute},
        })]
        calls = [["/bin/launchctl", "bootstrap", f"gui/{os.getuid()}", str(paths[0])]]
    else:
        line = " ".join(_systemd_value(arg).replace("$", "$$") for arg in command)
        service = (f"[Service]\nType=oneshot\nWorkingDirectory={_systemd_value(str(store.directory))}\n"
                   f"Environment={_systemd_value('PATH=' + env_path)}\nExecStart={line}\n")
        timer = (f"[Timer]\nOnCalendar=*-*-* {clock:%H:%M}:00\n"
                 "[Install]\nWantedBy=timers.target\n")
        data = [service.encode(), timer.encode()]
        calls = [["systemctl", "--user", "daemon-reload"],
                 ["systemctl", "--user", "enable", "--now", paths[1].name]]
    store.directory.mkdir(parents=True, exist_ok=True)
    written = []
    try:
        for path, payload in zip(paths, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                written.append((path, os.fstat(stream.fileno())))
                stream.write(payload)
        for call in calls:
            result = subprocess.run(call, stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
            if result.returncode:
                raise ValueError(f"Could not register {name} with {backend}. Check the logged-in user session.")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        for path, info in written:
            if os.path.lexists(path) and os.path.samestat(path.lstat(), info):
                path.unlink()
        raise
    return name


def schedule_daily(store, account, at, profile, pairs):
    backend = daily_backend()
    if not backend:
        raise ValueError("No supported user scheduler. Schedule skill-learning daily-review manually.")
    daily_time(at)
    if daily_exists(store):
        raise ValueError("An existing daily review task was left unchanged")
    clock = time.fromisoformat(at)
    name = _daily_name(store, backend)
    args = ["-m", "portable_skill_learning.cli", "--state", str(store.directory),
            "daily-review", "--profile", profile]
    for root, queue in pairs:
        args.extend(("--queue", str(Path(root).resolve()), str(Path(queue).resolve())))
    if backend != "windows":
        return _register_user_job(store, backend, name, clock, args)
    if not account:
        account = getpass.getuser()
        if os.environ.get("USERDOMAIN"):
            account = os.environ["USERDOMAIN"] + "\\" + account
    now = datetime.now()
    start = datetime.combine(now.date(), clock)
    if start <= now:
        start += timedelta(days=1)
    return _register(store, name, args, account, start.isoformat(timespec="seconds"), daily=True)


def _skip_path(store):
    return store.directory / "daily-reviews" / "setup-skipped"


def offer_daily(store):
    return bool(daily_backend()) and not _skip_path(store).exists() and not daily_exists(store)


def setup_daily(store, *, at=None, skip=False, dry_run=False):
    """Keep prompts out of JSON stdout and never treat a default as consent."""
    if dry_run:
        return {"state": "preview", "at": at}
    if not daily_backend():
        if at:
            raise ValueError("No supported user scheduler. Schedule skill-learning daily-review manually.")
        return {"state": "unsupported"}
    if daily_exists(store):
        return {"state": "existing"}
    marker = _skip_path(store)
    if not at and not skip:
        if marker.exists():
            return {"state": "skipped"}
        if not (sys.stdin and sys.stdin.isatty() and sys.stderr and sys.stderr.isatty()):
            return {"state": "not-requested", "option": "--daily-at HH:MM"}
        while True:
            print("연결된 모든 프로젝트의 스킬을 매일 몇 시에 검토할까요? 모델 사용료가 발생할 수 있습니다. "
                  "현지 시각 HH:MM 입력, Enter로 건너뛰기 > ", end="", file=sys.stderr, flush=True)
            try:
                line = sys.stdin.readline()
            except (EOFError, KeyboardInterrupt):
                line = ""
            if not line:
                return {"state": "not-requested"}
            at = line.strip()
            if not at:
                skip = True
                break
            try:
                daily_time(at)
                break
            except ValueError:
                print("00:00부터 23:59까지 입력하세요.", file=sys.stderr)
    if skip:
        marker.parent.mkdir(parents=True, exist_ok=True)
        if not marker.exists():
            marker.touch(exist_ok=False)
        return {"state": "skipped"}
    name = schedule_daily(store, None, at, "traycer-ambient", [])
    return {"state": "scheduled", "at": at, "task": name}


def _register(store, name, args, account, due, *, daily=False):
    executable = Path(sys.executable).with_name("pythonw.exe")
    if not executable.is_file():
        raise ValueError("The installed Windows interpreter lacks pythonw.exe")
    config = task_xml(executable, args, store.directory, account, due, daily=daily)
    store.directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="portable-skill-schedule-") as folder:
        xml = Path(folder) / "review.xml"
        xml.write_bytes(config)
        outcome = subprocess.run(["schtasks.exe", "/Create", "/TN", name, "/XML", str(xml)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if outcome.returncode:
        reason = (outcome.stderr or outcome.stdout).strip()
        raise ValueError(f"Windows rejected task registration for {name}: {reason}")
    return name
