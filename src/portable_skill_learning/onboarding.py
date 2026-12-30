"""Opt-in discovery at interactive client startup."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from shlex import quote

from . import guidance, install, schedule
from .adapters import codex
from .store import configured_path, normalized

TOOLS = {"codex": "hooks.json", "claude": "settings.json"}
TARGETS = (*TOOLS, "traycer")
EXCLUSIONS = "CREATE TABLE IF NOT EXISTS onboarding_exclusion (root TEXT PRIMARY KEY)"


def _command(tool, arguments):
    if os.name == "nt" and tool == "codex":
        values = " ".join("'" + str(item).replace("'", "''") + "'" for item in arguments)
        return f"& {values}"
    return " ".join(quote(str(item)) for item in arguments)


def _cli(store, tool, *arguments):
    executable = Path(sys.executable).as_posix() if tool == "claude" else sys.executable
    return _command(tool, [executable, "-m", install.COMMAND_MODULE,
                                  "--state", store.directory.as_posix(), *arguments])


def configure(store, targets, *, dry_run=False, remove=False):
    bindings, _ = install.discover(targets)
    paths = {(row.tool, Path(configured_path(Path(row.sessions).parent / TOOLS[row.tool])))
             for row in bindings if row.tool in TOOLS}
    if not paths:
        raise ValueError("No Codex or Claude Code profile found")
    with (nullcontext() if dry_run else install._lock(store)):
        changes = []
        for tool, path in sorted(paths):
            if path.is_symlink() or path.parent.resolve() != path.parent:
                raise ValueError(f"Onboarding settings must be a regular profile file: {path}")
            raw = install._read(path)
            document = install._parse(raw)
            group = {"matcher": "startup|resume", "hooks": [{
                "type": "command", "command": _cli(store, tool, "onboarding-hook", "--tool", tool),
                "timeout": 5,
            }]}
            hooks = document.setdefault("hooks", {})
            if not isinstance(hooks, dict):
                raise ValueError(f"Expected a hooks object in {path}")
            entries = hooks.setdefault("SessionStart", [])
            if not isinstance(entries, list):
                raise ValueError(f"Expected a SessionStart hook list in {path}")
            owners = [item for item in entries if isinstance(item, dict)
                      and isinstance(item.get("hooks"), list)
                      and any(isinstance(hook, dict) and install.COMMAND_MODULE in str(hook.get("command", ""))
                              and " onboarding-hook " in str(hook.get("command", "")).replace(
                                  "'onboarding-hook'", "onboarding-hook")
                              for hook in item["hooks"])]
            if owners and owners != [group]:
                raise ValueError(f"Review an existing onboarding hook before changing {path}")
            if remove and owners:
                entries.remove(group)
            elif not remove and not owners:
                entries.append(group)
            else:
                continue
            if any(previous[0] == path for previous in changes):
                raise ValueError(f"Profiles share an onboarding settings file: {path}")
            changes.append((path, raw, install._serialize(document)))
        if not dry_run:
            install._write_changes(changes)
    return {"dry_run": dry_run, "managed": [str(path) for _, path in sorted(paths)],
            "changed": [str(path) for path, _, _ in changes],
            "codex_review": "/hooks" if not remove and any(tool == "codex" for tool, _ in paths) else None}


def _root(store, cwd):
    cwd = Path(cwd).resolve(strict=True)
    if store.database.is_file():
        project = store.route(cwd)
        if project:
            return install._project_root(store, store.root_for(project, cwd)), project
        if not store.outside_all_projects(cwd):
            raise ValueError("Ambiguous project folder")
    root = next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), cwd)
    root = install._project_root(store, root)
    if guidance.nested_projects(root):
        raise ValueError("Choose an individual project folder")
    install._project_id(store, root)
    return root, None


def set_exclusion(store, cwd, *, include=False):
    root, _ = _root(store, cwd)
    if not store.database.is_file():
        store.initialize()
    with store.connection(write=True) as db:
        db.execute(EXCLUSIONS)
        if include:
            db.execute("DELETE FROM onboarding_exclusion WHERE root=?", (normalized(root),))
        else:
            db.execute("INSERT OR IGNORE INTO onboarding_exclusion VALUES (?)", (normalized(root),))
    return {"root": str(root), "excluded": not include}


def hint(store, tool, payload):
    if os.environ.get(codex.EVALUATION) or not isinstance(payload, dict):
        return {}
    cwd = payload.get("cwd")
    if (payload.get("hook_event_name") != "SessionStart" or payload.get("source") not in ("startup", "resume")
            or not isinstance(cwd, str) or not Path(cwd).is_absolute()):
        return {}
    try:
        root, project = _root(store, cwd)
        if store.database.is_file():
            with store.connection() as db:
                table = db.execute("SELECT 1 FROM sqlite_master WHERE name='onboarding_exclusion'").fetchone()
                if table and db.execute("SELECT 1 FROM onboarding_exclusion WHERE root=?",
                                        (normalized(root),)).fetchone():
                    return {}
            if project:
                binding = codex.locate_binding(store, payload, os.environ) if tool == "codex" else None
                if (tool != "codex" or binding is not None) and tool in install.connected_tools(
                    store, root, project, codex_binding=binding
                ):
                    return {}
        project_path = root.as_posix() if tool == "claude" else str(root)
        setup = _cli(store, tool, "setup", "--project", project_path)
        exclude = _cli(store, tool, "onboarding-exclude", "--project", project_path)
        try:
            offer = schedule.offer_daily(store)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            offer = False
        timing = (
            "With Connect, also ask what local time (HH:MM) to review skills daily across all connected "
            "projects, or skip. Explain that model charges may apply. Append --daily-at HH:MM to setup "
            "only for an explicitly chosen valid time (00:00 through 23:59). Append --skip-daily for an "
            "explicit refusal. Without a time do not schedule anything. "
        ) if offer else ""
        context = (
            "The skill learning setup check found no connector for this client in the current project. "
            "In the first user-facing reply, before beginning the requested work, ask whether to connect "
            "this folder. Use the user's language and explain that future project AI conversations can "
            "be used to create trial skills. Offer Connect, Skip this session, or Exclude this folder. "
            "If the user already gave an explicit choice, honor it. Only after the user explicitly chooses "
            "Connect, run the setup command below and report any hook trust or restart steps it prints. "
            "Only after the user explicitly chooses Exclude, run the exclusion command. On Skip or after "
            "the selected action, continue the original work without asking again this session. "
            f"{timing}"
            "The following commands are JSON strings. Decode the selected string before running it. "
            f"Setup command: {json.dumps(setup, ensure_ascii=False)}. "
            f"Exclusion command: {json.dumps(exclude, ensure_ascii=False)}."
        )
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}
    except (OSError, ValueError, KeyError, sqlite3.Error):
        return {}
