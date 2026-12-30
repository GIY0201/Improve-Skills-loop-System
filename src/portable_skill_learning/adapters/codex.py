"""Codex hook intake and verification against a registered native rollout."""

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from ..store import Event, atomic_write, configured_path, digest, identifier, normalized

EVALUATION = "PORTABLE_SKILL_EVALUATION"
EVENTS = {
    "UserPromptSubmit": "input",
    "Stop": "stop",
    "SubagentStop": "child",
    "PostToolUse": "tool",
}
MAX_LINE = 8 * 1024 * 1024
MAX_PROMPT = 32 * 1024
TRAYCER_ORIGIN = ("traycer-agents", "vscode")
STANDALONE_ORIGINS = {("codex-tui", "cli"), ("codex_exec", "exec")}
A2A = re.compile(r"(?im)^\s*(?:\[traycer:agent-message\]|Agent message from .+ \(agent )")
SHELL_NOTICE = re.compile(r'^\s*\[Shell [^\r\n]*? — system-delivered notification, not a user message\.')


@dataclass(frozen=True)
class NativeTurn:
    state: str
    reason: str
    cwd: str = ""
    input_id: str = ""
    prompt: str = ""
    reads: tuple = ()
    workspace_roots: tuple = ()
    started_at: int | None = None
    completed_at: int | None = None
    user_evidence_only: bool = False


def from_hook(payload, surface, profile, env):
    if env.get(EVALUATION) or payload.get("permission_mode") == "plan":
        return None
    event = EVENTS.get(payload.get("hook_event_name"))
    if event is None:
        return None
    child = payload.get("agent_id") or ""
    if child:
        event = "child"
    prompt = payload.get("prompt")
    prompt_hash = ""
    if event == "input" and isinstance(prompt, str) and len(prompt) <= MAX_PROMPT:
        prompt_hash = digest(prompt.encode("utf-8"))
    return Event(
        cwd=payload.get("cwd"), tool="codex", surface=surface, profile=profile,
        session=payload.get("session_id"), turn=payload.get("turn_id"), kind=event,
        active=payload.get("stop_hook_active") is True, transcript=payload.get("transcript_path") or "",
        prompt_hash=prompt_hash, child_id=child,
    )


def _rows(path):
    with path.open("rb") as handle:
        while line := handle.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                raise ValueError("Native record is too large")
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                raise ValueError("Invalid native record")
            yield row


def _text(items, types):
    if not isinstance(items, list):
        return None
    if len(items) != 1 or not isinstance(items[0], dict) or items[0].get("type") not in types:
        return None
    value = items[0].get("text")
    return value if isinstance(value, str) and len(value) <= MAX_PROMPT else None


def _native_turn(rows, session, turn):
    started = []
    inputs = []
    native_text = []
    completed = []
    reads = []
    current_cwd = ""
    for row_no, row in enumerate(rows, start=1):
        payload = row["payload"]
        kind = row.get("type")
        if kind == "turn_context" and payload.get("turn_id") == turn:
            current_cwd = payload.get("cwd", "")
        if kind == "response_item" and payload.get("role") == "user":
            metadata = payload.get("internal_chat_message_metadata_passthrough") or {}
            if (metadata.get("turn_id") == turn
                    and metadata.get("content_item_kinds") == ["user.text"]
                    and metadata.get("content_item_metadata") == [{"provenance": {"type": "user"}}]):
                native_text.append(_text(payload.get("content"), {"input_text"}))
        if kind != "event_msg" or payload.get("turn_id") != turn:
            continue
        event = payload.get("type")
        if event == "task_started":
            started.append(payload)
        if event in ("task_complete", "turn_aborted"):
            completed.append(payload)
        if event == "item_completed" and payload.get("thread_id") == session:
            item = payload.get("item") or {}
            if item.get("type") == "UserMessage":
                inputs.append(item)
            if started and not completed and item.get("type") in {
                    "CommandExecution", "McpToolCall", "commandExecution", "mcpToolCall"}:
                if "id" not in item and item.get("type") in {"CommandExecution", "commandExecution"}:
                    reads.append({**item, "id": f"line-{row_no}"})
                else:
                    reads.append(item)
    return started, inputs, native_text, completed, current_cwd, reads


