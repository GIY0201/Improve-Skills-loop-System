from pathlib import Path

import pytest

from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook
from portable_skill_learning.worker import parse_correction


@pytest.fixture
def context(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = Store(tmp_path / "state")
    store.register("p", project)
    store.bind("p", "codex", "standalone", "ambient", tmp_path / "sessions")
    def work(turn):
        store.ingest(Event(str(project), "codex", "standalone", "ambient", "session", turn, "input"))
        return next(row for row in store.work("p") if row["turn"] == turn)
    return TrialBook(store), project, work


def lesson(**changes):
    return ({"skill":"brief", "trigger":"brief", "procedure":"Use a source line",
             "verification":"Check the source line", "artifact_hash":digest(b"source line")} | changes)


def test_first_trial_rolls_back_to_no_skill_without_erasing_read(context):
    book, _, work = context
    correction, related = work("a"), work("b")
    book.store.finish(correction, "confirmed", "native", "input-a")
    version = book.propose(correction, lesson())
    assert book.propose(correction, lesson()) == version
    assert book.pin(work("unrelated"), "compose a joke") == []
    pin, = book.pin(related, "write a brief")
    assert pin["version"] == version
    assert book.pin(related, "write a brief") == []
    receipt = book.read_pin("p", "codex", "session", "b", "brief")
    assert book.note_read(related, {"type":"CommandExecution", "status":"completed", "exit_code":0,
               "id":"call-1", "command":"skill-learning read-pin", "aggregated_output":receipt}) == 1
    assert book.rollback("p", "codex", "ambient", "brief") is None
    assert book.pin(work("c"), "write a brief") == []
    assert book.usages("p")[0]["kind"] == "read"
    assert book.version("p", version)["body"]


def test_modified_copy_falls_back_on_later_turn_and_keeps_existing_pin(context):
    book, _, work = context
    source, change = work("a"), work("b")
    book.store.finish(source, "confirmed", "native", "input-a")
    book.store.finish(change, "confirmed", "native", "input-b")
    base = book.propose(source, lesson())
    book.keep("p", "codex", "ambient", "brief", base)
    version = book.propose(change, lesson(procedure="Add a dated source line"))
    current = work("c")
    pin, = book.pin(current, "brief")
    assert pin["version"] == version
    assert book.note_read(current, {"type":"CommandExecution","status":"completed","exit_code":0,
                         "id":"claim","command":"Write-Output read","aggregated_output":"I read it."}) == 0
    Path(pin["path"]).write_text("external edit", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        book.read_pin("p", "codex", "session", "c", "brief")
    assert book.pin(current, "brief") == []
    assert book.pin(work("d"), "brief")[0]["version"] == base
    assert book.rollback("p", "codex", "ambient", "brief") == base


def test_nested_native_read_and_queued_candidate(context):
    book, _, work = context
    first, next_change = work("a"), work("b")
    for row in (first, next_change):
        book.store.finish(row, "confirmed", "native", "input-"+row["turn"])
    first_id = book.propose(first, lesson())
    second_id = book.propose(next_change, lesson(procedure="Changed"))
    related = work("c")
    assert book.pin(related, "brief")[0]["version"] == first_id
    record = {"type":"CommandExecution", "id":"nested-1", "status":"completed","exit_code":0,
              "command":"skill-learning read-pin",
              "aggregated_output":book.read_pin("p", "codex", "session", "c", "brief")}
    assert book.note_read(related, {"type":"McpToolCall", "status":"completed",
                                   "result":{"structured_content":{"item":record}}}) == 1
    assert book.note_read(related, record) == 0
    assert book.version("p", second_id)["id"] == second_id


def test_only_explicit_verified_correction_and_no_privacy_leak(context):
    _, project, _ = context
    (project/"verified.txt").write_bytes(b"SOURCE FIRST\n")
    text = ("SKILL CORRECTION brief\ntrigger: brief\nprocedure: Put the source first\n"
            "verification: verified.txt\nexpected: SOURCE FIRST")
    assert parse_correction(text, project)["artifact_hash"] == digest(b"SOURCE FIRST\n")
    assert parse_correction(text, project, proof_window=(0,1)) is None
    assert parse_correction(text.replace("\n"," | "), project) == parse_correction(text, project)
    assert parse_correction("please update my brief", project) is None
    assert parse_correction("[traycer:agent-message] test\n\n"+text, project) is None
    assert parse_correction(text.replace("SOURCE FIRST", "secret: mock-secret"), project) is None
    assert parse_correction(text.replace("verified.txt", "../verified.txt"), project) is None
