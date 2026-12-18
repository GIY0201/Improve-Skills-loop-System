import json
import os
from pathlib import Path

import pytest

from portable_skill_learning import daily, install, replay, store as store_module
from portable_skill_learning.adapters.codex import from_hook, locate_binding, read_turn
from portable_skill_learning.reflection import ReflectionBook, annotate
from portable_skill_learning.store import Event, Store, configured_path, digest
from portable_skill_learning.worker import process, settle_reflections

PROMPT = "Fix the document after review."


def rollout(tmp_path, *, text=PROMPT, final=True, child=False, a2a=False, runtime="cli",
            sessions=None, extra_roots=(), command_cwd=None, command="python -m pytest"):
    sessions = sessions if sessions is not None else tmp_path / "sessions"
    sessions.mkdir(parents=True)
    root = tmp_path / "project"
    root.mkdir(parents=True)
    path = sessions / "fixture-session.jsonl"
    native = "traycer-agents" if runtime == "traycer" else "codex-tui"
    source = "vscode" if runtime == "traycer" else "cli"
    items = [
        {"type": "session_meta", "payload": {
            "id": "session", "cwd": str(root), "originator": native, "source": source,
            "runtime_workspace_roots": [str(root), *(str(folder) for folder in extra_roots)]}},
        {"type": "event_msg", "payload": {
            "type": "task_started", "turn_id": "turn", "root_turn_id": "parent" if child else "turn",
            "turn_attribution": {"turn_trigger": "user" if native == "codex-tui" else None,
                                 "parent_turn_id": "parent" if child else None}}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "instructions injected by the project"}],
            "internal_chat_message_metadata_passthrough": {
                "turn_id":"turn", "content_item_kinds":["agents_md.instructions"]}}},
        {"type": "response_item", "payload": {"type": "message", "role": "user",
            "content": [{"type": "input_text", "text": text}],
            "internal_chat_message_metadata_passthrough": {"turn_id":"turn",
                "content_item_kinds":["user.text"], "content_item_metadata":[{"provenance":{"type":"user"}}]}}},
        {"type": "event_msg", "payload": {
            "type": "item_completed", "turn_id": "turn", "thread_id": "session",
            "item": {"type":"UserMessage", "id":"input-id",
                     "content":[{"type":"text","text":text}],
                     **({"client_id":"a2a-id"} if a2a else {})}}},
    ]
    if command_cwd is not None:
        items.append({"type": "event_msg", "payload": {
            "type": "item_completed", "turn_id": "turn", "thread_id": "session",
            "item": {"type": "CommandExecution", "cwd": command_cwd.as_uri(), "exit_code": 0,
                     "status": "completed", "command": command, "aggregated_output": "Three checks passed"}}})
    if final:
        items.append({"type":"event_msg","payload":{"type":"task_complete","turn_id":"turn","root_turn_id":"turn"}})
    path.write_text("".join(json.dumps(row) + "\n" for row in items), encoding="utf-8")
    return root, sessions, path


def test_canonical_rollout_is_authority_for_final_and_user(tmp_path):
    root, sessions, path = rollout(tmp_path)
    result = read_turn(path, sessions, "session", "turn", "standalone", digest(PROMPT.encode()))
    assert (result.state, result.input_id, result.cwd, result.prompt) == (
        "confirmed", "input-id", str(root), PROMPT)
    assert read_turn(path, sessions, "session", "turn", "standalone", "0"*64).state == "observed"
    assert read_turn(path, root, "session", "turn", "standalone", digest(PROMPT.encode())).state == "observed"


@pytest.mark.skipif(os.name != "nt", reason="uses Win32 extended-length paths")
def test_extended_transcript_path_cannot_change_the_bound_profile(tmp_path):
    work, sessions, path = rollout(tmp_path, runtime="traycer")
    extended_path = "\\\\?\\" + str(path)
    prompt_hash = digest(PROMPT.encode())
    same_root = read_turn(extended_path, sessions, "session", "turn", "traycer-managed", prompt_hash)
    other_root = read_turn(extended_path, work, "session", "turn", "traycer-managed", prompt_hash)

    assert same_root.state == "confirmed"
    assert other_root.state == "observed"
    assert other_root.reason == "transcript lies outside the bound profile"


def test_stop_is_not_final_completion(tmp_path):
    _, sessions, path = rollout(tmp_path, final=False)
    result = read_turn(path, sessions, "session", "turn", "standalone", digest(PROMPT.encode()))
    assert result.state == "observed"