def _transcript_scope_path(resolved):
    """Compare resolved Win32 paths without the extended-length prefix."""
    value = str(resolved)
    prefix = "\\\\?\\"
    if os.name == "nt" and value.startswith(prefix):
        ordinary = value[len(prefix):]
        if re.match(r"^[A-Za-z]:\\", ordinary):
            return Path(ordinary)
        if ordinary[:4].casefold() == "unc\\":
            return Path("\\\\" + ordinary[4:])
    return resolved


def _receipt_inputs(inputs, native_text, hashes):
    """Traycer can deliver shell notices as extra user events in a single turn."""
    if not inputs or len(inputs) != len(native_text):
        return False
    ids, observed = set(), set()
    notices = 0
    for item, text in zip(inputs, native_text):
        if (not text or _text(item.get("content"), {"text"}) != text
                or not identifier(item.get("id")) or item["id"] in ids
                or item.get("client_id") or A2A.search(text)):
            return False
        ids.add(item["id"])
        observed.add(digest(text.encode()))
        if SHELL_NOTICE.match(text):
            notices += 1
    return notices > 0 and len(inputs) - notices <= 1 and bool(hashes) and hashes <= observed


def read_turn(path, sessions_root, session, turn, surface, prompt_hash, *, receipt_hashes=None):
    """Use only native events for input provenance and parent completion."""
    if not path or not prompt_hash:
        return NativeTurn("observed", "input fingerprint or transcript is missing")
    try:
        actual = Path(path).resolve(strict=True)
        root = _transcript_scope_path(Path(sessions_root).resolve())
        if not _transcript_scope_path(actual).is_relative_to(root) or actual.suffix != ".jsonl":
            return NativeTurn("observed", "transcript lies outside the bound profile")
        stream = _rows(actual)
        try:
            header = next(stream, {})
            if header.get("type") != "session_meta":
                return NativeTurn("observed", "native session metadata is missing")
            meta = header["payload"]
            if meta.get("id") != session or not Path(meta.get("cwd", "")).is_absolute():
                return NativeTurn("observed", "native session metadata does not match")
            origin = (meta.get("originator"), meta.get("source"))
            traycer = surface in ("traycer-ambient", "traycer-managed")
            if (traycer and origin != TRAYCER_ORIGIN) or (not traycer and origin not in STANDALONE_ORIGINS):
                return NativeTurn("observed", "native origin does not match surface")
            roots = meta.get("runtime_workspace_roots", [])
            if not isinstance(roots, list) or any(not isinstance(root,str) or not Path(root).is_absolute()
                                                  for root in roots):
                return NativeTurn("observed", "native workspace roots are ambiguous")
            starts, inputs, native_text, completions, cwd, reads = _native_turn(stream, session, turn)
        finally:
            stream.close()
    except (OSError, ValueError, TypeError, AttributeError):
        return NativeTurn("observed", "native transcript is unavailable or incomplete")

    if len(starts) != 1:
        return NativeTurn("observed", "unique native turn start is missing")
    start = starts[0]
    attribution = start.get("turn_attribution") or {}
    if attribution.get("parent_turn_id") or start.get("root_turn_id") != turn:
        return NativeTurn("excluded", "child or delegated turn")
    if len(completions) != 1 or completions[0].get("type") != "task_complete":
        return NativeTurn("observed", "unique native task_complete is missing")
    if completions[0].get("root_turn_id") != turn:
        return NativeTurn("observed", "native completion belongs to another root")
    if traycer and receipt_hashes and _receipt_inputs(inputs, native_text, receipt_hashes):
        # No prompt or input ID is attributed. The worker still requires a matching
        # project, pin, nonce, complete body and successful native command.
        return NativeTurn("observed", "shell notifications in turn; verify reads only",
                          cwd or meta["cwd"], reads=tuple(reads), workspace_roots=tuple(roots))
    if len(inputs) != 1 or len(native_text) != 1:
        return NativeTurn("observed", "unique top-level user input is missing")
    item = inputs[0]
    text = _text(item.get("content"), {"text"})
    if text is None or not identifier(item.get("id")):
        return NativeTurn("observed", "user input has unsupported content")
    if SHELL_NOTICE.match(text):
        return NativeTurn("observed", "shell notification is not a learning input")
    if A2A.search(text) or (traycer and item.get("client_id")):
        return NativeTurn("excluded", "Traycer agent message or unverified injected input")
    if not traycer and attribution.get("turn_trigger") != "user":
        return NativeTurn("observed", "native attribution does not identify a user turn")
    if text != native_text[0] or digest(text.encode()) != prompt_hash:
        return NativeTurn("observed", "native input does not match hook observation")
    return NativeTurn("confirmed", "native task_complete and attributed user input",
                      cwd or meta["cwd"], item["id"], text, tuple(reads),tuple(roots),
                      start.get("started_at"),completions[0].get("completed_at"))


