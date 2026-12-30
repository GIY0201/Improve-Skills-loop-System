"""Select prepared skill comparisons from every connected local project."""

import json
import os
import shutil
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from . import install, optimizer
from .adapters.codex import EVALUATION
from .replay import ReplayBook, _manifest, _review_lock, run_review
from .store import atomic_write, digest, identifier, normalized
from .trials import IN_TRIAL
from .worker import reconcile_usage

REVIEWERS = ("codex", "claude")


def _projects(store):
    if not store.database.is_file():
        return {}
    with store.connection() as db:
        grouped = defaultdict(list)
        for row in db.execute("SELECT project,path FROM root ORDER BY project,path"):
            grouped[row["project"]].append(Path(row["path"]))
    return dict(grouped)


def queues(store, pairs):
    result = {}
    for root, queue in pairs:
        project = store.route(root) if store.database.is_file() else None
        if not project or store.root_for(project, Path(root).resolve()) != Path(normalized(root)):
            raise ValueError(f"Queue mapping needs an exact registered project root: {root}")
        if project in result:
            raise ValueError(f"Duplicate queue mapping for {root}")
        result[project] = Path(queue).resolve()
    return result


def _reviewers(store, project, tools, preferred):
    homes = defaultdict(set)
    for row in store.bindings(project):
        if row["tool"] in tools and row["tool"] in REVIEWERS:
            homes[row["tool"], row["profile"]].add(Path(row["sessions"]).parent)
    profiles = (key for key, directories in homes.items() if len(directories) == 1)
    return sorted(profiles, key=lambda key: (key[1] != preferred, key[1] != "standalone", key))


def _candidates(queue, trials, reviews, profiles):
    choices, invalid = [], 0
    manifests = sorted(queue.glob("*.json"))
    for path in manifests:
        if not identifier(path.stem) or path.is_symlink() or path.resolve().parent != queue:
            invalid += 1
            continue
        if not any(skill == path.stem for _, _, skill in trials):
            continue
        try:
            _, content, case = _manifest(path)
            tool = case.get("tool", "codex")
            requested_profile = case.get("profile")
            if tool not in REVIEWERS or (requested_profile is not None and not identifier(requested_profile)):
                raise ValueError("Invalid review tool or profile")
        except (OSError, ValueError):
            invalid += 1
            continue
        for candidate_tool, profile in profiles:
            if candidate_tool != tool or (requested_profile is not None and requested_profile != profile):
                continue
            if trials.get((tool, profile, path.stem)) != case.get("trial"):
                continue
            # Keep round IDs created by the previous Codex-only daily runner.
            prefix = profile if tool == "codex" else f"{tool}\n{profile}"
            round_id = "daily-" + digest(prefix.encode() + b"\n" + content)[:24]
            previous = reviews.get((path.stem, round_id))
            if previous in (None, "partial"):
                choices.append((previous is not None, path, round_id, tool, profile, digest(content)))
            break
    return sorted(choices), len(manifests), invalid


def _project_result(store, book, project, root, tools, queue, preferred, available, dry_run):
    profiles = _reviewers(store, project, tools, preferred)
    relevant = set(profiles)
    trials = {(row["tool"], row["profile"], row["skill"]): row["current"]
              for row in book.trials.active(project)
              if (row["tool"], row["profile"]) in relevant and row["state"] in IN_TRIAL}
    reviews = {(row["skill"], row["round"]): row["state"] for row in book.reports(project)}
    choices, manifests, invalid = _candidates(queue, trials, reviews, profiles)
    runnable = [option for option in choices if option[3] in available]
    result = {"project": project, "root": str(root), "queue": str(queue), "state": "waiting",
              "connected_tools": sorted(tools), "active_trials": len(set(trials.values())),
              "manifests": manifests, "ready_reviews": len(runnable), "invalid_manifests": invalid}
    if dry_run:
        result["trial_targets"] = [
            {"tool": tool, "profile": profile, "skill": skill, "trial": version,
             "manifest": str(queue / f"{skill}.json")}
            for (tool, profile, skill), version in sorted(trials.items())
        ]
    if not runnable:
        config = optimizer.settings(store, project)
        if config and (config["tool"], config["profile"]) in relevant:
            if config["tool"] not in available:
                return result | {"reason": "reviewer-unavailable"}
            # A manual pack owns that skill even when its round has already finished.
            reserved = {path.stem for path in queue.glob("*.json")}
            auto = optimizer.run(store, project, config, scheduled=True, dry_run=dry_run, reserved=reserved)
            if auto["state"] != "waiting":
                return result | auto | {"mode": "optimize", "ready_reviews": 1}
            if trials and not manifests:
                return result | {"reason": auto["reason"]}
        if choices:
            reason = "reviewer-unavailable"
        elif not profiles:
            reason = "no-reviewer-profile"
        elif not trials:
            reason = "no-active-trial"
        elif not manifests:
            reason = "no-manifest"
        elif invalid == manifests:
            reason = "invalid-manifest"
        else:
            reason = "no-new-or-partial-matching-review"
        return result | {"reason": reason}

    _, manifest, round_id, tool, profile, fingerprint = runnable[0]
    result.update(skill=manifest.stem, round=round_id, tool=tool, profile=profile)
    if dry_run:
        return result | {"state": "ready"}
    review = run_review(store, project, profile, manifest.stem, round_id, manifest,
                        tool=tool, budget=8, expected_manifest_sha=fingerprint)
    return result | {"state": review["status"], "review": review["id"],
                     "completed": len(review["completed"]), "missing": review["missing"]}


def _report(store, preferred, mappings, dry_run):
    available = {tool for tool in REVIEWERS if shutil.which(tool)}
    report = {"started": datetime.now().astimezone().isoformat(timespec="seconds"), "dry_run": dry_run,
              "available_reviewers": sorted(available), "projects": [], "skipped": []}
    book = ReplayBook(store)
    for project, roots in _projects(store).items():
        root = roots[0]
        try:
            tools = set()
            for root in roots:
                if root.is_dir() and store.route(root) == project:
                    tools = install.connected_tools(store, root, project)
                    if tools:
                        break
            if not tools:
                report["skipped"].append({"project": project, "roots": [str(path) for path in roots],
                                          "reason": "no-installed-connector"})
                continue
            queue = mappings.get(project, (store.directory / "daily-reviews" / project / "review-queue").resolve())
            reads = 0 if dry_run else reconcile_usage(store, project)
            result = _project_result(store, book, project, root, tools, queue, preferred, available, dry_run)
            report["projects"].append(result | {"reads_recorded": reads})
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            report["projects"].append({"project": project, "root": str(root), "state": "error",
                                       "error": str(error)})
    report["attempted_reviews"] = sum(("review" in row) + row.get("attempted_reviews", 0)
                                      for row in report["projects"])
    report["waiting_projects"] = sum(row["state"] == "waiting" for row in report["projects"])
    report["state"] = "error" if any(row["state"] == "error" for row in report["projects"]) else "complete"
    return report


def run_daily(store, preferred, pairs, *, dry_run):
    if os.environ.get(EVALUATION):
        raise ValueError("Daily review is unavailable from an evaluation session")
    if not identifier(preferred):
        raise ValueError("Invalid preferred profile")
    mappings = queues(store, pairs)
    if dry_run:
        return _report(store, preferred, mappings, True)
    folder = store.directory / "daily-reviews"
    with _review_lock(folder / "daily.lock"):
        report = _report(store, preferred, mappings, False)
        atomic_write(folder / "last-run.json",
                     (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode(), mode=0o600)
    return report
