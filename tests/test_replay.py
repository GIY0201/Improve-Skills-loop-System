import json
import xml.etree.ElementTree as ET
from datetime import datetime

import pytest

from portable_skill_learning.adapters.codex import EVALUATION, from_hook
from portable_skill_learning.cli import _dispatch, _parser
from portable_skill_learning.replay import ReplayBook, ReplayError, _eval_env
from portable_skill_learning.schedule import NAMESPACE, task_name, task_xml
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook


def setup(tmp_path):
    project = tmp_path / "work"
    project.mkdir()
    store = Store(tmp_path / "state")
    store.register("p", project)
    store.bind("p", "codex", "standalone", "ambient", tmp_path / "profile/sessions")
    store.ingest(Event(str(project),"codex","standalone","ambient","session","turn","input"))
    source = store.work("p")[0]
    store.finish(source,"confirmed","native","input")
    trial = TrialBook(store).propose(source, {"skill":"brief","trigger":"brief","procedure":"Include source",
        "verification":"Look for source line","artifact_hash":digest(b"training source")})
    material = tmp_path / "material.txt"
    material.write_bytes(b"holdout material")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"trial":trial,"model":"gpt-6.2-sol","effort":"low",
        "cases":[{"id":"one","prompt":"Produce a brief","rubric":"Check factual statements",
                  "materials":{"material.txt":digest(b"holdout material")}}]}), encoding="utf-8")
    return store, project, material, manifest


def test_isolation_recovery_and_one_pair(tmp_path):
    store, project, material, manifest = setup(tmp_path)
    seen = []
    def runner(request):
        seen.append(request)
        assert request.evaluation and request.cwd != project and store.route(request.cwd) is None
        assert from_hook({"hook_event_name":"Stop"}, "standalone", "ambient", {EVALUATION:"1"}) is None
        if request.version and len(seen) == 2:
            raise ReplayError("timeout")
        return {"status":"completed","text":"source text","model":request.model,"effort":request.effort,
                "tools":[],"hooks_disabled":True,"evaluation_marker":True,"runtime_id":"runtime-id"}
    book = ReplayBook(store)
    partial = book.review("p","ambient","brief","r1",manifest,runner=runner)
    assert partial["status"] == "partial" and len(partial["completed"]) == 1
    assert partial["missing"][0]["reason"] == "timeout"
    done = book.review("p","ambient","brief","r1",manifest,runner=runner)
    assert done["status"] == "extend" and len(done["completed"]) == 2
    assert len(seen) == 3 and seen[0].input_hash == seen[-1].input_hash
    assert seen[0].cwd != seen[-1].cwd and seen[0].materials == seen[-1].materials
    assert len(store.work("p")) == 1
    assert material.read_bytes() == b"holdout material"


def test_missing_file_and_invalid_evidence_are_partial(tmp_path):
    store, _, material, manifest = setup(tmp_path)
    material.unlink()
    book = ReplayBook(store)
    missing = book.review("p","ambient","brief","r1",manifest,runner=lambda _: pytest.fail("ran missing input"))
    assert len(missing["completed"]) == 0 and missing["missing"][0]["reason"] == "missing material"
    material.write_bytes(b"holdout material")
    result = book.review("p","ambient","brief","r1",manifest,
                         runner=lambda _: {"status":"completed","text":"false approval"})
    assert result["status"] == "partial"
    assert not result["completed"]


def test_wrong_auth_is_not_replaced_or_scored(tmp_path):
    store, _, _, manifest = setup(tmp_path)
    def runner(_):
        raise ReplayError("authorization required")
    book = ReplayBook(store)
    result = book.review("p","ambient","brief","r1",manifest,runner=runner)
    assert result["status"] == "partial" and not result["completed"]
    assert {entry["reason"] for entry in result["missing"]} == {"authorization required"}


def test_doctor_distinguishes_attempted_comparison_failures(tmp_path, monkeypatch):
    store, project, material, manifest = setup(tmp_path)
    def invoke(command, *args):
        return _dispatch(_parser().parse_args([command, "--project", str(project), *args]), store)

    def state():
        return invoke("doctor", "--surface", "standalone")["connections"][0]["states"]["compare"]

    assert state() == {"state": "untested", "label": "미검증", "evidence": None}
    store.ingest(Event(str(project), "codex", "standalone", "ambient", "session", "unresolved", "input"))
    invoke("work")
    collected = invoke("doctor", "--surface", "standalone")["connections"][0]["states"]["collect"]
    assert collected["label"] == "증거 부족" and "unique input" in collected["evidence"]
    store.set_capability("p", "codex", "standalone", "ambient", "collect", "passed", "native receipt")
    invoke("work")
    collected = invoke("doctor", "--surface", "standalone")["connections"][0]["states"]["collect"]
    assert collected["state"] == "passed" and collected["evidence"] == "native receipt"
    arguments = ("--profile", "ambient", "--skill", "brief", "--round", "r1", "--manifest", str(manifest))
    original = material.read_bytes()
    material.unlink()
    report = invoke("review", *arguments)
    assert report["label"] == "부분 보고"
    assert state()["label"] == "증거 부족" and "missing material" in state()["evidence"]

    def blocked(_):
        raise ReplayError("authorization required")

    material.write_bytes(original)
    monkeypatch.setattr("portable_skill_learning.replay.run_codex", blocked)
    assert invoke("review", *arguments)["id"] == report["id"]
    assert state()["label"] == "권한 보류"