def test_codex_argv_fix_reaches_daily_comparison(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.delenv("PORTABLE_SKILL_EVALUATION", raising=False)
    prompt = "Next time, verify the document after fixing it."
    root, _, transcript = rollout(tmp_path, text=prompt, sessions=home / "sessions",
                                  command_cwd=tmp_path / "project",
                                  command=["/bin/zsh", "-lc", "python -m pytest"])
    store = Store(tmp_path / "state")
    project = install.setup(store, root, ["codex"], codex_scope="project")["project"]

    def event(kind, **fields):
        return Event(str(root), "codex", "standalone", "standalone", "session", "turn", kind,
                     transcript=str(transcript), **fields)

    store.ingest(annotate(event("input", prompt_hash=digest(prompt.encode())), prompt))
    stop = event("stop")
    store.ingest(stop)
    book = ReflectionBook(store)
    assert book.request(project, stop)
    book.stage(book.ticket_for(project, stop), root, {
        "skill": "brief", "base": None, "triggers": ["document"], "procedure": "Verify each fact.",
        "verification": "Check sources.", "basis": "verified-fix", "evidence": "Three checks passed"})
    store.ingest(event("stop", active=True))
    trial, = settle_reflections(store, project)
    assert book.status(project)[0]["state"] == "saved"

    monkeypatch.setattr(daily.shutil, "which", lambda _: "codex")
    waiting, = daily.run_daily(store, "standalone", [], dry_run=True)["projects"]
    assert waiting["reason"] == "no-manifest"
    queue = Path(waiting["queue"])
    assert waiting["trial_targets"] == [{"skill": "brief", "trial": trial, "tool": "codex",
                                         "profile": "standalone", "manifest": str(queue / "brief.json")}]
    queue.mkdir(parents=True)
    (queue / "brief.json").write_text(json.dumps({
        "trial": trial, "model": "fixture", "effort": "low",
        "cases": [{"id": "one", "prompt": "Summarize a new document", "rubric": "Facts", "materials": {}}]
    }), encoding="utf-8")
    calls = []

    def runner(request):
        calls.append(request.version)
        return {"status": "completed", "text": "Output", "model": request.model, "effort": request.effort,
                "tools": [], "hooks_disabled": True, "evaluation_marker": True, "runtime_id": f"run-{len(calls)}"}

    monkeypatch.setattr(replay, "run_codex", runner)
    report = daily.run_daily(store, "standalone", [], dry_run=False)
    assert report["attempted_reviews"] == 1 and report["waiting_projects"] == 0
    result, = report["projects"]
    assert calls == [None, trial]
    assert result["completed"] == 2 and not result["missing"]


def test_child_and_a2a_never_become_user_corrections(tmp_path):
    _, sessions, path = rollout(tmp_path / "child", child=True)
    assert read_turn(path, sessions, "session", "turn", "standalone", digest(PROMPT.encode())).state == "excluded"
    text = "[traycer:agent-message] from agent\n\n" + PROMPT
    _, sessions, path = rollout(tmp_path / "a2a", runtime="traycer", text=text, a2a=True)
    assert read_turn(path, sessions, "session", "turn", "traycer-managed", digest(text.encode())).state == "excluded"
    _, sessions, path = rollout(tmp_path / "gui", runtime="traycer")
    assert read_turn(path, sessions, "session", "turn", "traycer-managed", digest(PROMPT.encode())).state == "confirmed"


def test_hook_keeps_bounded_metadata_and_excludes_evaluation(tmp_path):
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": "session", "turn_id": "turn",
               "cwd": str(tmp_path), "prompt": "raw text sk-proj-1234567890abcdefg"}
    result = from_hook(payload, "standalone", "ambient", {})
    assert "raw text" not in result.text and result.prompt_hash == digest(payload["prompt"].encode())
    assert from_hook(payload, "standalone", "ambient", {"PORTABLE_SKILL_EVALUATION":"1"}) is None
    assert from_hook(payload | {"hook_event_name":"SessionStart"}, "standalone", "ambient", {}) is None
    assert from_hook(payload | {"hook_event_name":"Stop", "agent_id":"child-1"},
                     "standalone", "ambient", {}).kind == "child"