def locate_binding(store, payload, env=os.environ):
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    project = store.route(cwd)
    if project is None:
        return None
    configured = env.get("CODEX_HOME")
    active_home = Path(configured) if configured else Path.home() / ".codex"
    traycer = bool(env.get("TRAYCER_AGENT_ID"))
    if traycer:
        surface = ("traycer-ambient" if configured_path(active_home) == configured_path(Path.home() / ".codex")
                   else "traycer-managed")
    else:
        surface = "standalone"
    choices = [row for row in store.bindings(project) if row["tool"] == "codex"
               and row["surface"] == surface and row["sessions"] == configured_path(active_home / "sessions")]
    return choices[0] if len(choices) == 1 else None


def traycer_support_root(binding):
    """Recognize the host directory attached by the verified Traycer runtime."""
    sessions = Path(configured_path(binding["sessions"]))
    user_home = Path(configured_path(Path.home()))
    support = user_home / ".traycer"
    if binding["surface"] == "traycer-ambient" and sessions == user_home / ".codex" / "sessions":
        return support.resolve()
    profiles = support / "host" / "harness-accounts" / "codex"
    if (binding["surface"] == "traycer-managed" and sessions.name == "sessions"
            and sessions.parent.parent == profiles):
        return support.resolve()
    return None


def native_command_cwd(item):
    # Current rollouts encode the native shell cwd as a file URI.
    raw = item.get("cwd")
    if not isinstance(raw, str):
        return None
    if raw.startswith("file:"):
        try:
            uri = urlsplit(raw)
            if uri.netloc not in ("", "localhost") or uri.query or uri.fragment:
                return None
            raw = url2pathname(uri.path)
        except (OSError, ValueError):
            return None
    return Path(raw) if Path(raw).is_absolute() else None


def hook_path(root):
    root = Path(root).resolve()
    directory = root / ".codex"
    if directory.resolve().parent != root:
        raise ValueError("Project hook folder resolves outside the registered root")
    return directory / "hooks.json"


def generated_hooks(store, *, user_scope=False):
    if os.name == "nt":
        def quote(argument):
            return "'" + str(argument).replace("'", "''") + "'"
        command = f"& {quote(sys.executable)} -m portable_skill_learning.cli --state {quote(store.directory)} hook"
    else:
        from shlex import quote
        command = f"{quote(sys.executable)} -m portable_skill_learning.cli --state {quote(str(store.directory))} hook"
    if user_scope:
        command += " --scope user"
    return {"description": "Portable skill learning project hooks", "hooks": {
        event: [{"hooks": [{"type":"command", "command":command, "timeout":5}]}] for event in EVENTS
    }}


def install_hooks(store, root):
    path = hook_path(root)
    if store.root_for(store.route(root), root) != Path(normalized(root)):
        raise ValueError("Install hooks at an unambiguous registered root")
    body = json.dumps(generated_hooks(store), ensure_ascii=False, indent=2).encode() + b"\n"
    if path.exists():
        if path.read_bytes() != body:
            raise ValueError("Existing hooks.json belongs to another configuration")
        return path
    if (path.parent / "config.toml").exists() or path.is_symlink():
        raise ValueError("Review the existing project Codex configuration before installation")
    atomic_write(path, body)
    return path


def uninstall_hooks(store, root):
    path = hook_path(root)
    if not path.exists():
        return False
    if path.is_symlink() or json.loads(path.read_bytes()) != generated_hooks(store):
        raise ValueError("The registered hook definitions changed outside this package")
    path.unlink()
    return True
