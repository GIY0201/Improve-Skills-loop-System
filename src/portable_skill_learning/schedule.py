"""Windows Task Scheduler registration for a review round or the shared daily job."""

import os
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


def schedule_daily(store, account, at, profile, pairs):
    if os.name != "nt":
        raise ValueError("Windows Task Scheduler is unavailable")
    if len(at) != 5 or at[2] != ":":
        raise ValueError("Use a local daily time in HH:MM format")
    clock = time.fromisoformat(at)
    now = datetime.now()
    start = datetime.combine(now.date(), clock)
    if start <= now:
        start += timedelta(days=1)
    name = "PortableSkillReview-Daily-All-" + digest(str(store.directory).casefold().encode())[:12]
    args = ["-m", "portable_skill_learning.cli", "--state", str(store.directory),
            "daily-review", "--profile", profile]
    for root, queue in pairs:
        args.extend(("--queue", str(Path(root).resolve()), str(Path(queue).resolve())))
    return _register(store, name, args, account, start.isoformat(timespec="seconds"), daily=True)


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
