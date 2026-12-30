"""Opt-in, resumable evaluation and validation of one project skill at a time."""

import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from . import optimizer_tasks as tasks, replay
from .adapters.codex import EVALUATION
from .reflection import SENSITIVE
from .store import digest, identifier, json_text
from .trials import ACTIVE_QUERY

# Four paired cases and two independent readings cost 10 calls per comparison.
# One benchmark, one edit, one fresh benchmark and at most three comparisons.
MAX_CALLS = 33
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS optimization_config (
        project TEXT PRIMARY KEY REFERENCES project(id), settings TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS optimization (
        id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project(id), skill TEXT NOT NULL,
        trial TEXT NOT NULL, settings TEXT NOT NULL, seed TEXT NOT NULL, state TEXT NOT NULL,
        stage TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '{}')""",
    """CREATE TABLE IF NOT EXISTS optimization_step (
        job TEXT NOT NULL REFERENCES optimization(id), stage TEXT NOT NULL, runtime_id TEXT NOT NULL,
        response TEXT NOT NULL, PRIMARY KEY(job,stage), UNIQUE(job,runtime_id))""",
)


def _ensure(db):
    for statement in SCHEMA:
        db.execute(statement)


def _present(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='optimization'").fetchone()


def settings(store, project):
    with store.connection() as db:
        if _present(db):
            row = db.execute("SELECT settings FROM optimization_config WHERE project=?", (project,)).fetchone()
            if row:
                return json.loads(row["settings"])
    return None


def history(store, project):
    with store.connection() as db:
        if not _present(db):
            return []
        rows = db.execute("""SELECT id,skill,trial,state,stage,calls,settings,result FROM optimization
            WHERE project=? ORDER BY rowid DESC LIMIT 20""", (project,))
        return [dict(row) | {"settings": json.loads(row["settings"]), "result": json.loads(row["result"])}
                for row in rows]


def _profile(store, project, config):
    if os.environ.get(EVALUATION):
        raise ValueError("Optimization cannot run inside an evaluation")
    if (config["tool"] not in ("codex", "claude") or config["effort"] not in replay.EFFORTS
            or not all(identifier(config[key]) for key in ("model", "profile", "round"))
            or (config["skill"] is not None and not identifier(config["skill"]))
            or SENSITIVE.search(json_text(config))
            or not 1 <= config["budget"] <= MAX_CALLS):
        raise ValueError(f"Specify a model, profile, round and a budget of 1 to {MAX_CALLS} calls")
    homes = {Path(b["sessions"]).parent for b in store.bindings(project)
             if b["tool"] == config["tool"] and b["profile"] == config["profile"]}
    if len(homes) != 1:
        raise ValueError("Select one connected reviewer profile for optimization")
    return homes.pop()


def configure(store, project, config):
    if config is not None:
        _profile(store, project, config)
    if os.environ.get(EVALUATION):
        raise ValueError("Cannot change optimization settings inside an evaluation")
    with store.connection(write=True) as db:
        _ensure(db)
        if config is None:
            db.execute("DELETE FROM optimization_config WHERE project=?", (project,))
        else:
            db.execute("INSERT OR REPLACE INTO optimization_config VALUES (?,?)", (project, json_text(config)))
    return {"project": project, "enabled": config is not None, "settings": config}


def run(store, project, config, *, dry_run=False, scheduled=False, reserved=()):
    home = _profile(store, project, config)
    identity = {k: v for k, v in config.items() if k not in ("skill", "budget")}
    choices = []
    failed = False
    with store.connection() as db:
        exists = _present(db)
        rows = db.execute("""SELECT * FROM active_skill WHERE project=? AND tool=? AND profile=?
            AND state IN ('trial','extended') AND current IS NOT NULL ORDER BY skill""",
            (project, config["tool"], config["profile"]))
        for row in rows:
            if row["skill"] in reserved or (config["skill"] and config["skill"] != row["skill"]):
                continue
            key = digest(json_text([project, row["skill"], row["current"], row["previous"], identity]).encode())
            prior = exists and db.execute("SELECT state FROM optimization WHERE id=?", (key,)).fetchone()
            if prior and prior["state"] not in ("partial", "error"):
                continue
            if scheduled and prior and prior["state"] == "error":
                failed = True
                continue  # a failed job requires a deliberate retry
            choices.append((not prior, key, dict(row)))
    if not choices:
        reason = "optimization-retry-required" if failed else "no-pending-trial"
        return {"state": "waiting", "reason": reason, "calls": 0}
    _, key, active = min(choices, key=lambda choice: (choice[0], choice[2]["skill"]))
    plan = {"optimization": key, "skill": active["skill"], "trial": active["current"],
            "tool": config["tool"], "profile": config["profile"], "budget": config["budget"]}
    if dry_run:
        return plan | {"state": "ready", "calls": 0}
    store.ensure_learning_schema()
    root = store.directory / "review-runs"
    if root.is_symlink() or not store.outside_all_projects(root):
        raise ValueError("Optimization must run outside registered projects")
    with replay._review_lock(root / f"opt-{key}.lock"):
        with store.connection(write=True) as db:
            _ensure(db)
            db.execute("""INSERT OR IGNORE INTO optimization
                (id,project,skill,trial,settings,seed,state,stage) VALUES (?,?,?,?,?,?,'partial','generate')""",
                (key, project, active["skill"], active["current"], json_text(config), secrets.token_hex(16)))
            job = db.execute("SELECT * FROM optimization WHERE id=?", (key,)).fetchone()
            if job["state"] not in ("partial", "error"):
                return plan | {"state": "waiting", "reason": "already-finished", "calls": 0}
        cycle = _Cycle(store, active, config, home, job, scheduled)
        try:
            result = cycle.evaluate()
        except (replay.ReplayError, ValueError, OSError) as error:
            state = "partial" if cycle.exhausted else "error"
            result = cycle.save(state, {"reason": str(error)})
        return plan | result | {"calls": cycle.calls, "total_calls": job["calls"] + cycle.calls}


class _Cycle:
    def __init__(self, store, active, config, home, job, scheduled):
        self.store, self.active, self.config = store, active, config
        self.home, self.key, self.seed = home, job["id"], job["seed"]
        self.project, self.skill = active["project"], active["skill"]
        self.scope = tuple(active[k] for k in ("project", "tool", "profile", "skill"))
        self.scheduled = scheduled
        self.root = store.directory / "review-runs"
        self.stage, self.calls, self.exhausted = job["stage"], 0, False
        self.reviews = {}
        self.scores = {}
        self.attempted = 0
        with store.connection() as db:
            self.used = {row[0] for row in db.execute("""
                SELECT runtime_id FROM optimization_step WHERE job=?
                UNION SELECT json_extract(r.evidence,'$.runtime_id') FROM replay_result r
                JOIN review v ON r.review=v.id WHERE v.project=? AND v.skill=? AND v.round GLOB ?""",
                (self.key, self.project, self.skill, f"opt-{self.key}-*"))}
        self.failure = None
        self.book = replay.ReplayBook(store)
        self.runtime = replay.run_codex if config["tool"] == "codex" else replay.run_claude

    def _check(self, db):
        current = db.execute(ACTIVE_QUERY, self.scope).fetchone()
        if not current or dict(current) != self.active:
            raise ValueError("Active skill changed during optimization")
        if self.scheduled:
            saved = db.execute("SELECT settings FROM optimization_config WHERE project=?", (self.project,)).fetchone()
            if not saved or saved["settings"] != json_text(self.config):
                raise ValueError("Scheduled optimization settings changed")

    def call(self, request):
        if self.failure:
            raise replay.ReplayError(self.failure)
        if self.calls >= self.config["budget"]:
            self.exhausted = True
            raise replay.ReplayError("Per-run model call budget reached")
        with self.store.connection(write=True) as db:
            self._check(db)
            db.execute("UPDATE optimization SET calls=calls+1,stage=?,state='partial' WHERE id=?",
                       (self.stage, self.key))
        self.calls += 1
        try:
            result = replay._validate_result(request, self.runtime(request))
            if result["runtime_id"] in self.used:
                raise replay.ReplayError("Reused optimizer runtime ID")
            self.used.add(result["runtime_id"])
            return result
        except replay.ReplayError as error:
            self.failure = str(error)
            raise

    def step(self, stage, instructions, payload, validate, *, output_schema=None):
        self.stage = stage
        with self.store.connection() as db:
            prior = db.execute("SELECT response FROM optimization_step WHERE job=? AND stage=?",
                               (self.key, stage)).fetchone()
        if prior:
            return validate(json.loads(prior["response"]))
        prompt = json_text(payload)
        with TemporaryDirectory(dir=self.root) as folder:
            request = replay.ReplayInput(Path(folder), self.home, prompt, (), digest(prompt.encode()),
                                         None, "", self.config["model"], self.config["effort"], 120,
                                         instructions=instructions, output_schema=output_schema)
            evidence = self.call(request)
        response = tasks.parse(evidence["text"])
        result = validate(response)
        with self.store.connection(write=True) as db:
            db.execute("INSERT INTO optimization_step VALUES (?,?,?,?)",
                       (self.key, stage, evidence["runtime_id"], json_text(response)))
        return result

    def generate(self, original, previous=()):
        with self.store.connection() as db:
            excluded = replay.training_inputs(db, self.project)
            excluded.update(row[0] for row in db.execute(
                "SELECT artifact_hash FROM skill_version WHERE project=?", (self.project,)))
        stage = "validation" if previous else "development"
        return self.step(stage, tasks.GENERATE,
                         {"task": "generate", "set": stage, "skill": original["body"],
                          "variation": digest((self.seed + stage).encode())[:12]},
                         lambda doc: tasks.cases(doc, excluded, previous))

    def compare(self, name, pack, baseline, trial):
        self.stage = name
        before = self.calls
        with TemporaryDirectory(dir=self.root) as folder:
            path = tasks.manifest(Path(folder), pack, trial["id"], self.config)
            report = replay.run_review(
                self.store, self.project, self.config["profile"], self.skill, f"opt-{self.key}-{name}",
                path, tool=self.config["tool"], budget=8, comparison=(baseline, trial), runner=self.call)
            self.reviews[name] = report["id"]
            if self.calls > before:
                self.attempted += 1
            if report["missing"]:
                raise replay.ReplayError(report["missing"][0]["reason"])
            completed = report["completed"]
            runs = {r["evidence"]["runtime_id"] for r in completed}
            if len(completed) != 8 or len(runs) != 8:
                raise ValueError("Eight unique completed comparisons are required")
            for row in completed:
                expected = trial if row["side"] == "trial" else baseline
                if (row["version"] != (expected["id"] if expected else None)
                        or row["evidence"]["skill_sha"] != (expected["sha"] if expected else digest(b""))):
                    raise ValueError("Stored comparison no longer matches the evaluated versions")
            readings = []
            counts = {case["id"]: len(case["questions"]) for case in pack}
            schema = tasks.judge_schema(pack)
            for reading in range(2):
                items, order = tasks.blind(pack, completed, self.seed + name, reading)
                readings.append(self.step(f"{name}-judge-{reading+1}", tasks.JUDGE,
                                          {"task": "judge", "cases": items, "score_counts": counts},
                                          lambda doc: tasks.scores(doc, pack, order),
                                          output_schema=schema))
            path = Path(folder) / "assessment.json"
            path.write_text(json_text(tasks.evidence(pack, completed, readings)), encoding="utf-8")
            result = self.book.assess(self.project, report["id"], path)
            self.scores[name] = tasks.summary(result)
            return result

    def evaluate(self):
        trial = self.book.trials.version(self.project, self.active["current"])
        prior = self.active["previous"]
        baseline = self.book.trials.version(self.project, prior) if prior else None
        with self.store.connection() as db:
            self._check(db)
        for version in (trial, baseline):
            if version and (SENSITIVE.search(version["body"]) or digest(version["body"].encode()) != version["sha"]):
                raise ValueError("Unsafe or changed skill text")
        development = self.generate(trial)
        first = self.compare("initial", development, baseline, trial)
        if first["status"] != "extend":
            return self.save(first["status"], {"reason": first["reason"]})
        checks = tasks.feedback(development, first["assessment"]["pairs"])
        if all(check["passed"] == 2 for check in checks):
            return self.save("extend", {"reason": "No missed checks to guide a revision"})
        candidate = self.step("edit", tasks.IMPROVE, {
            "task": "improve", "skill": trial["body"], "readings": 2,
            "checks": checks,
        }, lambda doc: tasks.revision(doc, trial, self.config["tool"]))
        if not candidate or (baseline and baseline["sha"] == candidate["sha"]):
            return self.save("extend", {"reason": "No distinct revision proposed"})
        validation = self.generate(trial, development)
        # A tie against the original baseline is not evidence that an edit beats it.
        for name, reference in (("vs-trial", trial), ("vs-baseline", baseline)):
            check = self.compare(name, validation, reference, candidate)
            if check["status"] != "keep":
                return self.save("extend", {"reason": check["reason"], "rejected": candidate["id"]})
        return self.save("improved", {"reason": "Revision passed both validation comparisons"}, candidate)

    def save(self, state, detail, candidate=None):
        result = {"state": state, "stage": self.stage, "reviews": self.reviews,
                  "attempted_reviews": self.attempted, "scores": self.scores} | detail
        with self.store.connection(write=True) as db:
            if state not in ("partial", "error"):
                self._check(db)
                result["current"] = self.book.trials.apply_optimization(db, self.active, state, candidate)
            db.execute("UPDATE optimization SET state=?,stage=?,result=? WHERE id=?",
                       (state, self.stage, json_text(result), self.key))
        return result
