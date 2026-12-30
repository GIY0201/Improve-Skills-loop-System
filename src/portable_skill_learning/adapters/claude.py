"""Claude Code hook intake and verification against the native project transcript."""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from shlex import quote

from ..store import Event, atomic_write, configured_path, digest, identifier, normalized
from .codex import A2A, EVALUATION, MAX_LINE, MAX_PROMPT, SHELL_NOTICE, NativeTurn

EVENTS = {"UserPromptSubmit": "input", "Stop": "stop",
          "SubagentStop": "child", "StopFailure": "child", "PostToolUse": "tool"}


def from_hook(payload, surface, profile, env):
    if env.get(EVALUATION) or payload.get("permission_mode") == "plan":
        return None
    kind = EVENTS.get(payload.get("hook_event_name"))
    if kind is None or not identifier(payload.get("prompt_id")):
        return None
    child = payload.get("agent_id") or ""
    if child:
        kind = "child"
    prompt = payload.get("prompt")
    response = payload.get("last_assistant_message")
    return Event(
        cwd=payload.get("cwd"), tool="claude", surface=surface, profile=profile,
        session=payload.get("session_id"), turn=payload.get("prompt_id"), kind=kind,
        active=payload.get("stop_hook_active") is True, transcript=payload.get("transcript_path") or "",
        prompt_hash=digest(prompt.encode()) if kind == "input" and isinstance(prompt, str)
        and len(prompt) <= MAX_PROMPT else "",
        child_id=child, detail_hash=digest(response.strip().encode()) if kind == "stop"
        and isinstance(response, str) and response.strip() else "",
    )


def locate_binding(store, payload, env=os.environ):
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    project = store.route(cwd)
    if project is None:
        return None
    default = Path.home() / ".claude"
    home = Path(env.get("CLAUDE_CONFIG_DIR") or default)
    surface = "standalone"
    if env.get("TRAYCER_AGENT_ID"):
        surface = "traycer-ambient" if configured_path(home) == configured_path(default) else "traycer-managed"
    matches = [row for row in store.bindings(project)
               if row["tool"] == "claude" and row["surface"] == surface
               and row["sessions"] == configured_path(home / "projects")]
    return matches[0] if len(matches) == 1 else None


def _rows(path):
    with path.open("rb") as source:
        while line := source.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                raise ValueError("Oversized native Claude record")
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            if isinstance(row, dict):
                yield row


def _plain(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
            isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
            for item in content):
        return "\n".join(item["text"] for item in content)
    return None


