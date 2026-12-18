"""Project-versioned skills, per-work pins and attributable reading evidence."""

import re
from pathlib import Path
from uuid import uuid4

from .store import atomic_write, digest, identifier, json_text

SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_version (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project(id), skill TEXT NOT NULL,
    parent TEXT REFERENCES skill_version(id), body TEXT NOT NULL, sha TEXT NOT NULL,
    trigger_text TEXT NOT NULL, tool TEXT NOT NULL, artifact_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL,
    version TEXT NOT NULL REFERENCES skill_version(id), input_id TEXT NOT NULL,
    PRIMARY KEY (project, tool, session, turn),
    FOREIGN KEY (project, tool, session, turn) REFERENCES work(project, tool, session, turn)
);
CREATE TABLE IF NOT EXISTS active_skill (
    project TEXT NOT NULL, tool TEXT NOT NULL, profile TEXT NOT NULL, skill TEXT NOT NULL,
    current TEXT REFERENCES skill_version(id), previous TEXT REFERENCES skill_version(id),
    state TEXT NOT NULL,
    PRIMARY KEY (project, tool, profile, skill)
);
CREATE TABLE IF NOT EXISTS pin (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL,
    skill TEXT NOT NULL, version TEXT NOT NULL REFERENCES skill_version(id),
    path TEXT NOT NULL, sha TEXT NOT NULL, nonce TEXT NOT NULL UNIQUE,
    PRIMARY KEY (project, tool, session, turn, skill),
    FOREIGN KEY (project, tool, session, turn) REFERENCES work(project, tool, session, turn)
);
CREATE TABLE IF NOT EXISTS usage (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL,
    skill TEXT NOT NULL, kind TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY (project, tool, session, turn, skill, kind, evidence),
    FOREIGN KEY (project, tool, session, turn, skill) REFERENCES pin(project, tool, session, turn, skill)
);
"""

SHARING_SCHEMA = """
CREATE TABLE IF NOT EXISTS lesson_source (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL,
    source_turn TEXT NOT NULL,
    PRIMARY KEY (project, tool, session, turn),
    FOREIGN KEY (project, tool, session, turn) REFERENCES lesson(project, tool, session, turn),
    FOREIGN KEY (project, tool, session, source_turn) REFERENCES work(project, tool, session, turn)
);
CREATE TABLE IF NOT EXISTS shared_skill (
    project TEXT NOT NULL REFERENCES project(id), skill TEXT NOT NULL,
    version TEXT NOT NULL REFERENCES skill_version(id), PRIMARY KEY (project, skill)
);
CREATE TABLE IF NOT EXISTS shared_delivery (
    project TEXT NOT NULL REFERENCES project(id), tool TEXT NOT NULL, profile TEXT NOT NULL,
    version TEXT NOT NULL REFERENCES skill_version(id), PRIMARY KEY (project, tool, profile, version)
);
CREATE TABLE IF NOT EXISTS sharing_migrated (
    project TEXT PRIMARY KEY REFERENCES project(id)
);
"""

RECEIPT = re.compile(r"(?m)^PORTABLE_SKILL_READ ([0-9a-f]{32}) ([0-9a-f]{64})\r?\n")
RECEIPT_END = "\nEND_PORTABLE_SKILL_READ"
ACTIVE_QUERY = "SELECT * FROM active_skill WHERE project=? AND tool=? AND profile=? AND skill=?"
PIN_QUERY = "SELECT * FROM pin WHERE project=? AND tool=? AND session=? AND turn=? AND skill=?"
IN_TRIAL = {"trial", "extended", "isolated"}


def _skill_document(lesson):
    description = lesson["trigger"].replace("\n", ", ")
    return (
        f"---\nname: {lesson['skill']}\n"
        f"description: {json_text(description)}\n---\n\n"
        f"## Procedure\n\n{lesson['procedure']}\n\n"
        f"## Verification\n\n{lesson['verification']}\n"
    )


def _matching(trigger, prompt):
    for phrase in trigger.split("\n"):
        if not phrase:
            continue
        if all(char.isascii() for char in phrase):
            if re.search(r"\b" + re.escape(phrase) + r"\b", prompt, re.IGNORECASE):
                return True
        elif phrase.casefold() in prompt.casefold():
            return True
    return False


def _native_commands(item, depth=0):
    if depth > 2 or not isinstance(item, dict) or item.get("status") != "completed":
        return
    kind = item.get("type")
    if kind in ("CommandExecution", "commandExecution"):
        yield item
    if kind in ("McpToolCall", "mcpToolCall"):
        result = item.get("result")
        if isinstance(result, dict):
            body = result.get("structured_content") or result.get("structuredContent")
            if isinstance(body, dict):
                nested = body.get("items", [body.get("item")])
                if isinstance(nested, list):
                    for child in nested[:16]:
                        yield from _native_commands(child, depth + 1)


class TrialBook:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def _activate(db, scope, version, previous, state):
        db.execute("""INSERT INTO active_skill VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(project,tool,profile,skill) DO UPDATE
            SET current=excluded.current,previous=excluded.previous,state=excluded.state""",
            (*scope, version, previous, state))

    @staticmethod
    def _migrate_sharing(db, project):
        if not db.execute("INSERT OR IGNORE INTO sharing_migrated VALUES (?)", (project,)).rowcount:
            return
        # Publish the newest still-active legacy lesson per skill. Preserve older rollbacks.
        db.execute("""INSERT OR IGNORE INTO shared_skill
            SELECT v.project,v.skill,v.id FROM lesson l
            JOIN skill_version v ON v.id=l.version
            JOIN active_skill a ON a.project=v.project AND a.skill=v.skill AND a.current=v.id
            WHERE v.project=? AND a.state IN ('trial','extended','kept') ORDER BY l.rowid DESC""", (project,))
        db.execute("""INSERT OR IGNORE INTO shared_delivery
            SELECT a.project,a.tool,a.profile,s.version FROM active_skill a
            JOIN shared_skill s USING(project,skill) WHERE a.project=? AND a.state='rolled_back'""", (project,))

    @classmethod
    def _deliver(cls, db, project, *, scope=None):
        target_filter = (scope[0], *scope) if scope else (None, None, None)
        rows = db.execute("""SELECT DISTINCT b.tool,b.profile,s.skill,s.version
            FROM shared_skill s JOIN binding b USING(project)
            WHERE s.project=? AND b.surface!='traycer-acp'
            AND (? IS NULL OR (b.tool=? AND b.profile=?))
            AND NOT EXISTS (SELECT 1 FROM shared_delivery d WHERE d.project=s.project
                AND d.tool=b.tool AND d.profile=b.profile AND d.version=s.version)
            ORDER BY b.tool,b.profile,s.skill""", (project, *target_filter))
        pending = []
        for tool, profile, skill, version in rows.fetchall():
            target = (project, tool, profile, skill)
            old = db.execute(ACTIVE_QUERY, target).fetchone()
            if old is None or old["current"] != version:
                if old and old["state"] in IN_TRIAL:
                    pending.append({"tool": tool, "profile": profile, "skill": skill, "version": version})
                    continue
                cls._activate(db, target, version, old["current"] if old else None, "trial")
            db.execute("INSERT OR IGNORE INTO shared_delivery VALUES (?,?,?,?)", (project, tool, profile, version))
        return pending

    def sync(self, project):
        self.store.ensure_learning_schema()
        with self.store.connection(write=True) as db:
            self._migrate_sharing(db, project)
            return self._deliver(db, project)

    def catalogue(self, project, skill=None):
        self.store.ensure_learning_schema()
        with self.store.connection() as db:
            return [dict(row) for row in db.execute("""SELECT v.id,v.skill,v.trigger_text,v.body
                FROM shared_skill s JOIN skill_version v ON s.version=v.id
                WHERE s.project=? AND (? IS NULL OR s.skill=?) ORDER BY s.skill LIMIT 15""",
                (project, skill, skill))]

    def propose(self, work, lesson, *, source_turn=None):
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", lesson["skill"]):
            raise ValueError("Invalid skill name")
        self.store.ensure_learning_schema()
        key = self.store.work_key(work)
        project, tool = key[:2]
        skill = lesson["skill"]
        body = _skill_document(lesson)
        sha = digest(body.encode())
        with self.store.connection(write=True) as db:
            verified = db.execute("""SELECT state,input_id FROM work
                WHERE project=? AND tool=? AND session=? AND turn=?""", key).fetchone()
            if verified is None or verified["state"] != "confirmed" or not verified["input_id"]:
                raise ValueError("A confirmed native input must precede the proposal")
            old = db.execute("""SELECT version FROM lesson
                WHERE project=? AND tool=? AND session=? AND turn=?""", key).fetchone()
            if old:
                return old["version"]
            self._migrate_sharing(db, project)
            shared = db.execute("""SELECT v.id,v.sha FROM shared_skill s JOIN skill_version v ON s.version=v.id
                WHERE s.project=? AND s.skill=?""", (project, skill)).fetchone()
            parent = shared["id"] if shared else None
            if shared and shared["sha"] == sha:
                version = parent
            else:
                if "base" in lesson and lesson["base"] != parent:
                    raise ValueError("The shared skill changed after the reflection read it")
                version = digest(json_text([project, skill, parent, sha]).encode())
                db.execute("INSERT OR IGNORE INTO skill_version VALUES (?,?,?,?,?,?,?,?,?)",
                           (version, project, skill, parent, body, sha, lesson["trigger"],
                            tool, lesson["artifact_hash"]))
                db.execute("""INSERT INTO shared_skill VALUES (?,?,?)
                    ON CONFLICT(project,skill) DO UPDATE SET version=excluded.version""", (project, skill, version))
            db.execute("INSERT INTO lesson VALUES (?,?,?,?,?,?)", (*key, version, verified["input_id"]))
            if source_turn is not None:
                db.execute("INSERT INTO lesson_source VALUES (?,?,?,?,?)", (*key, source_turn))
            self._deliver(db, project)
        return version

    def version(self, project, version):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM skill_version WHERE project=? AND id=?",
                             (project, version)).fetchone()
        if row is None:
            raise ValueError("Skill version is outside this project")
        return dict(row)

    def activate(self, project, tool, profile, skill, version, *, compatible=False):
        item = self.version(project, version)
        if item["skill"] != skill or (item["tool"] != tool and not compatible):
            raise ValueError("Version belongs to a different skill or needs explicit tool compatibility")
        if not any(b["tool"] == tool and b["profile"] == profile for b in self.store.bindings(project)):
            raise ValueError("Target profile is not bound")
        scope = (project, tool, profile, skill)
        with self.store.connection(write=True) as db:
            old = db.execute(ACTIVE_QUERY, scope).fetchone()
            if old is not None and old["current"] == version:
                return
            if old is not None and old["state"] in IN_TRIAL:
                raise ValueError("Finish or roll back the current trial first")
            self._activate(db, scope, version, old["current"] if old else None, "trial")

    def keep(self, project, tool, profile, skill, version):
        scope = (project, tool, profile, skill)
        with self.store.connection(write=True) as db:
            row = db.execute(ACTIVE_QUERY, scope).fetchone()
            if row is None or row["current"] != version or row["state"] == "isolated":
                raise ValueError("Only the verified active version can be kept")
            self._activate(db, scope, version, row["previous"], "kept")

    def rollback(self, project, tool, profile, skill):
        self.store.ensure_learning_schema()
        scope = (project, tool, profile, skill)
        with self.store.connection(write=True) as db:
            row = db.execute(ACTIVE_QUERY, scope).fetchone()
            if row is None:
                raise ValueError("There is no active version to roll back")
            if row["state"] == "rolled_back":
                return row["current"]
            return self._restore(db, scope, row)

    def _restore(self, db, scope, row):
        if row["current"]:
            db.execute("INSERT OR IGNORE INTO shared_delivery VALUES (?,?,?,?)", (*scope[:3], row["current"]))
        self._activate(db, scope, row["previous"], None, "rolled_back")
        return row["previous"]

    def apply_optimization(self, db, active, state, candidate):
        """Called in the transaction that commits the optimizer's final decision."""
        scope = tuple(active[k] for k in ("project", "tool", "profile", "skill"))
        current = active["current"]
        if state == "rollback":
            return self._restore(db, scope, active)
        if state == "keep":
            self._activate(db, scope, current, active["previous"], "kept")
        elif state == "improved":
            if not candidate or candidate["parent"] != current:
                raise ValueError("Revision must derive from the evaluated version")
            db.execute("""INSERT OR IGNORE INTO skill_version
                VALUES (:id,:project,:skill,:parent,:body,:sha,:trigger_text,:tool,:artifact_hash)""", candidate)
            # Only advance the shared head if a newer human correction isn't already queued.
            db.execute("UPDATE shared_skill SET version=? WHERE project=? AND skill=? AND version=?",
                       (candidate["id"], active["project"], active["skill"], current))
            db.execute("INSERT OR IGNORE INTO shared_delivery VALUES (?,?,?,?)", (*scope[:3], candidate["id"]))
            self._activate(db, scope, candidate["id"], current, "kept")
            return candidate["id"]
        elif state != "extend":
            raise ValueError("Unknown optimization decision")
        return current

    def active(self, project):
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM active_skill WHERE project=? ORDER BY tool,profile,skill", (project,))]

    def has_pin(self, work):
        with self.store.connection() as db:
            return db.execute("""SELECT 1 FROM pin WHERE project=? AND tool=? AND session=? AND turn=?""",
                              self.store.work_key(work)).fetchone() is not None

    def pin(self, work, prompt, *, once_per_session=False):
        if not isinstance(prompt, str) or not prompt:
            return []
        key = self.store.work_key(work)
        scope = (work["project"], work["tool"], work["profile"])
        self.store.ensure_learning_schema()
        selected = []
        with self.store.connection(write=True) as db:
            current = db.execute("""SELECT state FROM work
                WHERE project=? AND tool=? AND session=? AND turn=?""", key).fetchone()
            if current is None or current["state"] != "observed":
                return []
            self._migrate_sharing(db, scope[0])
            self._deliver(db, scope[0], scope=scope[1:])
            rows = db.execute("""SELECT skill,
                CASE WHEN state='isolated' THEN previous ELSE current END AS version
                FROM active_skill WHERE project=? AND tool=? AND profile=? ORDER BY skill""", scope)
            for row in rows:
                if not row["version"] or db.execute(PIN_QUERY, (*key, row["skill"])).fetchone():
                    continue
                item = db.execute("SELECT * FROM skill_version WHERE id=?", (row["version"],)).fetchone()
                if not _matching(item["trigger_text"], prompt):
                    continue
                if once_per_session:
                    previous = db.execute("""SELECT version FROM pin
                        WHERE project=? AND tool=? AND session=? AND skill=?
                        ORDER BY rowid DESC LIMIT 1""", (*key[:3], row["skill"])).fetchone()
                    if previous and previous["version"] == item["id"]:
                        continue
                directory = digest(json_text([*key, row["skill"]]).encode())
                path = self.store.directory / "pins" / directory / "SKILL.md"
                content = item["body"].encode()
                atomic_write(path, content)
                nonce = uuid4().hex
                db.execute("INSERT INTO pin VALUES (?,?,?,?,?,?,?,?,?)",
                           (*key, row["skill"], item["id"], str(path), item["sha"], nonce))
                selected.append({"skill":row["skill"],"version":item["id"],"path":str(path),"sha":item["sha"]})
                if len(selected) == 3:
                    break
        return selected

    def _isolate_modified(self, pin):
        with self.store.connection(write=True) as db:
            db.execute("""UPDATE active_skill SET state='isolated'
                WHERE project=? AND tool=? AND skill=? AND current=? AND profile=(
                    SELECT profile FROM work WHERE project=? AND tool=? AND session=? AND turn=?
                )""", (pin["project"], pin["tool"], pin["skill"], pin["version"],
                       *self.store.work_key(pin)))

    def read_pin(self, project, tool, session, turn, skill):
        with self.store.connection() as db:
            pin = db.execute(PIN_QUERY, (project, tool, session, turn, skill)).fetchone()
        if pin is None:
            raise ValueError("No pinned version exists for this task")
        path = Path(pin["path"])
        try:
            if path.resolve() != path or not path.is_relative_to(self.store.directory / "pins"):
                raise OSError("Pin path changed")
            raw = path.read_bytes()
            if digest(raw) != pin["sha"]:
                raise OSError("Pin content changed")
        except OSError as error:
            self._isolate_modified(pin)
            raise ValueError("Pinned copy changed or disappeared; later tasks will use the previous version") from error
        return f"PORTABLE_SKILL_READ {pin['nonce']} {pin['sha']}\n" + raw.decode("utf-8") + RECEIPT_END

    def note_read(self, work, item):
        key = self.store.work_key(work)
        written = 0
        for command in _native_commands(item):
            output = command.get("aggregated_output", command.get("aggregatedOutput"))
            exit_code = command.get("exit_code", command.get("exitCode"))
            if not isinstance(output, str) or exit_code != 0 or not identifier(command.get("id")):
                continue
            if "read-pin" not in json_text(command.get("command")):
                continue
            output = output.replace("\r\n", "\n")
            match = RECEIPT.search(output)
            if not match:
                continue
            end = output.find(RECEIPT_END, match.end())
            if end == -1 or digest(output[match.end():end].encode()) != match[2]:
                continue
            with self.store.connection(write=True) as db:
                pin = db.execute("""SELECT * FROM pin WHERE project=? AND tool=? AND session=? AND turn=?
                    AND nonce=? AND sha=?""", (*key, match[1], match[2])).fetchone()
                if pin is None:
                    continue
                written += db.execute("INSERT OR IGNORE INTO usage VALUES (?,?,?,?,?,?,?)",
                                      (*key, pin["skill"], "read", command["id"])).rowcount
        return written

    def note_file_read(self, work, path, lines, evidence):
        """Accept a native full-file result only for this turn's unchanged pin."""
        if not identifier(evidence) or not isinstance(path, str) or not Path(path).is_absolute():
            return 0
        key = self.store.work_key(work)
        with self.store.connection() as db:
            pins = db.execute("""SELECT * FROM pin
                WHERE project=? AND tool=? AND session=? AND turn=?""", key).fetchall()
        for pin in pins:
            expected = Path(pin["path"])
            if Path(path) != expected:
                continue
            try:
                if expected.resolve() != expected or not expected.is_relative_to(self.store.directory / "pins"):
                    raise OSError("Pin path changed")
                with expected.open("rb") as handle:
                    raw = handle.read(65537)
                if len(raw) > 65536 or digest(raw) != pin["sha"]:
                    raise OSError("Pin content changed")
            except OSError:
                self._isolate_modified(pin)
                return 0
            if raw.decode("utf-8").splitlines() != lines:
                return 0
            with self.store.connection(write=True) as db:
                return db.execute("INSERT OR IGNORE INTO usage VALUES (?,?,?,?,?,?,?)",
                                  (*key, pin["skill"], "read", evidence)).rowcount
        return 0

    def usages(self, project):
        with self.store.connection() as db:
            return [dict(row) for row in db.execute("""SELECT usage.*,pin.version,pin.sha
                FROM usage JOIN pin USING(project,tool,session,turn,skill)
                WHERE usage.project=? ORDER BY tool,session,turn,skill""", (project,))]
