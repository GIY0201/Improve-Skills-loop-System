"""Reconcile native records and extract an explicitly verified correction."""

import re
from pathlib import Path

from .adapters import antigravity, claude
from .adapters.codex import A2A, native_command_cwd, read_turn, traycer_support_root
from .store import digest
from .trials import TrialBook

# Keep the credential shapes rejected by the existing Hermes learning writer.
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-(?:proj-)?|ghp_|gho_|github_pat_|xox[baprs]-)[\w-]{15,}"
    r"|\bBearer\s+[\w.=-]{12,}|\b(?:api[_ -]?key|password|secret|(?:access[_ -]?)?token)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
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


def _work_root(store, project, binding, record, events):
    root = store.root_for(project, record.cwd)
    if root is None or any(store.root_for(project, event.cwd) != root for event in events):
        return None
    native_roots = [Path(path).resolve() for path in record.workspace_roots]
    support = traycer_support_root(binding)
    if support in native_roots and store.outside_all_projects(support):
        native_roots = [path for path in native_roots if path != support]
        if not native_roots:
            return None
        for item in record.reads:
            if item.get("type") in ("CommandExecution", "commandExecution"):
                cwd = native_command_cwd(item)
                if cwd is None or store.root_for(project, cwd) != root:
                    return None
    return root if all(store.root_for(project, path) == root for path in native_roots) else None


def process(store, project):
    stats = {"drained": store.drain(), "confirmed": 0, "excluded": 0,
             "observed": 0, "proposals": [], "reads": 0}
    book = TrialBook(store)
    bindings = {(row["tool"], row["surface"], row["profile"]): row for row in store.bindings(project)}
    for work in store.work(project):
        if work["tool"] == "antigravity" and work["state"] == "observed":
            store.finish(work, "observed", "Antigravity input observed; completion correlation unavailable")
            reads = antigravity.reconcile_reads(store, book, work)
            stats["reads"] += reads
            if reads:
                store.set_capability(project, "antigravity", work["surface"], work["profile"],
                                     "apply", "passed", f"native read receipt {work['turn']}")
            stats["observed"] += 1
            continue
        if work["tool"] not in ("codex", "claude") or work["state"] == "excluded":
            continue
        binding = bindings[(work["tool"], work["surface"], work["profile"])]
        capability = (project, work["tool"], work["surface"], work["profile"])
        events = store.observed_turn(work)
        prompts = {event.prompt_hash for event in events if event.kind == "input" and event.prompt_hash}
        paths = {event.transcript for event in events if event.transcript}
        if len(prompts) != 1 or len(paths) != 1:
            reason = "unique input and transcript are required"
            store.finish(work, "observed", reason)
            store.set_capability(*capability, "collect", "insufficient", f"{work['turn']}: {reason}",
                                 preserve_passed=True)
            stats["observed"] += 1
            continue
        native = (next(iter(paths)), binding["sessions"], work["session"], work["turn"],
                  work["surface"], next(iter(prompts)))
        if work["tool"] == "claude":
            stops = {event.detail_hash for event in events if event.kind == "stop" and event.detail_hash}
            record = claude.read_turn(*native, stops)
        else:
            record = read_turn(*native)
        if record.state != "confirmed":
            store.finish(work, record.state, record.reason)
            if record.state == "observed":
                store.set_capability(*capability, "collect", "insufficient", f"{work['turn']}: {record.reason}",
                                     preserve_passed=True)
            stats[record.state] += 1
            continue
        root = _work_root(store, project, binding, record, events)
        if root is None:
            store.finish(work, "excluded", "native turn did not stay in the same registered root")
            stats["excluded"] += 1
            continue
        store.finish(work, "confirmed", record.reason, record.input_id)
        stats["confirmed"] += 1
        proof = f"native task_complete {work['turn']}" if work["tool"] == "codex" else f"{work['turn']}: {record.reason}"
        store.set_capability(*capability, "collect", "passed", proof)
        lesson = parse_correction(record.prompt, root, proof_window=(record.started_at,record.completed_at))
        if lesson:
            stats["proposals"].append(book.propose(work, lesson))
        reads = sum(book.note_file_read(work, item["path"], item["lines"], item["id"])
                    if item.get("type") == "NativeFileRead" else book.note_read(work, item)
                    for item in record.reads)
        stats["reads"] += reads
        if reads:
            store.set_capability(*capability, "apply", "passed", f"native read receipt {work['turn']}")
        elif book.has_pin(work):
            store.set_capability(*capability, "apply", "insufficient", f"{work['turn']}: no verified read receipt",
                                 preserve_passed=True)
    stats["proposals"] = sorted(set(stats["proposals"]))
    return stats
