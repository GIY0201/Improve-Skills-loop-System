"""Reconcile native turns, skill proposals and attributable reads."""

import json
import re
import time
from dataclasses import replace
from pathlib import Path

from .adapters import antigravity, claude
from .adapters.codex import A2A, NativeTurn, native_command_cwd, read_turn, traycer_support_root
from .reflection import ReflectionBook, SENSITIVE, supports_evidence
from .store import digest, json_text
from .trials import TrialBook, _native_commands

CORRECTION = re.compile(
    r"\ASKILL CORRECTION ([a-z0-9]+(?:-[a-z0-9]+)*)\n"
    r"trigger: ([^\n]+)\nprocedure: ([^\n]+)\nverification: ([^\n]+)\nexpected: ([^\n]+)\Z"
)


def parse_correction(prompt, root, *, proof_window=None):
    if not isinstance(prompt, str) or len(prompt) > 2500 or SENSITIVE.search(prompt) or A2A.search(prompt):
        return None
    if any(ord(char) < 32 and char not in "\r\n" for char in prompt):
        return None
    text = prompt.replace("\r\n","\n").strip()
    if "\n" not in text:
        text = text.replace(" | ", "\n")
    match = CORRECTION.fullmatch(text)
    if not match:
        return None
    skill, trigger, procedure, relative, expected = (value.strip() for value in match.groups())
    if (not all((trigger, procedure, relative, expected)) or len(skill) > 64
            or len(trigger) > 100 or len(procedure) > 1000 or len(expected) > 200):
        return None
    location = Path(relative)
    if location.drive or location.is_absolute() or ".." in location.parts:
        return None
    try:
        base = Path(root).resolve(strict=True)
        file = (base / location).resolve(strict=True)
        if not file.is_relative_to(base) or not file.is_file():
            return None
        if proof_window is not None:
            first, last = proof_window
            if not all(type(value) is int for value in (first,last)) or not first <= int(file.stat().st_mtime) <= last:
                return None
        with file.open("rb") as handle:
            data = handle.read(131073)
        if len(data) > 131072 or expected not in data.decode("utf-8").splitlines():
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return {"skill": skill, "trigger": trigger, "procedure": procedure,
            "verification": "Check that the requested marker appears as a complete line in the output.",
            "artifact_hash": digest(data)}


def _work_scope(store, project, binding, record, events):
    root = store.root_for(project, record.cwd)
    if root is None or any(store.root_for(project, cwd) != root for cwd in {e.cwd for e in events}):
        return None, False
    native_roots = [Path(path).resolve() for path in record.workspace_roots]
    support = traycer_support_root(binding)
    if support in native_roots and store.outside_all_projects(support):
        native_roots = [path for path in native_roots if path != support]
        if not native_roots:
            return None, False
        directories = {native_command_cwd(item) for item in record.reads
                       if item.get("type") in ("CommandExecution", "commandExecution")}
        if None in directories or any(store.root_for(project, cwd) != root for cwd in directories):
            return None, False
        attached = [path for path in native_roots if store.root_for(project, path) != root]
        # Traycer advertises additional workspace roots even for a project-local
        # turn. Only the attributed human input can be used in that case.
        if (attached and binding["tool"] == "codex" and root in native_roots
                and all(store.outside_all_projects(path) for path in attached)):
            return root, True
    if all(store.root_for(project, path) == root for path in native_roots):
        return root, False
    return None, False