@pytest.mark.parametrize(("scenario", "verdict", "label"), [
    ("improved", "keep", "유지 제안"),
    ("noisy", "extend", "시험 연장"),
    ("unpreserved", "rollback", "복구 제안"),
    ("declined", "rollback", "복구 제안"),
    ("short", "extend", "시험 연장"),
    ("same_material", "extend", "시험 연장"),
])
def test_assessment_uses_fixed_pairs_and_preserves_report(tmp_path, scenario, verdict, label):
    store, project, _, manifest = setup(tmp_path)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    prototype, = document["cases"]
    other = tmp_path / "other.txt"
    other.write_bytes(b"other holdout material")
    document["cases"] = [dict(prototype, id=f"pair-{i}", topic=f"topic-{i // 2}",
                              materials=prototype["materials"] if i < 2 or scenario == "same_material"
                              else {"other.txt": digest(other.read_bytes())})
                         for i in range(4)]
    manifest.write_text(json.dumps(document), encoding="utf-8")
    calls = []

    def runner(request):
        calls.append(request)
        return {"status": "completed", "text": "source text", "model": request.model, "effort": request.effort,
                "tools": [], "hooks_disabled": True, "evaluation_marker": True, "runtime_id": f"run-{len(calls)}"}

    book = ReplayBook(store)
    initial = book.review("p", "ambient", "brief", "r1", manifest, runner=runner)
    assert initial["status"] == "extend" and initial["reason"]
    if scenario == "short":
        with store.connection(write=True) as db:
            db.execute("DROP TABLE review_assessment")
        assert book.review("p", "ambient", "brief", "r1", manifest, runner=runner) == initial
    pairs = {f"pair-{i}": {"case": f"pair-{i}"} for i in range(4)}
    for run in initial["completed"]:
        trial = run["side"] == "trial"
        scores = [[trial, trial], [trial, trial]]
        if scenario == "noisy" and trial:
            scores[1] = [False, False]
        elif scenario == "declined":
            scores = [[not trial, not trial], [not trial, not trial]]
        pairs[run["case_id"]][run["side"]] = {"runtime_id": run["evidence"]["runtime_id"], "scores": scores,
            "preserved": not (scenario == "unpreserved" and trial and run["case_id"] == "pair-1")}
    assessment = tmp_path / "assessment.json"
    evidence = {"pairs": list(pairs.values())[:3 if scenario == "short" else 4]}
    evidence["pairs"][0]["trial"]["runtime_id"] = "foreign-run"
    assessment.write_text(json.dumps(evidence), encoding="utf-8")
    args = _parser().parse_args(["assess", "--project", str(project), "--review", initial["id"],
                                 "--evidence", str(assessment)])
    with pytest.raises(ValueError, match="runtime"):
        _dispatch(args, store)
    evidence["pairs"][0]["trial"]["runtime_id"] = initial["completed"][1]["evidence"]["runtime_id"]
    assessment.write_text(json.dumps(evidence), encoding="utf-8")
    applied = _dispatch(args, store)
    assert (applied["id"], applied["status"], applied["label"]) == (initial["id"], verdict, label)
    assert applied["completed"] == initial["completed"] and applied["assessment"]["reason"]
    assert TrialBook(store).active("p")[0]["state"] == "trial"
    assert book.reports("p")[0]["label"] == label and len(book.reports("p")) == 1
    assert book.review("p", "ambient", "brief", "r1", manifest, runner=runner) == applied
    assert len(calls) == 8


def test_managed_replay_preserves_only_the_configured_native_sqlite_location(tmp_path, monkeypatch):
    profile = tmp_path / "managed"
    native_db = tmp_path / "native-state"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "ambient"))
    monkeypatch.setenv("CODEX_SQLITE_HOME", str(native_db))
    monkeypatch.setenv("CODEX_THREAD_ID", "existing-thread")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")

    env = _eval_env(profile)

    assert env["CODEX_HOME"] == str(profile)
    assert env["CODEX_SQLITE_HOME"] == str(native_db)
    assert env[EVALUATION] == "1"
    assert "CODEX_THREAD_ID" not in env and "OPENAI_API_KEY" not in env


def test_schedule_is_one_interactive_trigger_with_missed_run_enabled(tmp_path):
    root = ET.fromstring(task_xml("python.exe",["--state","folder with spaces"],tmp_path,
                                  "machine\\tester","2026-12-01T22:00:00+09:00"))
    ns = {"t":NAMESPACE}
    assert len(root.findall(".//t:TimeTrigger",ns)) == 1
    trigger = root.find(".//t:TimeTrigger",ns)
    starts = datetime.fromisoformat(trigger.findtext("t:StartBoundary",namespaces=ns))
    ends = datetime.fromisoformat(trigger.findtext("t:EndBoundary",namespaces=ns))
    assert starts.isoformat() == "2026-12-01T22:00:00+09:00" and ends > starts
    assert trigger.find("t:Repetition",ns) is None
    assert root.find(".//t:LogonType",ns).text == "InteractiveToken"
    assert root.find(".//t:StartWhenAvailable",ns).text == "true"
    assert root.find(".//t:MultipleInstancesPolicy",ns).text == "IgnoreNew"
    assert task_name(tmp_path,"p","brief","today") != task_name(tmp_path,"p","brief","tomorrow")
