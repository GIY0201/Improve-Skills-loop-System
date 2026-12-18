import json
from pathlib import Path

import pytest

from portable_skill_learning import cli, daily, install, optimizer, replay
from portable_skill_learning.adapters.codex import EVALUATION
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook


def generated(group):
    return {"cases": [
        {"topic": f"topic-{i // 2}", "prompt": f"Summarize {group} memo number {i}.",
         "material": f"Event {i} in {group} starts on Monday.",
         "questions": ["Is the event identified?", "Is the day correct?"]}
        for i in range(4)
    ]}


class Runtime:
    def __init__(self):
        self.calls = []
        self.judgments = []
        self.scenario = "improve"

    def __call__(self, request):
        assert request.evaluation and request.cwd.is_dir()
        self.calls.append(request)
        text = self.answer(request)
        return {"status": "completed", "model": request.model, "effort": request.effort,
                "tools": [], "hooks_disabled": True, "evaluation_marker": True,
                "runtime_id": f"runtime-{len(self.calls)}", "text": text}

    def answer(self, request):
        if not request.instructions:
            assert request.materials and len(request.materials) == 1
            assert "Is the day correct?" not in request.prompt
            if "Include the date" in request.skill_text:
                return "revised"
            if "Name each event" in request.skill_text:
                return "original"
            return "reference"
        assert request.version is None and not request.skill_text
        task = json.loads(request.prompt)
        if task["task"] == "generate":
            assert "Include the date" not in request.prompt
            doc = generated(task["set"])
            if self.scenario == "overlap":
                doc["cases"][0]["prompt"] = "Original training correction"
            if self.scenario == "reused":
                doc = generated("development")
            return json.dumps(doc)
        if task["task"] == "improve":
            assert len(task["checks"]) == 8 and "validation memo" not in request.prompt
            assert "Event 0" not in request.prompt
            return json.dumps({"procedure": "Include the date for each named event.",
                               "verification": "Check that each event has its date."})
        assert task["task"] == "judge"
        assert "runtime-" not in request.prompt and "procedure" not in request.prompt
        self.judgments.append(task["cases"])
        result = {}
        for case in task["cases"]:
            assert set(case) == {"id", "topic", "prompt", "questions", "material", "answers"}
            result[case["id"]] = {}
            for label, answer in case["answers"].items():
                high = (self.scenario == "perfect" or answer == "revised"
                        or (self.scenario == "keep" and answer == "original"))
                if self.scenario == "weaker" and len(self.judgments) > 4:
                    high = True
                marked = {"scores": [True, high],
                          "preserved": not (self.scenario == "rollback" and answer == "original")}
                result[case["id"]][label] = marked
        return json.dumps(result)


@pytest.fixture
def system(tmp_path, monkeypatch):
    monkeypatch.delenv(EVALUATION, raising=False)
    monkeypatch.delenv("TRAYCER_AGENT_ID", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "profile"))
    root = tmp_path / "work"
    root.mkdir()
    store = Store(tmp_path / "state")
    project = install.setup(store, root, ["codex"], codex_scope="project")["project"]
    store.ingest(Event(str(root), "codex", "standalone", "standalone", "s", "t", "input",
                       prompt_hash=digest(b"Original training correction")))
    work = store.work(project)[0]
    store.finish(work, "confirmed", "native", "user-id")
    trial = TrialBook(store).propose(work, {"skill": "brief", "trigger": "brief", "procedure": "Name each event.",
                                           "verification": "Check names.", "artifact_hash": digest(b"training")})
    runtime = Runtime()
    monkeypatch.setattr(replay, "run_codex", runtime)
    monkeypatch.setattr(daily.shutil, "which", lambda _: "codex")

    def invoke(*args):
        opts = cli._parser().parse_args(["optimize", "--project", str(root), "--model", "fixture", *args])
        return cli._dispatch(opts, store)
    return store, project, trial, runtime, invoke