def _inspect(store, work, binding, *, events=None, after_reflection=False, for_usage=False):
    if events is None:
        events = store.observed_turn(work)
    prompts = {event.prompt_hash for event in events if event.kind == "input" and event.prompt_hash}
    paths = {event.transcript for event in events if event.transcript}
    receipt_only = (for_usage and work["tool"] == "codex"
                    and work["surface"] in ("traycer-ambient", "traycer-managed"))
    if not prompts or (len(prompts) != 1 and not receipt_only) or len(paths) != 1:
        return NativeTurn("observed", "unique input and transcript are required"), None
    native = (next(iter(paths)), binding["sessions"], work["session"], work["turn"],
              work["surface"], next(iter(prompts)))
    stops = {event.detail_hash for event in events if event.kind == "stop" and event.detail_hash
             and (event.active or not after_reflection)}
    if work["tool"] == "claude":
        record = claude.read_turn(*native, stops)
    elif work["tool"] == "antigravity":
        record = antigravity.read_turn(*native, stops, events)
    else:
        record = read_turn(*native, receipt_hashes=prompts if receipt_only else None)
        if receipt_only and record.state == "observed" and record.reads:
            # An ambiguous turn can prove a read, never a lesson. Keep root=None
            # so neither the input nor a correction can be confirmed by process().
            root, user_only = _work_scope(store, work["project"], binding, record, events)
            commands = tuple(cmd for item in record.reads for cmd in _native_commands(item))
            directories = {native_command_cwd(cmd) for cmd in commands}
            if (root is None or user_only or None in directories
                    or any(store.root_for(work["project"], cwd) != root for cwd in directories)):
                return replace(record, reads=()), None
            return replace(record, reads=commands), None
        if len(prompts) != 1:
            return NativeTurn("observed", "unique input is required"), None
    if record.state != "confirmed":
        return record, None
    root, user_only = _work_scope(store, work["project"], binding, record, events)
    if root is None:
        return NativeTurn("excluded", "native turn did not stay in the same registered root"), None
    if user_only:
        record = replace(record, reads=(), user_evidence_only=True,
                         reason="native user input attributed to the project in a multi-root Traycer workspace")
    return record, root


def _confirm(store, work, record):
    store.finish(work, "confirmed", record.reason, record.input_id)
    proof = f"native task_complete {work['turn']}" if work["tool"] == "codex" else f"{work['turn']}: {record.reason}"
    store.set_capability(work["project"], work["tool"], work["surface"], work["profile"],
                         "collect", "passed", proof)


def settle_reflections(store, project=None, *, ticket=None, limit=8, inline=False):
    """Promote a draft only after its turn finishes and its cited evidence checks out."""
    reflection = ReflectionBook(store)
    trials = TrialBook(store)
    proposals = []
    for row in reflection.pending(project, ticket=ticket, limit=limit):
        name = row["ticket"]
        if row["expires"] <= int(time.time()):
            reflection.finish(name, reason="expired")
            continue
        events = store.observed_turn(row)
        if not any(event.kind == "stop" and event.active for event in events):
            continue
        if inline:
            # Large rollouts are reconciled by the background worker, leaving the prompt hook responsive.
            paths = {event.transcript for event in events if event.transcript}
            try:
                if len(paths) != 1 or Path(next(iter(paths))).stat().st_size > 8 * 1024 * 1024:
                    continue
            except OSError:
                continue
        binding = next((item for item in store.bindings(row["project"])
                        if all(item[key] == row[key] for key in ("tool", "surface", "profile"))), None)
        if binding is None:
            reflection.finish(name, reason="missing-binding")
            continue
        record, root = _inspect(store, row, binding, events=events, after_reflection=True)
        if record.state == "observed":
            continue
        if record.state != "confirmed" or root != Path(row["root"]):
            reflection.finish(name, reason="turn-or-root-excluded")
            continue
        draft = json.loads(row["draft"])
        source = record.input_id if supports_evidence(record, draft) else None
        source_turn = None
        if source is None:
            for earlier in reflection.earlier(row):
                previous, previous_root = _inspect(store, earlier, binding)
                if previous.state == "confirmed" and previous_root == root and supports_evidence(previous, draft):
                    source = previous.input_id
                    source_turn = earlier["turn"]
                    break
        if source is None:
            reflection.finish(name, reason="evidence-not-verified")
            continue
        artifact_hash = digest(json_text([source, draft["basis"], draft["evidence_hash"]]).encode())
        _confirm(store, row, record)
        try:
            version = trials.propose(row, draft | {"artifact_hash": artifact_hash}, source_turn=source_turn)
        except ValueError:
            reflection.finish(name, reason="proposal-rejected")
            continue
        reflection.finish(name, version)
        proposals.append(version)
    return proposals


