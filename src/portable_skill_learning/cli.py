"""Local registration, lifecycle intake and evidence commands."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from . import guidance, install
from .adapters import antigravity, claude, codex
from .replay import ReplayBook
from .schedule import schedule_review
from .store import Store
from .trials import TrialBook
from .worker import process

ADAPTERS = {"codex": codex, "claude": claude}
INTAKE = {**ADAPTERS, "antigravity": antigravity}


def _prompt_hint(book, event, project, prompt):
    if not isinstance(prompt, str) or codex.A2A.search(prompt) or prompt.startswith("SKILL CORRECTION "):
        return {}
    work = {"project": project, "tool": event.tool, "profile": event.profile,
            "session": event.session, "turn": event.turn}
    pins = book.pin(work, prompt)
    if not pins:
        return {}
    if event.tool == "claude" and event.surface.startswith("traycer-"):
        paths = "\n".join(f'{pin["skill"]}: {pin["path"]}' for pin in pins)
        context = ("A project-local trial is pinned for this request. If it matches, use the native Read tool "
                   "to read the whole corresponding file at the exact path below. The current user request "
                   "takes precedence.\n" + paths)
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
    commands = [
        f'skill-learning read-pin --project-id {project} --tool {event.tool} '
        f'--session {event.session} --turn {event.turn} --skill {item["skill"]}'
        for item in pins
    ]
    if os.name == "nt" and event.tool == "codex":
        def quote(argument):
            return "'" + str(argument).replace("'", "''") + "'"
        commands = [f"& {quote(sys.executable)} -m portable_skill_learning.cli --state "
                    f"{quote(book.store.directory)} {command.removeprefix('skill-learning ')}"
                    for command in commands]
    else:
        from shlex import quote
        commands = [f"{quote(Path(sys.executable).as_posix())} -m portable_skill_learning.cli --state "
                    f"{quote(book.store.directory.as_posix())} {command.removeprefix('skill-learning ')}"
                    for command in commands]
    context = ("A project-local trial version is pinned for this request. If the user's task "
               "matches it, run the listed read command before using that procedure. "
               "The current user request takes precedence.\n" + "\n".join(commands))
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}


def _hook(store, adapter):
    if os.environ.get(codex.EVALUATION):
        return {}
    try:
        limit = 8 * 1024 * 1024
        raw = sys.stdin.buffer.read(limit+1)
        if len(raw) > limit:
            return {}
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return {}
        if adapter is antigravity:
            return antigravity.capture(store, payload) or {}
        binding = adapter.locate_binding(store, payload)
        if binding is None:
            return {}
        event = adapter.from_hook(payload, binding["surface"], binding["profile"], os.environ)
        if event is None:
            return {}
        project = binding["project"]
        result = store.ingest(event, same_project=project)
        if result == "stored" and event.kind == "input":
            return _prompt_hint(TrialBook(store), event, project, payload.get("prompt"))
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass
    return {}


def _parser():
    parser = argparse.ArgumentParser(prog="skill-learning", description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(os.environ.get(
        "PORTABLE_SKILL_STATE", str(Path.home() / ".portable-skill-learning"))))
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="Detect clients, register this project and install its hooks")
    setup.add_argument("--project", type=Path, default=Path.cwd())
    setup.add_argument("--target", choices=install.TARGETS, action="append", default=[],
                       help="Connect a specific tool. Repeat for multiple tools. Default: detect installed clients.")
    setup.add_argument("--dry-run", action="store_true", help="Show the planned connections without writing")
    teardown = commands.add_parser("teardown", help="Remove hooks installed by setup and retain local evidence")
    teardown.add_argument("--project", type=Path, default=Path.cwd())
    register = commands.add_parser("register")
    register.add_argument("project_id")
    register.add_argument("root", type=Path)
    register.add_argument("--alias", action="append", type=Path, default=[])
    for name in ("bind", "doctor", "status", "work", "install-hooks", "uninstall-hooks",
                 "activate", "keep", "rollback"):
        action = commands.add_parser(name)
        action.add_argument("--project", type=Path, required=True)
        if name in ("bind", "doctor"):
            action.add_argument("--surface", required=name == "bind",
                                choices=("standalone", "standalone-app", "traycer-ambient", "traycer-managed",
                                         antigravity.ACP_SURFACE))
        if name == "bind":
            action.add_argument("--sessions", type=Path, required=True)
        if name in ("bind", "activate", "keep", "rollback"):
            action.add_argument("--profile", required=True)
        if name in ("activate", "keep", "rollback"):
            action.add_argument("--skill", required=True)
        if name in ("activate", "keep"):
            action.add_argument("--version", required=True)
        if name in ("bind", "install-hooks", "uninstall-hooks"):
            action.add_argument("--tool", choices=tuple(INTAKE), default="codex")
        if name in ("install-hooks", "uninstall-hooks"):
            action.add_argument("--settings-scope", choices=("local", "project"), default="local",
                                help="Select the Claude Code settings source")
        if name in ("activate", "keep", "rollback"):
            action.add_argument("--tool", choices=tuple(INTAKE), default="codex")
        if name == "activate":
            action.add_argument("--confirm-compatible", action="store_true")
    read = commands.add_parser("read-pin")
    for field in ("project-id", "tool", "session", "turn", "skill"):
        read.add_argument("--"+field, required=True)
    hook = commands.add_parser("hook")
    hook.add_argument("--tool", choices=tuple(INTAKE), default="codex")
    trace = commands.add_parser("import-antigravity", help="Observe input steps from a selected App, CLI, or ACP transcript")
    trace.add_argument("--project", type=Path, required=True)
    trace.add_argument("--profile", required=True)
    trace.add_argument("--transcript", type=Path, required=True)
    assess = commands.add_parser("assess", help="Record independent reader evidence for a completed review")
    assess.add_argument("--project", type=Path, required=True)
    assess.add_argument("--review", required=True)
    assess.add_argument("--evidence", type=Path, required=True)
    for name in ("review","schedule"):
        action = commands.add_parser(name)
        action.add_argument("--project",type=Path,required=True)
        action.add_argument("--profile",required=True)
        action.add_argument("--skill",required=True)
        action.add_argument("--round",required=True)
        action.add_argument("--manifest",type=Path,required=True)
        action.add_argument("--budget",type=int,default=8)
        if name == "review":
            action.add_argument("--tool", choices=tuple(ADAPTERS), default="codex")
        if name == "schedule":
            action.add_argument("--account",required=True)
            action.add_argument("--due",required=True)
    return parser


def _dispatch(args, store):
    if args.command == "hook":
        return _hook(store, INTAKE[args.tool])
    if args.command == "setup":
        result = install.setup(store, args.project, args.target, dry_run=args.dry_run)
        return result | guidance.after_setup(store, result)
    if args.command == "teardown":
        return install.teardown(store, args.project)
    if args.command == "register":
        store.register(args.project_id, args.root, args.alias)
        return {"project": args.project_id}
    book = TrialBook(store)
    if args.command == "read-pin":
        if os.environ.get(codex.EVALUATION) or store.route(Path.cwd()) != args.project_id:
            raise ValueError("Pin access belongs to the registered work project")
        return book.read_pin(args.project_id, args.tool, args.session, args.turn, args.skill)
    project = store.route(args.project)
    if project is None:
        raise ValueError("Path does not belong to exactly one registered project")
    if args.command == "bind":
        if args.tool == "antigravity" and args.surface not in antigravity.IMPORT_SURFACES:
            raise ValueError("Use the standalone CLI or App for hooks, or traycer-acp for selected transcript import")
        if args.tool != "antigravity" and args.surface in ("standalone-app", antigravity.ACP_SURFACE):
            raise ValueError("The standalone-app and traycer-acp surfaces are reserved for Antigravity")
        install.bind_surface(store, project, args.tool, args.surface, args.profile, args.sessions)
        return {"project":project, "surface":args.surface, "profile":args.profile}
    if args.command == "import-antigravity":
        if os.environ.get(codex.EVALUATION):
            raise ValueError("Antigravity import is unavailable during an evaluation")
        return antigravity.import_transcript(store, project, args.project, args.profile, args.transcript)
    if args.command == "doctor":
        result = {"project":project, "connections":store.capabilities(project, args.surface)}
        root = store.root_for(project, Path(args.project).resolve())
        return result | (guidance.for_doctor(store, project, root) if root else {})
    if args.command == "status":
        return {"project":project, "work":store.work(project), "active":book.active(project),
                "usage":book.usages(project), "connections":store.capabilities(project),
                "reviews":ReplayBook(store).reports(project)}
    if args.command == "work":
        return process(store, project)
    if args.command == "assess":
        return ReplayBook(store).assess(project, args.review, args.evidence)
    if args.command == "review":
        result = ReplayBook(store).review(project,args.profile,args.skill,args.round,args.manifest,
                                          budget=args.budget, tool=args.tool)
        bindings = [row for row in store.bindings(project) if row["tool"] == args.tool and row["profile"] == args.profile]
        if len(bindings) == 1:
            missing = {item["reason"] for item in result["missing"]}
            if not missing:
                state, evidence = "passed", f"matched replay {result['id']}"
            else:
                state = "permission" if missing == {"authorization required"} else "insufficient"
                evidence = f"review {result['id']}: " + ", ".join(sorted(missing))
            store.set_capability(project, args.tool, bindings[0]["surface"], args.profile, "compare", state, evidence)
        return result
    if args.command == "schedule":
        return {"task":schedule_review(store,project,args.project,args.profile,args.skill,args.round,
            args.manifest,args.account,args.due,args.budget)}
    if args.command in ("install-hooks", "uninstall-hooks"):
        options = {}
        if args.settings_scope == "project":
            if args.tool != "claude":
                raise ValueError("Project settings scope is selectable for Claude Code")
            options["project_settings"] = True
        adapter = INTAKE[args.tool]
        if args.command == "uninstall-hooks":
            return {"removed": adapter.uninstall_hooks(store, args.project, **options)}
        result = {"path": str(adapter.install_hooks(store, args.project, **options))}
        if args.tool != "antigravity":
            result["review"] = "/hooks"
        return result
    if args.command == "activate":
        book.activate(project, args.tool, args.profile, args.skill, args.version,
                      compatible=args.confirm_compatible)
        return {"version":args.version}
    if args.command == "keep":
        book.keep(project, args.tool, args.profile, args.skill, args.version)
        return {"version":args.version}
    if args.command == "rollback":
        version = book.rollback(project,args.tool,args.profile,args.skill)
        return {"version":version,"action":"restored" if version else "disabled"}
    raise ValueError("Unknown command")


def main():
    parser = _parser()
    args = parser.parse_args()
    try:
        result = _dispatch(args, Store(args.state))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
        print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    text = guidance.render(result) if args.command in ("setup", "doctor") else ""
    if text and sys.stderr is not None:
        sys.stderr.reconfigure(errors="replace")
        print(text, file=sys.stderr)


if __name__ == "__main__":
    main()
