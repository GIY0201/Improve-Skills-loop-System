import io
import json
import re
import sys

import pytest

from portable_skill_learning import cli
from portable_skill_learning.adapters import claude, codex
from portable_skill_learning.reflection import ReflectionBook, supports_evidence
from portable_skill_learning.replay import ReplayBook
from portable_skill_learning.store import Store, digest
from portable_skill_learning.trials import TrialBook
from portable_skill_learning.worker import settle_reflections

CORRECTION = "앞으로 자료 요약을 쓸 때 제목 바로 아래 출처 한 줄을 넣어 줘."


@pytest.fixture
def scope(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    store = Store(tmp_path / "state")
    store.register("p", root)
    claude_home = tmp_path / "claude"
    sessions = claude_home / "projects"
    sessions.mkdir(parents=True)
    transcript = sessions / "session.jsonl"
    codex_home = tmp_path / "codex"
    store.bind("p", "claude", "standalone", "writer", sessions)
    store.bind("p", "codex", "standalone", "reader", codex_home / "sessions")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.delenv("TRAYCER_AGENT_ID", raising=False)
    monkeypatch.delenv(codex.EVALUATION, raising=False)
    monkeypatch.chdir(root)
    return store, root, transcript


def _hook(store, monkeypatch, adapter, payload):
    raw = json.dumps(payload, ensure_ascii=False).encode()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8"))
    return cli._hook(store, adapter)


def _claude(scope, monkeypatch, event, *, turn="turn", **fields):
    store, root, transcript = scope
    return _hook(store, monkeypatch, claude, dict(cwd=str(root), session_id="session", prompt_id=turn,
                 hook_event_name=event, transcript_path=str(transcript), **fields))


def _transcript(scope, *, answer="understood", stopped=True, prompt=CORRECTION, tools=(), turn="turn", append=False):
    _, root, file = scope
    common = {"cwd": str(root), "sessionId": "session", "isSidechain": False}
    rows = [dict(common, type="user", promptSource="sdk", promptId=turn, uuid=f"input-{turn}",
                 message={"role": "user", "content": prompt}),
            *[dict(common, **row) for row in tools],
            dict(common, type="assistant", message={"stop_reason": "end_turn", "content": answer}),
            dict(common, type="system", subtype="stop_hook_summary", preventedContinuation=not stopped)]
    with file.open("a" if append else "w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def _draft(evidence=CORRECTION):
    return {"skill": "source-summary", "base": None, "triggers": ["자료 요약", "document summary"],
            "procedure": "Include one source line below the title.",
            "verification": "Check the line directly below the title.", "basis": "user-correction",
            "evidence": evidence}


def _ticket(scope, monkeypatch):
    _claude(scope, monkeypatch, "UserPromptSubmit", prompt=CORRECTION)
    _transcript(scope)
    output = _claude(scope, monkeypatch, "Stop", last_assistant_message="understood")
    assert output["decision"] == "block"
    return re.search(r"\blearn ([a-f0-9]{32})\b", output["reason"])[1]


def test_real_hook_loop_defers_publication_until_terminal_stop(scope, monkeypatch):
    store, root, _ = scope
    ticket = _ticket(scope, monkeypatch)
    draft = _draft()
    launched = []
    monkeypatch.setattr(cli, "launch_settlement", lambda _, value: launched.append(value))
    payload = ["learn", ticket, "--proposal", draft["skill"], "new", draft["basis"], draft["procedure"],
               draft["verification"], draft["evidence"], "--trigger", draft["triggers"][0],
               "--trigger", draft["triggers"][1]]
    assert cli._dispatch(cli._parser().parse_args(payload), store) == {"state": "staged"}
    assert launched == [ticket]
    assert CORRECTION not in ReflectionBook(store).pending("p")[0]["draft"]
    # The initial Stop can have a native end_turn record even when the model continued.
    assert settle_reflections(store, "p") == []
    assert not TrialBook(store).active("p")
    assert _claude(scope, monkeypatch, "Stop", last_assistant_message="understood") == {}
    assert _claude(scope, monkeypatch, "Stop", last_assistant_message="final", stop_hook_active=True) == {}
    _transcript(scope, answer="final")

    # The next Codex request reconciles the already staged lesson and pins it automatically.
    hint = _hook(store, monkeypatch, codex, {"hook_event_name": "UserPromptSubmit",
                 "session_id": "codex-session", "turn_id": "codex-turn", "cwd": str(root),
                 "prompt": "Please write a document summary"})
    assert "read-pin" in hint["hookSpecificOutput"]["additionalContext"]
    book = TrialBook(store)
    versions = {item["current"] for item in book.active("p")}
    version, = versions
    pin = book.read_pin("p", "codex", "codex-session", "codex-turn", "source-summary")
    assert draft["procedure"] in pin and CORRECTION not in pin
    assert ReflectionBook(store).status("p")[0]["version"] == version
    assert not ReflectionBook(store).pending("p")
    assert all(CORRECTION not in row["payload"] for row in store.observations("p"))


def test_invalid_or_unverified_proposal_is_discarded(scope, monkeypatch, tmp_path):
    store, root, _ = scope
    ticket = _ticket(scope, monkeypatch)
    book = ReflectionBook(store)
    with pytest.raises(ValueError, match="project root"):
        book.stage(ticket, tmp_path, _draft())
    with pytest.raises(ValueError, match="credentials"):
        book.stage(ticket, root, _draft() | {"procedure": "api_key: sk-proj-example123456789"})
    book.stage(ticket, root, _draft("I did not actually say this."))
    with pytest.raises(ValueError, match="ticket"):
        book.stage(ticket, root, _draft())
    _claude(scope, monkeypatch, "Stop", last_assistant_message="understood", stop_hook_active=True)
    assert not settle_reflections(store, "p")
    status, = book.status("p")
    assert (status["state"], status["reason"]) == ("discarded", "evidence-not-verified")
    with store.connection() as db:
        assert db.execute("SELECT draft FROM reflection").fetchone()[0] is None
    assert not TrialBook(store).active("p")


def test_legacy_discard_does_not_invent_a_reason(scope, monkeypatch):
    store, root, _ = scope
    ticket = _ticket(scope, monkeypatch)
    book = ReflectionBook(store)
    book.stage(ticket, root, _draft())
    with store.connection(write=True) as db:
        db.execute("DROP TABLE reflection_discard")
        db.execute("UPDATE reflection SET state='discarded',draft=NULL")
    assert book.status("p")[0]["reason"] is None


@pytest.mark.parametrize("command,code,accepted", [
    ("python -m pytest", 0, True),
    (["python", "-m", "pytest"], 0, True),
    (["python", "-m", "pytest"], 1, False),
    (["python", "-m", "pytest"], False, False),
    (["python", "-m", "portable_skill_learning.cli", "learn"], 0, False),
    (["/bin/zsh", "-lc", "skill-learning work --project ."], 0, False),
    (["echo", "PORTABLE_SKILL_DRAFT"], 0, False),
    ([], 0, False),
    (["", "pytest"], 0, False),
    (["python", None], 0, False),
    (None, 0, False),
])
def test_verified_fix_checks_the_whole_native_command(command, code, accepted):
    output = "Three checks passed"
    draft = {"basis": "verified-fix", "evidence_hash": digest(output.encode()), "evidence_length": len(output)}
    item = {"type": "CommandExecution", "command": command, "status": "completed",
            "exitCode": code, "aggregatedOutput": output}
    record = codex.NativeTurn("confirmed", "test", reads=(item,))
    assert supports_evidence(record, draft) is accepted


def test_three_ordinary_inputs_trigger_review_without_reserved_words(scope, monkeypatch):
    store, root, transcript = scope

    def event(name, turn, **fields):
        return _hook(store, monkeypatch, claude, dict(cwd=str(root), session_id="session", prompt_id=turn,
                     hook_event_name=name, transcript_path=str(transcript), **fields))

    for turn in ("first", "second", "third"):
        assert event("UserPromptSubmit", turn, prompt="Can you revise the report?") == {}
        result = event("Stop", turn, last_assistant_message="I revised the report")
        assert (result.get("decision") == "block") == (turn == "third")
    assert "end without writing a review report" in result["reason"]
    assert event("Stop", "third", last_assistant_message="I revised the report", stop_hook_active=True) == {}
    assert ReflectionBook(store).status("p")[0]["state"] == "no-proposal"
    assert event("UserPromptSubmit", "child", prompt="Agent message from test (agent abcd)") == {}
    assert event("Stop", "child", last_assistant_message="temporary reply") == {}


def test_earlier_correction_and_current_turn_are_both_excluded_from_holdout(scope, monkeypatch, tmp_path):
    store, root, _ = scope
    earlier = "Put one source below each heading."
    _claude(scope, monkeypatch, "UserPromptSubmit", prompt=earlier)
    _claude(scope, monkeypatch, "Stop", last_assistant_message="understood")
    _transcript(scope, prompt=earlier)

    prompt = "Always apply that rule to the brief."
    _claude(scope, monkeypatch, "UserPromptSubmit", turn="later", prompt=prompt)
    result = _claude(scope, monkeypatch, "Stop", turn="later", last_assistant_message="checking")
    ticket = re.search(r"\blearn ([a-f0-9]{32})\b", result["reason"])[1]
    ReflectionBook(store).stage(ticket, root, _draft(earlier))
    _claude(scope, monkeypatch, "Stop", turn="later", last_assistant_message="final", stop_hook_active=True)
    _transcript(scope, prompt=prompt, answer="final", turn="later", append=True)
    trial, = settle_reflections(store, "p")
    manifest = tmp_path / "review.json"
    manifest.write_text(json.dumps({"trial": trial, "model": "fixture", "effort": "low", "cases": [
        {"id": f"case-{i}", "prompt": text, "rubric": "Check sources", "materials": {}}
        for i, text in enumerate((earlier, prompt))
    ]}), encoding="utf-8")
    result = ReplayBook(store).review("p", "reader", "source-summary", "round", manifest,
                                     runner=lambda _: pytest.fail("Training input reached the model"))
    assert len(result["missing"]) == 4
    assert {item["reason"] for item in result["missing"]} == {"fixture overlaps with correction evidence"}


@pytest.mark.parametrize("check_failed", [False, True])
def test_tool_activity_can_discover_a_verified_fix(scope, monkeypatch, check_failed):
    store, root, _ = scope
    prompt = "Please fix the summary parser."
    _claude(scope, monkeypatch, "UserPromptSubmit", prompt=prompt)
    for index in range(6):
        _claude(scope, monkeypatch, "PostToolUse", tool_use_id=f"call-{index}")
    output = _claude(scope, monkeypatch, "Stop", last_assistant_message="understood")
    ticket = re.search(r"\blearn ([a-f0-9]{32})\b", output["reason"])[1]
    result = "3 passed in 0.12s"
    ReflectionBook(store).stage(ticket, root, _draft(result) | {"basis": "verified-fix"})
    check = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "call-5",
                 "name": "Bash", "input": {"command": "python -m pytest"}}]}}
    check_result = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call-5",
                       "is_error": check_failed, "content": result}]}}
    _claude(scope, monkeypatch, "Stop", last_assistant_message="final", stop_hook_active=True)
    _transcript(scope, prompt=prompt, answer="final", tools=(check, check_result))

    assert bool(settle_reflections(store, "p")) is (not check_failed)
