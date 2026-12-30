"""Delayed native reads in long transcripts must not manufacture learning evidence."""

from copy import deepcopy
import io
import json
import sys

import pytest

from portable_skill_learning import cli, daily, worker
from portable_skill_learning.adapters import antigravity, claude, codex
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook
from test_adapter_contract import rollout
from test_antigravity import CONVERSATION, _input, _write
from test_trial_lifecycle import lesson


def notice(n):
    return (f'[Shell "brief {n}" exited (code 0) — system-delivered notification, not a user message. '
            "Keep going with your current work.]\n<shell-output>done</shell-output>")


def seed(tmp_path, root, sessions, tool, surface):
    store = Store(tmp_path / "state")
    store.register("p", root)
    store.bind("p", tool, surface, "ambient", sessions)
    store.bind("p", "codex", "standalone", "fixture", tmp_path / "training")
    store.ingest(Event(str(root), "codex", "standalone", "fixture", "first", "source", "input"))
    source, = store.work("p")
    store.finish(source, "confirmed", "source", "input-1")
    book = TrialBook(store)
    version = book.propose(source, lesson())
    book.activate("p", tool, "ambient", "brief", version, compatible=True)
    return store, book


def transcript(tmp_path, monkeypatch, *, human=True, count=1, historical=False):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    sessions = tmp_path / ".codex" / "sessions"
    text = "write a brief" if human else notice(0)
    root, _, path = rollout(tmp_path, runtime="traycer", sessions=sessions, text=text,
                            extra_roots=[tmp_path / ".traycer"])
    store, book = seed(tmp_path, root, sessions, "codex", "traycer-ambient")

    def observe(prompt):
        assert store.ingest(Event(str(root), "codex", "traycer-ambient", "ambient", "session",
                                  "turn", "input", transcript=str(path),
                                  prompt_hash=digest(prompt.encode()))) == "stored"

    observe(text)
    work = next(row for row in store.work("p") if row["turn"] == "turn")
    assert book.pin(work, text)
    output = book.read_pin("p", "codex", "session", "turn", "brief")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for n in range(1, count + 1):
        a, b = deepcopy(rows[3:5])
        a["payload"]["content"][0]["text"] = notice(n)
        b["payload"]["item"]["content"][0]["text"] = notice(n)
        b["payload"]["item"]["id"] = f"notice-{n}"
        rows[-1:-1] = [a, b]
        if historical and n <= 2:
            observe(notice(n))
    cmd = {"type": "CommandExecution", "id": "read-1", "cwd": root.as_uri(), "status": "completed",
           "exit_code": 0, "command": "skill-learning read-pin", "aggregated_output": output}
    rows.insert(-1, {"type": "event_msg", "payload": dict(rows[4]["payload"], item=cmd)})
    return store, book, path, rows, cmd


@pytest.mark.parametrize("human,count,historical", [(True, 21, False), (True, 21, True), (False, 161, True)])
def test_long_turn_read_only_never_promotes_and_does_not_duplicate(tmp_path, monkeypatch, human, count, historical):
    store, book, path, rows, _ = transcript(tmp_path, monkeypatch, human=human, count=count, historical=historical)
    _write(path, *rows[:-1])
    assert worker.reconcile_usage(store, "p") == 0
    _write(path, *rows)
    stats = worker.process(store, "p")
    assert stats["reads"] == 1 and not stats["proposals"]
    work = next(row for row in store.work("p") if row["turn"] == "turn")
    assert work["state"] == "observed" and work["input_id"] is None
    assert worker.process(store, "p")["reads"] == worker.reconcile_usage(store, "p") == 0
    assert [row["kind"] for row in book.usages("p")] == ["read"]