def _record_reads(store, book, work, record):
    if record.state == "excluded":
        return 0
    if work["tool"] == "antigravity":
        reads = antigravity.reconcile_reads(store, book, work)
    else:
        reads = sum(book.note_file_read(work, item["path"], item["lines"], item["id"])
                    if item.get("type") == "NativeFileRead" else book.note_read(work, item)
                    for item in record.reads)
    if reads:
        store.set_capability(work["project"], work["tool"], work["surface"], work["profile"],
                             "apply", "passed", f"native read receipt {work['turn']}")
    return reads


def reconcile_usage(store, project):
    """Revisit pinned turns after native Stop receipts settle, without running learning."""
    with store.connection() as db:
        present = db.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('pin','usage')"
        ).fetchone()[0]
        if present != 2:
            return 0
        pending = db.execute("""
            SELECT DISTINCT w.* FROM work w JOIN pin p USING(project,tool,session,turn)
            WHERE w.project=? AND w.state!='excluded' AND NOT EXISTS (
              SELECT 1 FROM usage u WHERE u.project=p.project AND u.tool=p.tool
              AND u.session=p.session AND u.turn=p.turn AND u.skill=p.skill AND u.kind='read')
        """, (project,)).fetchall()
    if not pending:
        return 0
    bindings = {(row["tool"], row["surface"], row["profile"]): row for row in store.bindings(project)}
    book = TrialBook(store)
    total = 0
    for work in pending:
        binding = bindings.get((work["tool"], work["surface"], work["profile"]))
        if binding is None or work["tool"] not in ("codex", "claude", "antigravity"):
            continue
        record, _ = _inspect(store, work, binding, for_usage=True)
        total += _record_reads(store, book, work, record)
    return total


def process(store, project):
    stats = {"drained": store.drain(), "confirmed": 0, "excluded": 0,
             "observed": 0, "proposals": [], "reads": 0}
    book = TrialBook(store)
    stats["proposals"].extend(settle_reflections(store, project, limit=-1))
    bindings = {(row["tool"], row["surface"], row["profile"]): row for row in store.bindings(project)}
    for work in store.work(project):
        if work["tool"] not in ("codex", "claude", "antigravity") or work["state"] == "excluded":
            continue
        binding = bindings[(work["tool"], work["surface"], work["profile"])]
        capability = (project, work["tool"], work["surface"], work["profile"])
        record, root = _inspect(store, work, binding, for_usage=True)
        stats[record.state] += 1
        if root is not None:
            _confirm(store, work, record)
            lesson = None
            if not record.user_evidence_only:
                lesson = parse_correction(record.prompt, root, proof_window=(record.started_at, record.completed_at))
            if lesson:
                stats["proposals"].append(book.propose(work, lesson))
        else:
            store.finish(work, record.state, record.reason)
            if record.state == "observed":
                store.set_capability(*capability, "collect", "insufficient", f"{work['turn']}: {record.reason}",
                                     preserve_passed=True)
        if record.state == "excluded":
            continue
        if work["tool"] != "antigravity" and root is None and not record.reads:
            continue
        reads = _record_reads(store, book, work, record)
        stats["reads"] += reads
        if not reads and book.has_pin(work):
            store.set_capability(*capability, "apply", "insufficient", f"{work['turn']}: no verified read receipt",
                                 preserve_passed=True)
    stats["proposals"] = sorted(set(stats["proposals"]))
    stats["sharing_pending"] = book.sync(project)
    return stats