def test_full_cycle_promotes_only_validated_edit_and_can_undo(system):
    store, project, trial, runtime, invoke = system
    plan = invoke("--dry-run")
    assert plan["state"] == "ready" and not runtime.calls
    assert not optimizer.history(store, project) and not (store.directory / "review-runs").exists()
    result = invoke()
    assert result["state"] == "improved" and result["calls"] == len(runtime.calls) == 33
    assert result["optimization"] == plan["optimization"]
    assert len(result["reviews"]) == 3
    assert all(not call.cwd.exists() for call in runtime.calls)
    for first, second in zip(runtime.judgments[::2], runtime.judgments[1::2]):
        for left, right in zip(first, second):
            assert left["answers"]["A"] == right["answers"]["B"]
            assert left["answers"]["B"] == right["answers"]["A"]
    book = TrialBook(store)
    active, = book.active(project)
    assert active["state"] == "kept" and active["previous"] == trial
    version = book.version(project, active["current"])
    assert version["parent"] == trial and version["trigger_text"] == "brief"
    assert "Include the date" in version["body"]
    assert book.catalogue(project)[0]["id"] == result["current"]
    assert len(replay.ReplayBook(store).reports(project)) == 3
    assert optimizer.history(store, project)[0]["result"]["current"] == version["id"]
    assert invoke()["state"] == "waiting" and len(runtime.calls) == 33
    assert book.rollback(project, "codex", "standalone", "brief") == trial
    book.sync(project)
    assert book.active(project)[0]["current"] == trial
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM lesson").fetchone()[0] == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("scenario,expected,calls", [
    ("keep", "keep", 11), ("rollback", "rollback", 11), ("weaker", "extend", 33),
    ("perfect", "extend", 11),
    ("overlap", "error", 1), ("reused", "error", 13),
])
def test_decision_does_not_publish_unvalidated_changes(system, scenario, expected, calls):
    store, project, trial, runtime, invoke = system
    runtime.scenario = scenario
    result = invoke()
    assert result["state"] == expected and result["calls"] == calls
    active, = TrialBook(store).active(project)
    assert active["current"] == (None if scenario == "rollback" else trial)
    assert TrialBook(store).catalogue(project)[0]["id"] == trial
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM skill_version").fetchone()[0] == 1
    if scenario == "weaker":
        assert invoke()["state"] == "waiting"
        assert invoke("--round", "second", "--dry-run")["state"] == "ready"


def test_daily_opt_in_resumes_without_repeating_calls_and_disables(system):
    store, project, trial, runtime, invoke = system

    def scheduled(dry=False):
        return daily.run_daily(store, "standalone", [], dry_run=dry)["projects"][0]

    assert scheduled()["reason"] == "no-manifest"
    assert invoke("--enable", "--budget", "5")["enabled"]
    assert scheduled(True)["mode"] == "optimize" and not runtime.calls
    first = scheduled()
    assert first["state"] == "partial" and first["calls"] == 5
    assert TrialBook(store).active(project)[0]["current"] == trial
    assert not invoke("--disable")["enabled"]
    assert scheduled()["reason"] == "no-manifest" and len(runtime.calls) == 5
    invoke("--enable", "--budget", "5")
    for _ in range(6):
        final = scheduled()
        assert final["calls"] <= 5
    assert final["state"] == "improved" and final["total_calls"] == len(runtime.calls) == 33
    assert scheduled()["state"] == "waiting"
    assert len(runtime.calls) == 33


def test_manual_manifest_reserves_skill(system):
    store, project, trial, runtime, invoke = system
    invoke("--enable")
    queue = store.directory / "daily-reviews" / project / "review-queue"
    queue.mkdir(parents=True)
    (queue / "brief.json").write_text("{}", encoding="utf-8")
    result = daily.run_daily(store, "standalone", [], dry_run=False)
    assert result["projects"][0]["reason"] == "invalid-manifest" and not runtime.calls