def test_daily_reconciles_large_pinned_turn_without_rerunning_learning_or_evaluation(tmp_path, monkeypatch):
    store, book, path, rows, _ = transcript(tmp_path, monkeypatch, count=21)
    padding = {"type": "response_item", "payload": {"role": "assistant", "text": "a" * 65536}}
    _write(path, *rows[:-2], *([padding] * 130), *rows[-2:])
    before = store.work("p")
    monkeypatch.setattr(daily.install, "connected_tools", lambda *args: {"codex"})
    monkeypatch.setattr(daily, "run_review", lambda *a, **kw: pytest.fail("unexpected review"))
    assert daily.run_daily(store, "ambient", [], dry_run=True)["projects"][0]["reads_recorded"] == 0
    assert not book.usages("p")
    report = daily.run_daily(store, "ambient", [], dry_run=False)
    assert report["projects"][0]["reads_recorded"] == 1 and report["attempted_reviews"] == 0
    assert store.work("p") == before
    assert daily.run_daily(store, "ambient", [], dry_run=False)["projects"][0]["reads_recorded"] == 0


@pytest.mark.parametrize("problem", ["agent", "child", "two-people", "client", "missing", "aborted", "late",
                                     "duplicate", "other-root", "body", "nonce", "status", "mismatch", "nested"])
def test_shell_noise_cannot_weaken_receipt_binding(tmp_path, monkeypatch, problem):
    store, book, path, rows, cmd = transcript(tmp_path, monkeypatch)
    item = rows[6]["payload"]["item"]
    if problem in ("agent", "two-people"):
        text = "[traycer:agent-message] brief" if problem == "agent" else "additional input"
        item["content"][0]["text"] = text
        rows[5]["payload"]["content"][0]["text"] = text
        a, b = deepcopy(rows[5:7])
        a["payload"]["content"][0]["text"] = b["payload"]["item"]["content"][0]["text"] = notice(2)
        b["payload"]["item"]["id"] = "notice-2"
        rows[-2:-2] = [a, b]
    elif problem == "child":
        rows[1]["payload"]["turn_attribution"]["parent_turn_id"] = "parent"
    elif problem == "client":
        item["client_id"] = "injected"
    elif problem == "missing":
        rows.pop(5)
    elif problem == "aborted":
        rows[-1]["payload"]["type"] = "turn_aborted"
    elif problem == "late":
        rows[-1], rows[-2] = rows[-2], rows[-1]
    elif problem == "duplicate":
        item["id"] = "input-id"
    elif problem in ("other-root", "nested"):
        cmd["cwd"] = tmp_path.as_uri()
        if problem == "nested":
            rows[-2]["payload"]["item"] = {"type": "McpToolCall", "status": "completed",
                                           "result": {"structured_content": {"item": cmd}}}
    elif problem == "body":
        cmd["aggregated_output"] = cmd["aggregated_output"].replace("\nEND_", "tamper\nEND_")
    elif problem == "nonce":
        cmd["aggregated_output"] = "PORTABLE_SKILL_READ " + "0"*32 + " " + cmd["aggregated_output"].split(" ", 2)[2]
    elif problem == "status":
        cmd["exit_code"] = 1
    else:
        item["content"][0]["text"] = notice(8)
    _write(path, *rows)
    assert worker.reconcile_usage(store, "p") == 0
    assert not book.usages("p")


@pytest.mark.parametrize("adapter", [codex, claude])
def test_shell_notification_never_pins_or_enters_input_history(tmp_path, monkeypatch, adapter):
    store = Store(tmp_path / "state")
    payload = {"cwd": str(tmp_path), "session_id": "session", "turn_id": "turn", "prompt_id": "turn",
               "hook_event_name": "UserPromptSubmit", "prompt": notice(1)}
    monkeypatch.setattr(adapter, "locate_binding", lambda *_: {"project": "p", "profile": "ambient",
                                                             "surface": "traycer-ambient"})
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    monkeypatch.setattr(store, "ingest", lambda *a, **kw: pytest.fail("notification ingested"))
    assert cli._hook(store, adapter) == {}
    assert antigravity._input(_input(0, notice(1))) is None