@pytest.mark.parametrize(("scenario", "expected"), [
    ("traycer-host-support", "confirmed"),
    ("foreign-workspace", "excluded"),
    ("outside-command", "excluded"),
    ("registered-host-root", "excluded"),
    ("unrecognized-profile-path", "excluded"),
    ("standalone-host-root", "excluded"),
])
def test_traycer_support_root_preserves_project_scope(tmp_path, monkeypatch, scenario, expected):
    account = tmp_path / "account"
    host_root = account / ".traycer"
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    host_root.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: account))
    fixture = tmp_path / "fixture"
    is_traycer = scenario != "standalone-host-root"
    supported = scenario != "unrecognized-profile-path"
    sessions = host_root / "host" / "harness-accounts" / "codex" / "profile" / "sessions" if supported else None
    extra = foreign if scenario == "foreign-workspace" else host_root
    command = host_root if scenario == "outside-command" else fixture / "project"
    root, sessions, transcript = rollout(fixture, runtime="traycer" if is_traycer else "cli",
                                         sessions=sessions, extra_roots=[extra], command_cwd=command)
    store = Store(tmp_path / "state")
    store.register("p", root)
    if scenario == "registered-host-root":
        store.register("separate", host_root)
    surface = "traycer-managed" if is_traycer else "standalone"
    store.bind("p", "codex", surface, "profile", sessions)
    store.ingest(Event(str(root), "codex", surface, "profile", "session", "turn", "input",
                       transcript=str(transcript), prompt_hash=digest(PROMPT.encode())))

    process(store, "p")

    assert store.work("p")[0]["state"] == expected


@pytest.mark.parametrize("basis", ["user-correction", "verified-fix"])
def test_traycer_extra_unregistered_roots_allow_only_human_correction(tmp_path, monkeypatch, basis):
    account = tmp_path / "account"
    support = account / ".traycer"
    support.mkdir(parents=True)
    foreign = tmp_path / "auxiliary-workspace"
    foreign.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: account))
    fixture = tmp_path / "fixture"
    prompt = "From now on, include source labels in document summaries."
    root, sessions, transcript = rollout(fixture, text=prompt, runtime="traycer",
                                         sessions=account / ".codex" / "sessions",
                                         extra_roots=[support, foreign], command_cwd=fixture / "project")
    store = Store(tmp_path / "state")
    store.register("p", root)
    store.bind("p", "codex", "traycer-ambient", "profile", sessions)
    def event(kind, **fields):
        return Event(str(root), "codex", "traycer-ambient", "profile", "session", "turn", kind,
                     transcript=str(transcript), **fields)

    store.ingest(annotate(event("input", prompt_hash=digest(prompt.encode())), prompt))
    stop = event("stop")
    store.ingest(stop)
    book = ReflectionBook(store)
    assert book.request("p", stop)
    ticket = book.ticket_for("p", stop)
    book.stage(ticket, root, {"skill": "summary-sources", "base": None,
                            "triggers": ["document summaries"], "procedure": "Include source labels.",
                            "verification": "Check for one source label per summary.", "basis": basis,
                            "evidence": prompt if basis == "user-correction" else "Three checks passed"})
    store.ingest(event("stop", active=True))

    assert bool(settle_reflections(store, "p")) is (basis == "user-correction")
    assert book.status("p")[0]["state"] == ("saved" if basis == "user-correction" else "discarded")


def test_shared_transcripts_preserve_explicit_managed_profile_identity(tmp_path, monkeypatch):
    account = tmp_path / "account"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: account))
    profiles = account / ".traycer" / "host" / "harness-accounts" / "codex"
    first = profiles / "first"
    second = profiles / "second"
    shared = account / ".codex" / "sessions"
    shared.mkdir(parents=True)
    root = tmp_path / "work"
    root.mkdir()
    store = Store(tmp_path / "state")
    store.register("p", root)
    # Emulate the shared sessions junction, including a pre-fix canonical binding.
    real_normalized = store_module.normalized
    monkeypatch.setattr(store_module, "normalized", lambda path:
                        real_normalized(shared) if Path(path) in (first / "sessions", second / "sessions")
                        else real_normalized(path))
    store.bind("p", "codex", "traycer-managed", "one", shared)
    store.bind("p", "codex", "traycer-managed", "one", first / "sessions")
    store.bind("p", "codex", "traycer-managed", "two", second / "sessions")
    with pytest.raises(ValueError, match="different transcript root"):
        store.bind("p", "codex", "traycer-managed", "one", second / "sessions")

    selection = locate_binding(store, {"cwd": str(root)}, {
        "TRAYCER_AGENT_ID": "test", "CODEX_HOME": str(first)})
    assert selection["profile"] == "one"
    assert selection["sessions"] == configured_path(first / "sessions")