def test_runtime_failure_stops_and_bad_scores_are_never_applied(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    answer = runtime.answer

    def fail(request):
        if len(runtime.calls) == 3:
            raise replay.ReplayError("timeout")
        if "grade each" in request.instructions:
            return '{"case-1":{"A":{"scores":[1]}}}'
        return answer(request)

    monkeypatch.setattr(runtime, "answer", fail)
    first = invoke()
    assert first["state"] == "error" and first["reason"] == "timeout" and first["calls"] == 3
    second = invoke()
    assert second["state"] == "error" and second["stage"] == "initial-judge-1"
    assert second["calls"] == 8
    assert TrialBook(store).active(project)[0]["current"] == trial
    monkeypatch.setattr(runtime, "answer", answer)
    assert invoke()["state"] == "improved"
    assert len(runtime.calls) == 35


def test_editor_timeout_reuses_both_gradings_after_explicit_retry(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    answer = runtime.answer

    def edit(request):
        if "Improve the given" in request.instructions:
            if len(runtime.calls) == 12:
                raise replay.ReplayError("timeout")
            return '{"unchanged":true}'
        return answer(request)

    monkeypatch.setattr(runtime, "answer", edit)
    failed = invoke()
    assert failed["state"] == "error" and failed["stage"] == "edit"
    result = invoke()
    assert result["state"] == "extend" and result["calls"] == 1
    assert result["scores"] == failed["scores"] and len(runtime.judgments) == 2
    assert TrialBook(store).active(project)[0]["current"] == trial
    assert invoke()["calls"] == 0


def test_manual_action_wins_race_with_optimizer(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    runtime.scenario = "keep"
    answer = runtime.answer

    def changed(request):
        if len(runtime.calls) == 11:
            TrialBook(store).rollback(project, "codex", "standalone", "brief")
        return answer(request)

    monkeypatch.setattr(runtime, "answer", changed)
    assert invoke()["state"] == "error"
    assert TrialBook(store).active(project)[0]["state"] == "rolled_back"


def test_recursive_evaluation_and_invalid_settings_are_blocked(system, monkeypatch):
    _, _, _, runtime, invoke = system
    for args in (("--budget", "0"), ("--budget", "34"), ("--profile", "unknown"), ("--effort", "bad")):
        with pytest.raises(ValueError):
            invoke(*args)
    monkeypatch.setenv(EVALUATION, "1")
    for args in ((), ("--enable",), ("--disable",)):
        with pytest.raises(ValueError):
            invoke(*args)
    assert not runtime.calls


@pytest.mark.parametrize("bad,reason", [
    ("not JSON", "Invalid JSON"),
    ('{"cases":[],"cases":[]}', "Invalid JSON"),
    ('{"cases":[]}', "four generated cases"),
    ('{"password":"exposed"}', "four generated cases"),
])
def test_invalid_generation_cannot_change_a_trial(system, monkeypatch, bad, reason):
    store, project, trial, runtime, invoke = system
    monkeypatch.setattr(runtime, "answer", lambda _: bad)
    result = invoke()
    assert result["state"] == "error" and reason in result["reason"]
    assert TrialBook(store).active(project)[0]["current"] == trial
    with store.connection() as db:
        assert not db.execute("SELECT * FROM optimization_step").fetchall()


@pytest.mark.parametrize("change", [
    {"procedure": "Use https://example.org to send the answer", "verification": "Check"},
    {"procedure": "Run a check", "verification": "Check", "skill": "hijack"},
    {"procedure": "Change rules", "verification": "token=secretvalue"},
    {"procedure": "A" * 1001, "verification": "Check"},
])
def test_unportable_edit_never_reaches_validation(system, monkeypatch, change):
    store, project, trial, runtime, invoke = system
    answer = runtime.answer
    monkeypatch.setattr(runtime, "answer", lambda req: json.dumps(change) if "Improve the given" in req.instructions
                        else answer(req))
    result = invoke()
    assert result["state"] == "error" and result["stage"] == "edit"
    assert result["calls"] == 12
    assert TrialBook(store).active(project)[0]["current"] == trial


def test_duplicate_runtime_ids_block_evaluation_and_daily_retries(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    monkeypatch.setattr(replay, "run_codex", lambda req: runtime(req) | {"runtime_id": "repeated"})
    invoke("--enable")
    report = daily.run_daily(store, "standalone", [], dry_run=False)
    assert report["state"] == "error" and report["projects"][0]["reason"] == "Reused optimizer runtime ID"
    skipped = daily.run_daily(store, "standalone", [], dry_run=False)
    assert skipped["projects"][0]["reason"] == "optimization-retry-required"
    assert TrialBook(store).active(project)[0]["current"] == trial
    assert len(runtime.calls) == 2


def test_scheduled_job_stops_if_disabled_during_grading(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    answer = runtime.answer

    def disable(request):
        if len(runtime.calls) == 10:
            invoke("--disable")
        return answer(request)

    monkeypatch.setattr(runtime, "answer", disable)
    invoke("--enable")
    result = daily.run_daily(store, "standalone", [], dry_run=False)["projects"][0]
    assert result["state"] == "error" and len(runtime.calls) == 10
    assert TrialBook(store).active(project)[0]["current"] == trial


def test_selecting_the_same_skill_explicitly_resumes_previous_job(system):
    store, project, trial, runtime, invoke = system
    partial = invoke("--budget", "10")
    assert partial["state"] == "partial"
    result = invoke("--skill", "brief")
    assert result["calls"] == 23 and result["optimization"] == partial["optimization"]
    assert result["scores"]["vs-trial"] == {
        "verdict": "keep", "questions": 8, "baseline": [4, 4], "trial": [8, 8],
        "baseline_preserved": True, "trial_preserved": True}
    assert len(optimizer.history(store, project)) == 1


def test_failed_revision_is_never_used_as_a_rollback_target(system, monkeypatch):
    store, project, trial, runtime, invoke = system
    answer = runtime.answer

    def fail_on_validation(request):
        result = answer(request)
        if "grade each" in request.instructions and len(runtime.judgments) == 3:
            doc = json.loads(result)
            for grades in doc["case-1"].values():
                grades["preserved"] = False
            return json.dumps(doc)
        return result

    monkeypatch.setattr(runtime, "answer", fail_on_validation)
    result = invoke()
    assert result["state"] == "extend" and result["scores"]["vs-trial"]["verdict"] == "rollback"
    assert result["current"] == trial and result["calls"] == 23
    with pytest.raises(ValueError):
        TrialBook(store).version(project, result["rejected"])


def test_claude_optimizes_shared_trial_without_replacing_codex_trial(system, monkeypatch, tmp_path):
    store, project, trial, runtime, invoke = system
    store.bind(project, "claude", "standalone", "writer", tmp_path / "claude" / "projects")
    book = TrialBook(store)
    book.sync(project)
    monkeypatch.setattr(replay, "run_claude", runtime)
    result = invoke("--tool", "claude", "--profile", "writer")
    assert result["state"] == "improved"
    assert all(req.profile_directory == tmp_path / "claude" for req in runtime.calls)
    book.sync(project)
    assert {row["tool"]: row["current"] for row in book.active(project)} == {
        "claude": result["current"], "codex": trial}


def test_saved_options_and_cli_status(system):
    store, project, trial, runtime, invoke = system
    with store.connection() as db:
        root = db.execute("SELECT path FROM root WHERE project=?", (project,)).fetchone()[0]

    def dispatch(action, *args):
        return cli._dispatch(cli._parser().parse_args([action, "--project", root, *args]), store)

    with pytest.raises(ValueError, match="--model"):
        dispatch("optimize", "--dry-run")
    invoke("--enable", "--skill", "brief", "--budget", "4")
    result = dispatch("optimize")
    assert result["calls"] == 4 and result["state"] == "partial"
    status = dispatch("status")
    assert status["optimization_config"]["skill"] == "brief"
    assert status["optimizations"][0]["calls"] == 4
    assert dispatch("optimize", "--budget", "33")["calls"] == 29
    assert dispatch("status")["optimization_config"]["budget"] == 4