def test_claude_tool_results_with_source_do_not_split_the_prompt(tmp_path):
    sessions = tmp_path / "projects"
    sessions.mkdir()
    path = sessions / "session.jsonl"
    store, book = seed(tmp_path, tmp_path, sessions, "claude", "standalone")
    for kind in ("input", "stop"):
        store.ingest(Event(str(tmp_path), "claude", "standalone", "ambient", "session", "turn", kind,
                           transcript=str(path), prompt_hash=digest(b"brief"),
                           detail_hash=digest(b"done") if kind == "stop" else ""))
    work = next(row for row in store.work("p") if row["turn"] == "turn")
    pin, = book.pin(work, "brief")
    body = book.version("p", pin["version"])["body"]
    lines = "\n".join(f"{i}\t{line}" for i, line in enumerate(body.splitlines(), 1))
    common = dict(sessionId="session", cwd=str(tmp_path), isSidechain=False)
    user = dict(common, type="user", promptSource="sdk", promptId="turn", uuid="prompt", message={"content": "brief"})
    rows = [user]
    for i in range(160):
        call = {"type": "tool_use", "name": "Read", "id": f"call-{i}",
                "input": {"file_path": pin["path"] if i == 159 else str(tmp_path / "unrelated")}}
        result = {"type": "tool_result", "tool_use_id": call["id"], "content": lines}
        rows += [dict(common, type="assistant", message={"content": [call]}),
                 dict(user, uuid=f"result-{i}", message={"content": [result]})]
    rows += [dict(common, type="assistant", message={"content": "done", "stop_reason": "end_turn"}),
             dict(common, type="system", subtype="stop_hook_summary", preventedContinuation=False)]
    _write(path, *rows, user)
    assert worker.reconcile_usage(store, "p") == 0
    _write(path, *rows[:-3], dict(rows[-3], promptId="someone-else"), *rows[-2:])
    assert worker.reconcile_usage(store, "p") == 0
    _write(path, *rows[:-3], *rows[-2:], rows[-3])
    assert worker.reconcile_usage(store, "p") == 0
    _write(path, *rows)
    assert worker.reconcile_usage(store, "p") == 1
    assert worker.reconcile_usage(store, "p") == 0


@pytest.mark.parametrize("surface", ["standalone", "standalone-app"])
def test_antigravity_full_native_file_read_after_many_steps(tmp_path, surface):
    sessions = tmp_path / "brain"
    path = sessions.joinpath(CONVERSATION, *antigravity.TRANSCRIPT)
    path.parent.mkdir(parents=True)
    store, book = seed(tmp_path, tmp_path, sessions, "antigravity", surface)
    payload = dict(hookEventName="PreInvocation", cwd=str(tmp_path), workspacePaths=[str(tmp_path)],
                   conversationId=CONVERSATION, transcriptPath=str(path), lastUserInput="brief", initialNumSteps=1)
    first = _input(0, "brief")
    _write(path, first)
    notice = antigravity.capture(store, payload)["injectSteps"][0]
    pinned = notice["systemMessage"]["systemMessage"].splitlines()[-1].removeprefix("brief: ")
    with open(pinned, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    body = "\n".join(f"{i}: {line}" for i, line in enumerate(lines, 1))
    rows = [first, *(dict(step_index=i, type="GENERIC", source="MODEL", status="DONE") for i in range(1, 161))]
    rows.append(dict(step_index=161, type="PLANNER_RESPONSE", source="MODEL", status="DONE",
                     tool_calls=[dict(name="read_file", args={"Path": pinned})]))
    result = dict(step_index=162, type="GENERIC", source="MODEL", status="DONE",
                  content=f"Showing lines 1-{len(lines)} of {len(lines)}\n{body}")
    _write(path, *rows, dict(result, content=result["content"] + " edited"))
    assert worker.reconcile_usage(store, "p") == 0
    _write(path, *rows, result, _input(163))
    assert worker.reconcile_usage(store, "p") == 1
    assert worker.reconcile_usage(store, "p") == 0
