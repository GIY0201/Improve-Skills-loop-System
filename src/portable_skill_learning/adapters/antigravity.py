"""Experimental observation of Antigravity inputs and selected transcripts."""

import json
import os
import re
import sys
from pathlib import Path
from shlex import join
from subprocess import list2cmdline

from ..store import Event, atomic_write, digest
from ..trials import TrialBook
from .codex import A2A, MAX_LINE, MAX_PROMPT

HOOK_GROUP = "portable-skill-learning-probe"
SURFACES = ("standalone", "standalone-app")
ACP_SURFACE = "traycer-acp"
IMPORT_SURFACES = (*SURFACES, ACP_SURFACE)
TRANSCRIPT = (".system_generated", "logs", "transcript_full.jsonl")
CONVERSATION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
REQUEST = re.compile(r"\A<USER_REQUEST>\n(.*?)\n</USER_REQUEST>(?:\n|\Z)", re.DOTALL)
FILE_HEADER = re.compile(r"Showing lines 1-([1-9][0-9]{0,3}) of \1")


def _scope(store, project, profile, transcript, *, surfaces=SURFACES):
    path = Path(transcript).resolve()
    if path.parts[-3:] != TRANSCRIPT or len(path.parents) < 4:
        raise ValueError("Expected an Antigravity conversation transcript")
    conversation = path.parents[2].name
    if not CONVERSATION.fullmatch(conversation):
        raise ValueError("Expected an Antigravity conversation transcript")
    bindings = [row for row in store.bindings(project)
                if row["tool"] == "antigravity" and row["surface"] in surfaces
                and (profile is None or row["profile"] == profile)
                and path.parents[3] == Path(row["sessions"]).resolve()]
    if len(bindings) != 1:
        raise ValueError("Transcript does not identify one bound Antigravity profile")
    return path, conversation, bindings[0]


def _steps(path):
    previous = -1
    with path.open("rb") as source:
        while line := source.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                raise ValueError("Oversized Antigravity transcript step")
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            index = row.get("step_index") if isinstance(row, dict) else None
            if type(index) is not int or index <= previous:
                raise ValueError("Antigravity step indexes must be distinct and ordered")
            previous = index
            yield row


def _input(row):
    if (row.get("type"), row.get("source"), row.get("status")) != ("USER_INPUT", "USER_EXPLICIT", "DONE"):
        return None
    body = row.get("content")
    match = REQUEST.match(body) if isinstance(body, str) else None
    text = match[1] if match else None
    if text and len(text) <= MAX_PROMPT and not A2A.search(text):
        return text
    return None


def _event(cwd, binding, conversation, path, row, text):
    return Event(str(cwd), "antigravity", binding["surface"], binding["profile"], conversation,
                 f"step-{row['step_index']}", "input", transcript=str(path),
                 prompt_hash=digest(text.encode()))


def capture(store, payload):
    """Observe a validated input and offer an explicitly activated trial."""
    event_name = payload.get("hookEventName")
    if event_name != "PreInvocation":
        return
    cwd = payload.get("cwd")
    paths = payload.get("workspacePaths")
    initial = payload.get("initialNumSteps")
    if (not isinstance(cwd, str) or not Path(cwd).is_absolute()
            or not isinstance(paths, list) or not paths or type(initial) is not int or initial < 1):
        return
    project = store.route(cwd)
    root = store.root_for(project, cwd)
    if root is None or any(not isinstance(path, str) or store.root_for(project, path) != root for path in paths):
        return
    path, conversation, binding = _scope(store, project, None, payload.get("transcriptPath"))
    if conversation != payload.get("conversationId"):
        return
    row = None
    for step in _steps(path):
        if step["step_index"] == initial - 1:
            row = step
            break
        if step["step_index"] >= initial:
            break
    text = _input(row) if row else None
    if not text or text != payload.get("lastUserInput"):
        return
    event = _event(cwd, binding, conversation, path, row, text)
    if store.ingest(event, same_project=project) == "stored":
        store.set_capability(project, "antigravity", event.surface, event.profile, "collect", "insufficient",
                             f"{event.turn}: input verified; completion correlation unavailable",
                             preserve_passed=True)
        if text.startswith("SKILL CORRECTION "):
            return
        work = {"project": project, "tool": event.tool, "profile": event.profile,
                "session": event.session, "turn": event.turn}
        pins = TrialBook(store).pin(work, text, once_per_session=True)
        if pins:
            paths = "\n".join(f'{pin["skill"]}: {pin["path"]}' for pin in pins)
            message = ("For this user request only, if the procedure matches, read these exact local files "
                       "with the native file-reading tool before applying them. The current user request takes "
                       "precedence. Do not reuse this notice to select versions for a later request.\n" + paths)
            return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}


