"""Exercise the scheduled optimizer and Codex wire format without a model call."""

import io
import json
from types import SimpleNamespace

import pytest

from portable_skill_learning import daily, optimizer_tasks as tasks, replay
from portable_skill_learning.trials import TrialBook
from test_optimizer import system


COUNTS = {"case-1": 2, "case-2": 6, "case-3": 3, "case-4": 5}


def _varied_rubrics(runtime, monkeypatch, *, broken=False):
    answer = runtime.answer

    def respond(request):
        if request.instructions == tasks.GENERATE:
            doc = json.loads(answer(request))
            for row, n in zip(doc["cases"], COUNTS.values()):
                row["questions"] = [f"Is detail {i} correct?" for i in range(n)]
            return json.dumps(doc)
        if request.instructions != tasks.JUDGE:
            return answer(request)
        doc = json.loads(answer(request))
        for key, pair in doc.items():
            for mark in pair.values():
                mark["scores"] = [True] * COUNTS[key]
        if broken:
            doc["case-2"]["B"]["scores"] = [True, False]
        return json.dumps(doc)

    monkeypatch.setattr(runtime, "answer", respond)


def test_daily_judges_use_blind_case_specific_contracts(system, monkeypatch):
    store, _, _, runtime, invoke = system
    _varied_rubrics(runtime, monkeypatch)
    invoke("--enable")
    result = daily.run_daily(store, "standalone", [], dry_run=False)
    assert result["state"] == "complete"
    assert len(runtime.calls) == 11
    assert result["projects"][0]["scores"]["initial"]["questions"] == 16
    assert all(req.output_schema is None for req in runtime.calls[:9])
    for req in runtime.calls[9:]:
        assert req.instructions == tasks.JUDGE
        assert json.loads(req.prompt)["score_counts"] == COUNTS
        schema = req.output_schema
        assert "baseline" not in json.dumps(schema) and "trial" not in json.dumps(schema)
        assert set(schema["required"]) == set(schema["properties"]) == set(COUNTS)
        assert schema["additionalProperties"] is False
        for key, n in COUNTS.items():
            pair = schema["properties"][key]
            assert set(pair["required"]) == set(pair["properties"]) == {"A", "B"}
            assert pair["additionalProperties"] is False
            for mark in pair["properties"].values():
                assert set(mark["required"]) == set(mark["properties"]) == {"scores", "preserved"}
                assert mark["additionalProperties"] is False
                assert mark["properties"]["preserved"] == {"type": "boolean"}
                assert mark["properties"]["scores"] == {
                    "type": "array", "items": {"type": "boolean"}, "minItems": n, "maxItems": n,
                }


def test_bad_tenth_call_stops_without_scoring_or_automatic_retry(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    invoke("--enable")
    with monkeypatch.context() as broken:
        _varied_rubrics(runtime, broken, broken=True)
        report = daily.run_daily(store, "standalone", [], dry_run=False)
    failed, = report["projects"]
    assert report["state"] == failed["state"] == "error"
    assert failed["stage"] == "initial-judge-1" and failed["calls"] == 10
    assert failed["reason"] == "Grader case-2.B.scores expected 6 booleans, got 2"
    assert failed["scores"] == {}
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM optimization_step WHERE stage LIKE '%judge%'").fetchone()
    assert TrialBook(store).active(project)[0]["current"] == trial
    again = daily.run_daily(store, "standalone", [], dry_run=False)
    assert again["projects"][0]["reason"] == "optimization-retry-required"
    assert len(runtime.calls) == 10
    # Retry explicitly with the same job and reuse only the valid earlier steps.
    _varied_rubrics(runtime, monkeypatch)
    result = invoke()
    assert result["state"] == "extend" and result["calls"] == 2
    assert result["total_calls"] == 12


@pytest.mark.parametrize(("field", "value", "location"), [
    ("scores", [True, 1], "scores[1]"),
    ("scores", [None, False], "scores[0]"),
    ("scores", ["private-answer", True], "scores[0]"),
    ("scores", {"private-answer": True}, "scores"),
    ("scores", [True, True, False], "scores"),
    ("preserved", 0, "preserved"),
    ("preserved", "private-answer", "preserved"),
    ("private-answer", True, "case-1.A"),
])
def test_reject_invalid_marks_without_echoing_content(field, value, location):
    pack = [{"id": "case-1", "questions": ["Question one?", "Question two?"]}]
    order = {"case-1": {"A": "trial", "B": "baseline"}}
    doc = {"case-1": {side: {"scores": [False, True], "preserved": True} for side in "AB"}}
    doc["case-1"]["A"][field] = value
    with pytest.raises(ValueError) as exc:
        tasks.scores(doc, pack, order)
    assert location in str(exc.value) and "private-answer" not in str(exc.value)


@pytest.mark.parametrize("structured", [False, True])
def test_codex_sends_schema_only_for_structured_requests(tmp_path, monkeypatch, structured):
    rows = [
        {"id": 1, "result": {}},
        {"id": 2, "result": {"account": {"type": "chatgpt"}}},
        {"id": 3, "result": {"thread": {"id": "t", "ephemeral": True},
                             "model": "fixture", "reasoningEffort": "medium"}},
        {"id": 4, "result": {"data": [{"name": "hooks", "enabled": False}]}},
        {"method": "item/completed", "params": {"threadId": "t",
            "item": {"type": "agentMessage", "text": "{}"}}},
        {"method": "turn/completed", "params": {"threadId": "t",
            "turn": {"status": "completed", "id": "done"}}},
    ]
    sent = []
    proc = SimpleNamespace(
        stdin=SimpleNamespace(write=lambda line: sent.append(json.loads(line)),
                              flush=lambda: None, close=lambda: None),
        stdout=io.StringIO("".join(json.dumps(row) + "\n" for row in rows)),
        wait=lambda timeout: 0,
    )
    monkeypatch.setattr(replay.shutil, "which", lambda _: "codex")
    monkeypatch.setattr(replay.subprocess, "Popen", lambda *args, **kwargs: proc)
    schema = {"type": "object", "properties": {}, "additionalProperties": False} if structured else None
    req = replay.ReplayInput(tmp_path, tmp_path, "test", (), "hash", None, "", "fixture",
                             "medium", 5, output_schema=schema)
    assert replay.run_codex(req)["text"] == "{}"
    turn, = [row["params"] for row in sent if row.get("method") == "turn/start"]
    if structured:
        assert turn["outputSchema"] == schema
    else:
        assert "outputSchema" not in turn
