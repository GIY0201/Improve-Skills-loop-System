"""Local registration, lifecycle intake and evidence commands."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from . import daily, guidance, install, onboarding, optimizer
from .adapters import antigravity, claude, codex
from .reflection import TICKET, ReflectionBook, annotate, launch_settlement
from .replay import ReplayBook, run_review
from .schedule import daily_time, schedule_daily, schedule_review, setup_daily
from .store import Store, identifier
from .trials import TrialBook
from .worker import process, settle_reflections

ADAPTERS = {"codex": codex, "claude": claude}
INTAKE = {**ADAPTERS, "antigravity": antigravity}


def _advance(store, project):
    from .updates import launch_if_due

    launch_if_due()
    try:
        store.drain(limit=12)
        settle_reflections(store, project, limit=4, inline=True)
    except (OSError, ValueError, sqlite3.Error):
        # A delayed review should never prevent a prompt from using an existing version.
        pass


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


def _hook(store, adapter, *, codex_user=False):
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
            return antigravity.capture(store, payload, before_pin=lambda project: _advance(store, project)) or {}
        binding = adapter.locate_binding(store, payload)
        if binding is None:
            return {}
        project = binding["project"]
        if codex_user and not store.codex_user_allowed(
            project, payload["cwd"], binding["surface"], binding["profile"]
        ):
            return {}
        event = adapter.from_hook(payload, binding["surface"], binding["profile"], os.environ)
        if event is None:
            return {}
        if event.kind == "input" and isinstance(payload.get("prompt"), str) and codex.SHELL_NOTICE.match(payload["prompt"]):
            return {}
        event = annotate(event, payload.get("prompt" if event.kind == "input" else "tool_use_id"))
        result = store.ingest(event, same_project=project, codex_user=codex_user,
                              deduplicate=adapter is codex)
        if result == "stored" and event.kind == "input":
            _advance(store, project)
            return _prompt_hint(TrialBook(store), event, project, payload.get("prompt"))
        if result == "stored" and event.kind == "stop" and (adapter is codex or event.detail_hash):
            if event.active:
                book = ReflectionBook(store)
                book.finish_without_proposal(project, event)
                return {}
            reason = ReflectionBook(store).request(project, event)
            if reason:
                return {"decision": "block", "reason": reason}
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass
    return {}


def _learn(args, store):
    if os.environ.get(codex.EVALUATION) or not TICKET.fullmatch(args.ticket):
        raise ValueError("A live project reflection ticket is required")
    book = ReflectionBook(store)
    if args.read:
        return book.read(args.ticket, Path.cwd(), args.read)
    if args.settle:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                if not book.pending(ticket=args.ticket, limit=1):
                    break
                saved = settle_reflections(store, ticket=args.ticket, limit=1)
                if saved:
                    return {"version": saved[0]}
            except sqlite3.OperationalError:
                pass
            time.sleep(0.5)
        return {}
    skill, base, basis, procedure, verification, evidence = args.proposal
    draft = {"skill": skill, "base": None if base == "new" else base, "basis": basis,
             "procedure": procedure, "verification": verification, "evidence": evidence,
             "triggers": args.trigger}
    book.stage(args.ticket, Path.cwd(), draft)
    launch_settlement(store, args.ticket)
    return {"state": "staged"}


def _parser():
    parser = argparse.ArgumentParser(prog="skill-learning", description=__doc__)
    parser.add_argument("--state", type=Path, default=Path(os.environ.get(
        "PORTABLE_SKILL_STATE", str(Path.home() / ".portable-skill-learning"))))
    commands = parser.add_subparsers(dest="command", required=True)
    update = commands.add_parser("update", help="Check GitHub releases or manage automatic uv tool updates")
    actions = update.add_mutually_exclusive_group()
    for name, description in (
            ("status", "Show local settings and the last result (default)"),
            ("check", "Check for a newer stable release without installing"),
            ("now", "Verify and install a newer release once"),
            ("enable", "Check daily on connected use and install verified releases"),
            ("disable", "Stop automatic updates")):
        actions.add_argument("--" + name, action="store_const", dest="action", const=name, help=description)
    update.set_defaults(action="status")
    setup = commands.add_parser("setup", help="Detect clients, register this project and install its hooks")
    setup.add_argument("--project", type=Path, default=Path.cwd())
    setup.add_argument("--target", choices=install.TARGETS, action="append", default=[],
                       help="Connect a specific tool. Repeat for multiple tools. Default: detect installed clients.")
    setup.add_argument("--codex-scope", choices=("user", "project"), default="user",
                       help="Reuse Codex user hooks, or install the project-local compatibility hooks")
    setup.add_argument("--dry-run", action="store_true", help="Show the planned connections without writing")
    review_time = setup.add_mutually_exclusive_group()
    review_time.add_argument("--daily-at", type=daily_time, metavar="HH:MM",
                             help="Opt into daily reviews of all connected projects at this local time. Model fees may apply.")
    review_time.add_argument("--skip-daily", action="store_true",
                             help="Skip shared daily scheduling and do not ask again")
    cleanup = commands.add_parser("codex-user-uninstall", help="Remove unused skill-learning user hooks")
    cleanup.add_argument("--target", choices=("codex", "traycer"), action="append", default=[])
    startup = commands.add_parser("onboarding-install", help="Ask about skill learning in unconnected folders")
    startup.add_argument("--target", choices=onboarding.TARGETS, action="append", default=[])
    startup.add_argument("--dry-run", action="store_true")
    startup.add_argument("--remove", action="store_true", help="Remove this engine's startup check")
    exclusion = commands.add_parser("onboarding-exclude", help="Skip the connection question for this folder")
    exclusion.add_argument("--project", type=Path, default=Path.cwd())
    exclusion.add_argument("--include", action="store_true", help="Restore the question for this folder")
    startup_hook = commands.add_parser("onboarding-hook")
    startup_hook.add_argument("--tool", choices=onboarding.TOOLS, required=True)
    optimize = commands.add_parser("optimize", help="Generate, grade and improve one active skill trial")
    optimize.add_argument("--project", type=Path, default=Path.cwd())
    optimize.add_argument("--tool", choices=tuple(ADAPTERS), help="Reviewer (default: codex)")
    optimize.add_argument("--profile", help="Reviewer profile (default: standalone)")
    optimize.add_argument("--skill", help="Limit optimization to this skill")
    optimize.add_argument("--model", help="Model ID. Omit to use the project's saved optimizer settings.")
    optimize.add_argument("--effort", help="Reasoning effort (default: medium)")
    optimize.add_argument("--round", help="Use a new ID to reevaluate an inconclusive trial")
    optimize.add_argument("--budget", type=int,
                          help="Maximum model calls per invocation (1-33). Resume with the same round.")
    mode = optimize.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview a trial without model calls or changes")
    mode.add_argument("--enable", action="store_true", help="Save these options for daily-review without running")
    mode.add_argument("--disable", action="store_true", help="Stop automatic optimization for this project")
    for name, description in (
        ("daily-review", "Check or run prepared reviews across connected projects"),
        ("daily-install", "Register a shared daily evaluation task for this user"),
    ):
        action = commands.add_parser(name, help=description)
        action.add_argument("--profile", default="traycer-ambient", help="Prefer this profile when a pack omits it")
        action.add_argument("--queue", nargs=2, action="append", type=Path, default=[],
                            metavar=("PROJECT", "DIRECTORY"), help="Use an existing queue for a project")
        if name == "daily-review":
            action.add_argument("--dry-run", action="store_true", help="Report readiness without running models")
        else:
            action.add_argument("--account", help="Interactive Windows account (default: current user)")
            action.add_argument("--at", type=daily_time, default="05:00", help="Local time in HH:MM format")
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
    hook.add_argument("--scope", choices=("project", "user"), default="project", help=argparse.SUPPRESS)
    learn = commands.add_parser("learn", help="Read or stage a lesson in an issued reflection")
    learn.add_argument("ticket")
    mode = learn.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read", metavar="SKILL")
    mode.add_argument("--proposal", nargs=6, metavar=("SKILL", "BASE", "BASIS", "PROCEDURE", "CHECK", "EXCERPT"))
    mode.add_argument("--settle", action="store_true", help=argparse.SUPPRESS)
    learn.add_argument("--trigger", action="append", default=[])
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
    if args.command == "update":
        from .updates import run
        return run(args.action)
    if args.command == "hook":
        if args.scope == "user" and args.tool != "codex":
            raise ValueError("User learning hooks are supported for Codex only")
        return _hook(store, INTAKE[args.tool], codex_user=args.scope == "user")
    if args.command == "onboarding-hook":
        try:
            raw = sys.stdin.buffer.read(65537)
            return onboarding.hint(store, args.tool, json.loads(raw)) if len(raw) <= 65536 else {}
        except (OSError, ValueError):
            return {}
    if args.command == "codex-user-uninstall":
        return install.uninstall_codex_user(store, args.target)
    if args.command == "onboarding-install":
        return onboarding.configure(store, args.target, dry_run=args.dry_run, remove=args.remove)
    if args.command == "onboarding-exclude":
        return onboarding.set_exclusion(store, args.project, include=args.include)
    if args.command == "daily-review":
        result = daily.run_daily(store, args.profile, args.queue, dry_run=args.dry_run)
        if not args.dry_run:
            from .updates import launch_if_due
            launch_if_due()
        return result
    if args.command == "daily-install":
        if not identifier(args.profile):
            raise ValueError("Invalid preferred profile")
        daily.queues(store, args.queue)
        return {"task": schedule_daily(store, args.account, args.at, args.profile, args.queue)}
    if args.command == "learn":
        return _learn(args, store)
    if args.command == "setup":
        result = install.setup(store, args.project, args.target, dry_run=args.dry_run, codex_scope=args.codex_scope)
        try:
            result["daily_review"] = setup_daily(store, at=args.daily_at, skip=args.skip_daily, dry_run=args.dry_run)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            result["daily_review"] = {"state": "error", "error": str(error)}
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
    if args.command == "optimize":
        if args.disable:
            return optimizer.configure(store, project, None)
        config = {"tool": "codex", "profile": "standalone", "skill": None, "model": None,
                  "effort": "medium", "round": "auto", "budget": optimizer.MAX_CALLS}
        if args.model is None:
            config.update(optimizer.settings(store, project) or {})
            if not config["model"]:
                raise ValueError("Specify --model to start optimization for this project")
        config.update({key: getattr(args, key) for key in config if getattr(args, key) is not None})
        if args.enable:
            return optimizer.configure(store, project, config)
        return optimizer.run(store, project, config, dry_run=args.dry_run)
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
                "reflections":ReflectionBook(store).status(project),
                "optimization_config": optimizer.settings(store, project),
                "optimizations": optimizer.history(store, project),
                "shared":[{key: row[key] for key in ("skill", "id")} for row in book.catalogue(project)],
                "reviews":ReplayBook(store).reports(project)}
    if args.command == "work":
        return process(store, project)
    if args.command == "assess":
        return ReplayBook(store).assess(project, args.review, args.evidence)
    if args.command == "review":
        return run_review(store, project, args.profile, args.skill, args.round, args.manifest,
                          budget=args.budget, tool=args.tool)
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
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
        print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
    if args.command in ("daily-review", "optimize", "update") and result.get("state") == "error":
        raise SystemExit(1)
    text = guidance.render(result) if args.command in ("setup", "doctor") else ""
    if text and sys.stderr is not None:
        sys.stderr.reconfigure(errors="replace")
        print(text, file=sys.stderr)
    if args.command == "setup" and result["daily_review"]["state"] == "error":
        parser.exit(1, f"Project connected. Check the daily schedule: {result['daily_review']['error']}\n")


if __name__ == "__main__":
    main()
