import json

import pytest

from portable_skill_learning.adapters import claude
from portable_skill_learning.adapters.codex import EVALUATION
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook
from portable_skill_learning.worker import process


def test_claude_prompt_repeats_and_late_transcript(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    sessions = tmp_path / "projects"
    sessions.mkdir()
    transcript = sessions / "session.jsonl"
    store = Store(tmp_path / "state")
    store.register("p", root)
    store.bind("p", "claude", "standalone", "ambient", sessions)
    common = {"cwd": str(root), "session_id": "session", "transcript_path": str(transcript)}

    def emit(name, prompt_id, **fields):
        payload = dict(common, hook_event_name=name, prompt_id=prompt_id, **fields)
        event = claude.from_hook(payload, "standalone", "ambient", {})
        assert claude.from_hook(payload, "standalone", "ambient", {EVALUATION: "1"}) is None
        assert store.ingest(event) == "stored"

    for turn in ("a", "b"):
        emit("UserPromptSubmit", turn, prompt="repeat")
        emit("Stop", turn, last_assistant_message="answer")
        emit("Stop", turn, last_assistant_message="answer", stop_hook_active=True)
    emit("SubagentStop", "child", agent_id="delegate", last_assistant_message="unrelated")
    assert process(store, "p")["confirmed"] == 0
    assert len(store.work("p")) == 2

    rows = []
    for turn in ("a", "b"):
        basis = {"cwd": str(root), "sessionId": "session", "isSidechain": False,
                 "timestamp": "2026-12-02T03:00:00Z"}
        rows.extend([dict(basis, type="user", promptSource="sdk", promptId=turn, uuid=f"user-{turn}",
                          message={"role": "user", "content": "repeat"}),
                     dict(basis, type="user", promptId=turn, uuid=f"tool-result-{turn}",
                          message={"role": "user", "content": [{"type": "tool_result"}]}),
                     dict(basis, type="assistant", message={"role": "assistant",
                          "model": "claude-sonnet-5-5" if turn == "b" else None,
                          "stop_reason": "end_turn", "content": [{"type": "text", "text": "answer"}]}),
                     dict(basis, type="system", subtype="stop_hook_summary", preventedContinuation=False)])
    transcript.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert process(store, "p")["confirmed"] == 2
    assert [row["input_id"] for row in store.work("p")] == ["user-a", "user-b"]
    assert "model unverified" in store.work("p")[0]["reason"]
    assert claude.read_turn(transcript, root, "session", "a", "standalone",
                            digest(b"repeat"), {digest(b"answer")}).state == "observed"


def test_cross_tool_reuse_and_rollback_preserve_version(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    store = Store(tmp_path / "state")
    store.register("p", root)
    for tool in ("claude", "codex"):
        store.bind("p", tool, "standalone", "ambient", tmp_path / tool)
        store.ingest(Event(str(root), tool, "standalone", "ambient", "session", "turn", "input"))
    book = TrialBook(store)
    source, target = store.work("p")
    store.finish(source, "confirmed", "native Claude", "user")
    version = book.propose(source, {"skill": "brief", "trigger": "brief", "procedure": "Show sources",
                                   "verification": "Check source", "artifact_hash": digest(b"fixture")})
    with pytest.raises(ValueError, match="compatibility"):
        book.activate("p", "codex", "ambient", "brief", version)
    book.activate("p", "codex", "ambient", "brief", version, compatible=True)
    assert book.pin(target, "write a brief")[0]["version"] == version
    assert book.rollback("p", "codex", "ambient", "brief") is None
    assert book.version("p", version)["tool"] == "claude"


@pytest.mark.parametrize("project_settings", (False, True))
def test_claude_settings_only_bind_the_matching_surface(tmp_path, monkeypatch, project_settings):
    root = tmp_path / "with space"
    root.mkdir()
    home = tmp_path / "home"
    managed = tmp_path / "managed"
    monkeypatch.setattr(claude.Path, "home", lambda: home)
    store = Store(tmp_path / "state")
    store.register("p", root)
    store.bind("p", "claude", "standalone", "local", home / ".claude" / "projects")
    store.bind("p", "claude", "traycer-ambient", "ambient", home / ".claude" / "projects")
    store.bind("p", "claude", "traycer-managed", "managed", managed / "projects")
    payload = {"cwd": str(root)}
    assert claude.locate_binding(store, payload, {})["profile"] == "local"
    assert claude.locate_binding(store, payload, {"TRAYCER_AGENT_ID": "test"})["profile"] == "ambient"
    assert claude.locate_binding(store, payload, {"TRAYCER_AGENT_ID": "test",
                                                 "CLAUDE_CONFIG_DIR": str(managed)})["profile"] == "managed"
    assert claude.locate_binding(store, payload, {"CLAUDE_CONFIG_DIR": str(managed)}) is None

    path = claude.install_hooks(store, root, project_settings=project_settings)
    assert path.name == ("settings.json" if project_settings else "settings.local.json")
    assert set(json.loads(path.read_bytes())["hooks"]) == set(claude.EVENTS)
    assert claude.install_hooks(store, root, project_settings=project_settings) == path
    path.write_text('{"other_setting": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="existing Claude"):
        claude.install_hooks(store, root, project_settings=project_settings)
    with pytest.raises(ValueError, match="outside this package"):
        claude.uninstall_hooks(store, root, project_settings=project_settings)
    assert json.loads(path.read_bytes()) == {"other_setting": True}


def test_claude_interim_stop_does_not_confirm_or_count_child(tmp_path):
    transcript = tmp_path / "session.jsonl"
    common = {"sessionId": "session", "cwd": str(tmp_path)}
    rows = [
        dict(common, type="user", uuid="input", promptId="turn", promptSource="sdk",
             message={"content": "repeat"}),
        dict(common, type="assistant", message={"content": "middle", "stop_reason": "end_turn"}),
        dict(common, type="system", subtype="stop_hook_summary", preventedContinuation=True),
        dict(common, type="assistant", isSidechain=True,
             message={"content": "child", "stop_reason": "end_turn"}),
    ]

    def read(*responses):
        transcript.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return claude.read_turn(transcript, tmp_path, "session", "turn", "standalone",
                                digest(b"repeat"), {digest(text.encode()) for text in responses})

    assert read("middle", "child").state == "observed"
    rows.extend([
        dict(common, type="assistant", message={"content": "final", "stop_reason": "end_turn"}),
        dict(common, type="system", subtype="stop_hook_summary", preventedContinuation=False),
    ])
    assert read("middle", "child").state == "observed"
    assert read("middle", "final").state == "confirmed"