def _prompt_row(row, current_id):
    """Native tool results can repeat the prompt ID and source on long turns."""
    if row.get("type") != "user" or not row.get("promptId") or row.get("isMeta"):
        return False
    content = row.get("message", {}).get("content")
    if isinstance(content, list) and content and all(
            isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
        # A different prompt ID must still end the current turn. In particular,
        # never join a call from one prompt to the result of another.
        return current_id is not None and row["promptId"] != current_id
    return bool(row.get("promptSource")) or _plain(content) is not None


def _clock(row):
    try:
        time = datetime.fromisoformat(row["timestamp"])
        return int(time.timestamp()) if time.tzinfo else None
    except (TypeError, ValueError, KeyError):
        return None


def _native_reads(rows):
    commands = {}
    files = {}
    for row in rows:
        message = row.get("message", {})
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if row.get("type") == "assistant" and block.get("type") == "tool_use" and identifier(block.get("id")):
                args = block.get("input")
                if not isinstance(args, dict):
                    continue
                if block.get("name") in ("Bash", "PowerShell") and isinstance(args.get("command"), str):
                    commands[block["id"]] = args["command"]
                if block.get("name") == "Read" and set(args) == {"file_path"} and isinstance(args["file_path"], str):
                    files[block["id"]] = args["file_path"]
            if row.get("type") == "user" and block.get("type") == "tool_result":
                call = block.get("tool_use_id")
                output = _plain(block.get("content"))
                if not isinstance(call, str) or output is None or block.get("is_error"):
                    continue
                if call in commands:
                    yield {"type": "CommandExecution", "status": "completed", "exit_code": 0,
                           "id": call, "command": commands[call], "aggregated_output": output,
                           "cwd": row.get("cwd")}
                if call in files:
                    numbered = [line.partition("\t") for line in output.splitlines()]
                    if numbered and all(number == str(i) and tab for i, (number, tab, _) in enumerate(numbered, 1)):
                        lines = [line[2] for line in numbered]
                        if lines[-1] == "":
                            lines.pop()
                        yield {"type": "NativeFileRead", "id": call, "path": files[call], "lines": lines}


def read_turn(path, sessions_root, session, turn, surface, prompt_hash, stop_hashes):
    if not prompt_hash or not stop_hashes:
        return NativeTurn("observed", "Claude input or parent Stop evidence is missing")
    try:
        transcript = Path(path).resolve(strict=True)
        if transcript.name != session + ".jsonl" or not transcript.is_relative_to(Path(sessions_root).resolve()):
            return NativeTurn("observed", "Claude transcript lies outside the bound session")
        turn_rows = []
        for row in _rows(transcript):
            if row.get("sessionId") != session or row.get("isSidechain") is True:
                continue
            if _prompt_row(row, turn if turn_rows else None):
                if row["promptId"] == turn:
                    if turn_rows:
                        return NativeTurn("observed", "Claude prompt identity is repeated")
                    turn_rows.append(row)
                    continue
                if turn_rows:
                    break
            if turn_rows:
                turn_rows.append(row)
        if not turn_rows:
            return NativeTurn("observed", "Claude transcript has not recorded the prompt")
        source = turn_rows[0]
        text = _plain(source["message"]["content"])
        if (source.get("isMeta") or source.get("promptSource") not in ("sdk", "repl", "user")
                or text is None or SHELL_NOTICE.match(text) or A2A.search(text)):
            return NativeTurn("excluded", "Claude input is injected or has unverified origin")
        if not identifier(source.get("uuid")) or digest(text.encode()) != prompt_hash:
            return NativeTurn("observed", "Claude user input does not match the hook")
        assistants = [row for row in turn_rows[1:] if row.get("type") == "assistant"]
        final = assistants[-1] if assistants else {}
        message = final.get("message", {})
        answer = _plain(message.get("content"))
        if (message.get("stop_reason") != "end_turn" or answer is None
                or digest(answer.strip().encode()) not in stop_hashes):
            return NativeTurn("observed", "Claude final transcript and parent Stop do not match yet")
        final_index = turn_rows.index(final)
        summaries = [row for row in turn_rows[final_index + 1:]
                     if row.get("type") == "system" and row.get("subtype") == "stop_hook_summary"]
        if not summaries or summaries[-1].get("preventedContinuation") is not False:
            return NativeTurn("observed", "Claude Stop has not settled or another hook continued the turn")
        cwd = source.get("cwd", "")
        scoped = [row.get("cwd") for row in turn_rows if isinstance(row.get("cwd"), str)]
        if not Path(cwd).is_absolute() or any(normalized(item) != normalized(cwd) for item in scoped):
            return NativeTurn("excluded", "Claude work changed its native root")
        model = message.get("model")
        proof = f"Claude native Stop and attributed user input; model {model}" if identifier(model) else (
            "Claude native Stop and attributed user input; model unverified")
        return NativeTurn("confirmed", proof, cwd, source["uuid"], text, tuple(_native_reads(turn_rows[:final_index])),
                          (cwd,), _clock(source), _clock(final))
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        return NativeTurn("observed", "Claude transcript is delayed, missing or invalid")


def hook_path(root, *, project_settings=False):
    root = Path(root).resolve()
    directory = root / ".claude"
    if directory.resolve().parent != root:
        raise ValueError("Claude hook folder resolves outside the project")
    return directory / ("settings.json" if project_settings else "settings.local.json")


def generated_hooks(store):
    # Claude's command hooks use its Bash command line on Windows and POSIX.
    executable = quote(Path(sys.executable).as_posix())
    state = quote(store.directory.as_posix())
    command = f"{executable} -m portable_skill_learning.cli --state {state} hook --tool claude"
    return {"hooks": {event: [{"hooks": [{"type": "command", "command": command, "timeout": 5}]}]
                      for event in EVENTS}}


def install_hooks(store, root, *, project_settings=False):
    path = hook_path(root, project_settings=project_settings)
    if store.root_for(store.route(root), root) != Path(normalized(root)):
        raise ValueError("Install Claude hooks at an unambiguous registered root")
    generated = generated_hooks(store)
    if path.is_symlink():
        raise ValueError("Claude hook file is a symbolic link")
    if path.exists():
        if json.loads(path.read_bytes()) != generated:
            raise ValueError("Review existing Claude local settings before installation")
    else:
        atomic_write(path, json.dumps(generated, indent=2).encode() + b"\n")
    return path


def uninstall_hooks(store, root, *, project_settings=False):
    path = hook_path(root, project_settings=project_settings)
    if not path.exists():
        return False
    if path.is_symlink() or json.loads(path.read_bytes()) != generated_hooks(store):
        raise ValueError("The Claude local settings changed outside this package")
    path.unlink()
    return True
