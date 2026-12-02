"""One-shot Windows Task Scheduler registration for a fixed review round."""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .store import digest

NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"


def task_name(state, project, skill, round_id):
    fingerprint = digest("\n".join((str(state), project, skill, round_id)).encode())
    return "PortableSkillReview-" + fingerprint[:24]


def task_xml(executable, arguments, working_directory, account, due):
    moment = datetime.fromisoformat(due)
    if moment.tzinfo is None or not account or any(ord(char)<32 for char in account):
        raise ValueError("Use a dated time with UTC offset and the intended interactive account")
    task = ET.Element("Task", {"version":"1.3","xmlns":NAMESPACE})

    def add(parent, key, value=None, **attributes):
        item = ET.SubElement(parent,key,attributes)
        item.text = value
        return item

    trigger = add(add(task,"Triggers"),"TimeTrigger")
    add(trigger,"StartBoundary",moment.isoformat(timespec="seconds"))
    # Task Scheduler requires an end boundary for missed one-shot runs.
    add(trigger,"EndBoundary","9999-12-31T00:00:00+00:00")
    add(trigger,"Enabled","true")
    principal = add(add(task,"Principals"),"Principal",id="Reviewer")
    add(principal,"UserId",account)
    add(principal,"LogonType","InteractiveToken")
    add(principal,"RunLevel","LeastPrivilege")
    settings = add(task,"Settings")
    add(settings,"MultipleInstancesPolicy","IgnoreNew")
    add(settings,"DisallowStartIfOnBatteries","false")
    add(settings,"StopIfGoingOnBatteries","false")
    add(settings,"StartWhenAvailable","true")
    add(settings,"ExecutionTimeLimit","PT30M")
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
    executable = Path(sys.executable).with_name("pythonw.exe")
    if not executable.is_file():
        raise ValueError("The installed Windows interpreter lacks pythonw.exe")
    config = task_xml(executable,args,store.directory,account,due)
    with TemporaryDirectory(prefix="portable-skill-schedule-") as folder:
        xml = Path(folder)/"review.xml"
        xml.write_bytes(config)
        outcome = subprocess.run(["schtasks.exe","/Create","/TN",name,"/XML",str(xml)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=25)
    if outcome.returncode:
        raise ValueError("Windows rejected task registration or the round already exists")
    return name