def _file_lines(content):
    if not isinstance(content, str):
        return None
    lines = content.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(("Created At: ", "Completed At: ")):
            continue
        header = FILE_HEADER.fullmatch(line)
        if header:
            body = lines[index + 1:]
            prefixes = [f"{number}: " for number in range(1, len(body) + 1)]
            if len(body) == int(header[1]) and all(row.startswith(prefix) for prefix, row in zip(prefixes, body)):
                return [row[len(prefix):] for prefix, row in zip(prefixes, body)]
        break
    return None


def reconcile_reads(store, book, work):
    """Match a real planner read call and its native result within the pinned input."""
    if not book.has_pin(work):
        return 0
    events = store.observed_turn(work)
    paths = {event.transcript for event in events if event.kind == "input" and event.transcript}
    hashes = {event.prompt_hash for event in events if event.kind == "input" and event.prompt_hash}
    if len(paths) != 1 or len(hashes) != 1:
        return 0
    try:
        path, session, binding = _scope(store, work["project"], work["profile"], paths.pop())
        if session != work["session"] or binding["surface"] != work["surface"]:
            return 0
        turn_index = int(work["turn"].removeprefix("step-"))
        rows = []
        for row in _steps(path):
            index = row["step_index"]
            if index < turn_index:
                continue
            if index > turn_index and row.get("type") == "USER_INPUT":
                break
            rows.append(row)
        if not rows or rows[0]["step_index"] != turn_index:
            return 0
        text = _input(rows[0])
        if not text or digest(text.encode()) not in hashes:
            return 0
        count = 0
        for plan, result in zip(rows, rows[1:]):
            calls = plan.get("tool_calls")
            if ((plan.get("type"), plan.get("source"), plan.get("status")) != ("PLANNER_RESPONSE", "MODEL", "DONE")
                    or not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict)
                    or calls[0].get("name") != "read_file" or not isinstance(calls[0].get("args"), dict)
                    or (result.get("type"), result.get("source"), result.get("status")) != ("GENERIC", "MODEL", "DONE")
                    or result["step_index"] != plan["step_index"] + 1):
                continue
            lines = _file_lines(result.get("content"))
            if lines is not None:
                count += book.note_file_read(work, calls[0]["args"].get("Path"), lines,
                                             f"step-{result['step_index']}")
        return count
    except (OSError, TypeError, ValueError):
        return 0


def import_transcript(store, project, root, profile, transcript):
    """Import step keys and hashes from the one source selected by the operator."""
    root = Path(root).resolve(strict=True)
    if store.root_for(project, root) != root:
        raise ValueError("Choose a registered project root")
    path, conversation, binding = _scope(store, project, profile, transcript, surfaces=IMPORT_SURFACES)
    events = []
    for row in _steps(path):
        text = _input(row)
        if text:
            events.append(_event(root, binding, conversation, path, row, text))
    results = {event.turn: store.ingest(event, same_project=project) for event in events}
    if any(result in ("stored", "spooled") for result in results.values()):
        store.set_capability(project, "antigravity", binding["surface"], binding["profile"], "collect", "insufficient",
                             f"{conversation}: imported inputs; completion correlation unavailable",
                             preserve_passed=True)
    return {"conversation": conversation, "input_steps": results, "state": "observed"}


def hook_path(root):
    root = Path(root).resolve()
    path = root / ".agents" / "hooks.json"
    if path.parent.resolve() != path.parent or path.is_symlink():
        raise ValueError("Antigravity hook file must be within the project")
    return path


def generated_hooks(store):
    args = [sys.executable, "-m", "portable_skill_learning.cli", "--state", str(store.directory),
            "hook", "--tool", "antigravity"]
    command = list2cmdline(args) if os.name == "nt" else join(args)
    return {HOOK_GROUP: {"PreInvocation": [{"type": "command", "command": command, "timeout": 5}]}}


def _settings(root, store):
    root = Path(root).resolve()
    if store.root_for(store.route(root), root) != root:
        raise ValueError("Install Antigravity hooks at a registered project root")
    return hook_path(root), generated_hooks(store)


def install_hooks(store, root):
    bindings = [row for row in store.bindings(store.route(root)) if row["tool"] == "antigravity"]
    if bindings and all(row["surface"] == ACP_SURFACE for row in bindings):
        raise ValueError("Traycer ACP supports selected transcript import only")
    path, settings = _settings(root, store)
    if path.exists():
        if json.loads(path.read_bytes()) != settings:
            raise ValueError("Review existing Antigravity hook settings before installation")
    else:
        atomic_write(path, json.dumps(settings, indent=2).encode() + b"\n")
    return path


def uninstall_hooks(store, root):
    path, settings = _settings(root, store)
    if not path.exists():
        return False
    if json.loads(path.read_bytes()) != settings:
        raise ValueError("The Antigravity hook settings changed outside this package")
    path.unlink()
    return True
