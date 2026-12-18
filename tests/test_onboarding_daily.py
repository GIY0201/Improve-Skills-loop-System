import json
import xml.etree.ElementTree as ET
from pathlib import Path

from portable_skill_learning import daily, install, onboarding, replay
from portable_skill_learning.adapters.codex import EVALUATION
from portable_skill_learning.schedule import NAMESPACE, task_xml
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook


def start(root):
    return {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(root)}


def test_startup_checks_and_merges_without_collecting(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "project"
    nested = root / "sub"
    nested.mkdir(parents=True)
    (root / ".git").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("TRAYCER_AGENT_ID", raising=False)
    hook_file = home / ".codex" / "hooks.json"
    hook_file.parent.mkdir()
    other = {"hooks": [{"type": "command", "command": "existing-callback"}]}
    hook_file.write_text(json.dumps({"hooks": {"SessionStart": [other]}, "description": "existing"}))
    store = Store(tmp_path / "state")

    assert [Path(path) for path in onboarding.configure(store, ["codex"], dry_run=True)["changed"]] == [hook_file]
    assert not store.directory.exists()
    onboarding.configure(store, ["codex"])
    assert json.loads(hook_file.read_bytes())["hooks"]["SessionStart"][0] == other
    assert onboarding.configure(store, ["codex"])["changed"] == []

    context = onboarding.hint(store, "codex", start(nested))["hookSpecificOutput"]["additionalContext"]
    assert str(root).replace("\\", "\\\\") in context
    assert "only after" in context.lower() and "Exclude this folder" in context
    assert not store.database.exists() and not (root / ".codex").exists()
    assert not onboarding.hint(store, "codex", start(root) | {"source": "compact"})
    with monkeypatch.context() as evaluation:
        evaluation.setenv(EVALUATION, "1")
        assert not onboarding.hint(store, "codex", start(root))
    onboarding.set_exclusion(store, nested)
    assert not onboarding.hint(store, "codex", start(root))
    onboarding.set_exclusion(store, root, include=True)
    installation = install.setup(store, root, ["codex"])
    assert not onboarding.hint(store, "codex", start(nested))
    assert not store.observations(installation["project"])
    install.teardown(store, root)
    assert onboarding.hint(store, "codex", start(root))
    onboarding.configure(store, ["codex"], remove=True)
    preserved = json.loads(hook_file.read_bytes())
    assert preserved["hooks"]["SessionStart"] == [other] and preserved["description"] == "existing"


def test_daily_skips_ambiguous_registered_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    store = Store(tmp_path / "state")
    existing, new, raw = [tmp_path / name for name in ("first", "new", "registered")]
    for root in (existing, new, raw):
        root.mkdir()
    first = install.setup(store, existing, ["codex"])["project"]
    store.register("registered", raw, aliases=[tmp_path])
    initial = daily.run_daily(store, "standalone", [], dry_run=True)
    # The overlapping raw registration must not run any review.
    assert {row["project"] for row in initial["skipped"]} == {first, "registered"}


def test_daily_ready_waiting_failure_and_newly_connected(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    store = Store(tmp_path / "state")
    roots = {name: tmp_path / name for name in ("existing", "new", "detached", "broken")}
    for root in roots.values():
        root.mkdir()
    ids = {name: install.setup(store, roots[name], ["codex"], codex_scope="project")["project"] for name in
           ("existing", "detached", "broken")}
    install.teardown(store, roots["detached"])
    existing = ids["existing"]
    plans = daily.run_daily(store, "standalone", [], dry_run=True)
    assert {row["project"] for row in plans["projects"]} == {existing, ids["broken"]}
    assert plans["attempted_reviews"] == 0 and plans["waiting_projects"] == 2
    assert all(row["reason"] == "no-active-trial" and row["trial_targets"] == [] for row in plans["projects"])
    assert not (store.directory / "daily-reviews").exists()

    new = install.setup(store, roots["new"], ["codex"])["project"]
    (roots["broken"] / ".codex" / "hooks.json").write_text("{")
    store.ingest(Event(str(roots["new"]), "codex", "standalone", "standalone", "session", "turn", "input"))
    work = store.work(new)[0]
    store.finish(work, "confirmed", "native", "input")
    trial = TrialBook(store).propose(work, {"skill": "brief", "trigger": "brief", "procedure": "Include source",
                                          "verification": "Check source", "artifact_hash": digest(b"source")})
    queue = tmp_path / "old queue"
    queue.mkdir()
    pack = queue / "brief.json"
    content = json.dumps({"trial": trial, "model": "gpt-6.2-sol", "effort": "low", "cases": [
        {"id": "one", "prompt": "Produce a brief", "rubric": "Check facts", "materials": {}},
    ]}).encode()
    pack.write_bytes(content)
    monkeypatch.setattr(daily.shutil, "which", lambda _: "codex")
    calls = []

    def fake_runtime(request):
        assert request.evaluation and store.route(request.cwd) is None
        calls.append(request.version)
        return {"status": "completed", "text": "Reviewed output", "model": request.model,
                "effort": request.effort, "tools": [], "hooks_disabled": True,
                "evaluation_marker": True, "runtime_id": "test-runtime"}

    monkeypatch.setattr(replay, "run_codex", fake_runtime)
    pair = [(roots["new"], queue)]
    missing_trial = json.loads(content)
    del missing_trial["trial"]
    pack.write_text(json.dumps(missing_trial), encoding="utf-8")
    invalid = daily.run_daily(store, "standalone", pair, dry_run=True)
    target = next(row for row in invalid["projects"] if row["project"] == new)
    assert target["reason"] == "invalid-manifest" and target["invalid_manifests"] == 1
    pack.write_bytes(content)
    dry = daily.run_daily(store, "standalone", pair, dry_run=True)
    assert not calls
    assert {row["project"]: row["state"] for row in dry["projects"]} == {
        existing: "waiting", ids["broken"]: "error", new: "ready"}
    report = daily.run_daily(store, "standalone", pair, dry_run=False)
    assert calls == [None, trial]
    assert report["state"] == "error"
    assert {row["project"]: row["state"] for row in report["projects"]} == {
        existing: "waiting", ids["broken"]: "error", new: "extend"}
    assert [row["project"] for row in report["skipped"]] == [ids["detached"]]
    assert json.loads((store.directory / "daily-reviews" / "last-run.json").read_bytes()) == report
    rows = replay.ReplayBook(store).reports(new)
    assert len(rows) == 1
    assert rows[0]["round"] == "daily-" + digest(b"standalone\n" + content)[:24]
    repeated = daily.run_daily(store, "standalone", pair, dry_run=False)
    assert calls == [None, trial]
    assert next(row for row in repeated["projects"] if row["project"] == new)["state"] == "waiting"


def test_shared_task_xml_uses_daily_local_time():
    xml = task_xml("pythonw.exe", ["-m", "module", "daily-review"], "C:/State", "User",
                   "2026-12-08T05:00:00", daily=True)
    root = ET.fromstring(xml)
    ns = {"task": NAMESPACE}
    trigger = root.find("task:Triggers/task:CalendarTrigger", ns)
    assert trigger.findtext("task:StartBoundary", namespaces=ns) == "2026-12-08T05:00:00"
    assert trigger.findtext("task:ScheduleByDay/task:DaysInterval", namespaces=ns) == "1"
    assert root.findtext("task:Settings/task:MultipleInstancesPolicy", namespaces=ns) == "IgnoreNew"
    assert root.findtext("task:Actions/task:Exec/task:Arguments", namespaces=ns) == "-m module daily-review"
