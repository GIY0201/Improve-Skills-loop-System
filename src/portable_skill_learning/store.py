"""SQLite work boundaries and a durable inbox for briefly locked writes."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

STATES = {
    "untested": "미검증",
    "permission": "권한 보류",
    "insufficient": "증거 부족",
    "passed": "통과",
    "unsupported": "미지원",
    "failed": "실패",
}
CAPABILITIES = ("collect", "apply", "compare")
EVENT_KINDS = {"input", "stop", "child", "tool"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
SCHEMA = """
CREATE TABLE IF NOT EXISTS project (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS root (
    path TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES project(id)
);
CREATE TABLE IF NOT EXISTS binding (
    project TEXT NOT NULL REFERENCES project(id),
    tool TEXT NOT NULL, surface TEXT NOT NULL, profile TEXT NOT NULL, sessions TEXT NOT NULL,
    PRIMARY KEY (project, tool, surface, profile)
);
CREATE TABLE IF NOT EXISTS codex_user_scope (
    root TEXT NOT NULL REFERENCES root(path), surface TEXT NOT NULL, profile TEXT NOT NULL,
    PRIMARY KEY (root, surface, profile)
);
CREATE TABLE IF NOT EXISTS capability (
    project TEXT NOT NULL, tool TEXT NOT NULL, surface TEXT NOT NULL, profile TEXT NOT NULL,
    mode TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY (project, tool, surface, profile, mode),
    FOREIGN KEY (project, tool, surface, profile) REFERENCES binding(project, tool, surface, profile)
);
CREATE TABLE IF NOT EXISTS session (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL,
    surface TEXT NOT NULL, profile TEXT NOT NULL,
    PRIMARY KEY (project, tool, session),
    FOREIGN KEY (project, tool, surface, profile) REFERENCES binding(project, tool, surface, profile)
);
CREATE TABLE IF NOT EXISTS work (
    project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL,
    surface TEXT NOT NULL, profile TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'observed',
    reason TEXT, input_id TEXT,
    PRIMARY KEY (project, tool, session, turn),
    FOREIGN KEY (project, tool, session) REFERENCES session(project, tool, session)
);
CREATE TABLE IF NOT EXISTS observation (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, tool TEXT NOT NULL, session TEXT NOT NULL,
    turn TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (project, tool, session) REFERENCES session(project, tool, session)
);
"""


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalized(path):
    return os.path.normcase(str(Path(path).resolve()))


def configured_path(path):
    """Preserve profile paths that share a physical transcript directory."""
    return os.path.normcase(os.path.abspath(path))


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def atomic_write(path, data, *, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{uuid4().hex}.pending")
    try:
        with pending.open("xb") as handle:
            if mode is not None and os.name == "posix":
                os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


@dataclass(frozen=True)
class Event:
    cwd: str
    tool: str
    surface: str
    profile: str
    session: str
    turn: str
    kind: str
    active: bool = False
    evaluation: bool = False
    transcript: str = ""
    prompt_hash: str = ""
    child_id: str = ""
    detail_hash: str = ""

    def __post_init__(self):
        if self.kind not in EVENT_KINDS or not all(identifier(key) for key in
                (self.tool, self.surface, self.profile, self.session, self.turn)):
            raise ValueError("Missing lifecycle identity")
        if not isinstance(self.cwd, str) or not Path(self.cwd).is_absolute():
            raise ValueError("Lifecycle cwd must be absolute")
        if self.transcript and (not Path(self.transcript).is_absolute() or len(self.transcript) > 32768):
            raise ValueError("Transcript reference must be an absolute path")
        for fingerprint in (self.prompt_hash, self.detail_hash):
            if fingerprint and not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                raise ValueError("Invalid fingerprint")
        if self.child_id and not identifier(self.child_id):
            raise ValueError("Invalid child id")

    @property
    def text(self):
        return json_text(asdict(self) | {"cwd": normalized(self.cwd)})


class Store:
    def __init__(self, directory, timeout=0.15):
        self.directory = Path(directory).resolve()
        self.database = self.directory / "learning.sqlite3"
        self.inbox = self.directory / "inbox"
        self.timeout = timeout

    def initialize(self):
        from .reflection import SCHEMA as REFLECTION_SCHEMA
        from .replay import SCHEMA as REPLAY_SCHEMA
        from .trials import SCHEMA as TRIAL_SCHEMA, SHARING_SCHEMA

        self.directory.mkdir(parents=True, exist_ok=True)
        with self.connection(create=True) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA + TRIAL_SCHEMA + REPLAY_SCHEMA + SHARING_SCHEMA + REFLECTION_SCHEMA)

    def ensure_learning_schema(self):
        from .reflection import SCHEMA as REFLECTION_SCHEMA
        from .trials import SHARING_SCHEMA

        with self.connection() as db:
            tables = db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
                AND name IN ('reflection', 'reflection_discard', 'lesson_source')""").fetchone()[0]
            if tables != 3:
                db.executescript("BEGIN IMMEDIATE;" + SHARING_SCHEMA + REFLECTION_SCHEMA + "COMMIT;")

    @contextmanager
    def connection(self, *, write=False, create=False):
        target = self.database if create else self.database.as_uri() + "?mode=rw"
        db = sqlite3.connect(target, timeout=self.timeout, isolation_level=None, uri=not create)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def register(self, project, root, aliases=()):
        if not identifier(project):
            raise ValueError("Invalid project ID")
        paths = {normalized(path) for path in (root, *aliases)}
        if not all(Path(path).is_dir() for path in paths):
            raise ValueError("Every registered root or alias must be a directory")
        self.initialize()
        try:
            with self.connection(write=True) as db:
                db.execute("INSERT OR IGNORE INTO project VALUES (?)", (project,))
                for path in sorted(paths):
                    row = db.execute("SELECT project FROM root WHERE path=?", (path,)).fetchone()
                    if row is not None and row["project"] != project:
                        raise ValueError(f"Root is owned by another project: {path}")
                    db.execute("INSERT OR IGNORE INTO root VALUES (?,?)", (path, project))
        except sqlite3.IntegrityError as error:
            raise ValueError("Project registration conflicts with a registered root") from error

    def bind(self, project, tool, surface, profile, sessions):
        if not all(identifier(key) for key in (project, tool, surface, profile)):
            raise ValueError("Invalid connection identity")
        row = (project, tool, surface, profile, configured_path(sessions))
        with self.connection(write=True) as db:
            old = db.execute(
                "SELECT sessions FROM binding WHERE project=? AND tool=? AND surface=? AND profile=?",
                row[:4],
            ).fetchone()
            if old is not None and old["sessions"] != row[4]:
                # Older stores recorded the resolved path, losing shared-directory identity.
                if old["sessions"] != normalized(row[4]):
                    raise ValueError("Existing connection has a different transcript root")
                db.execute("""UPDATE binding SET sessions=?
                    WHERE project=? AND tool=? AND surface=? AND profile=?""", (row[4], *row[:4]))
            db.execute("INSERT OR IGNORE INTO binding VALUES (?,?,?,?,?)", row)

    @staticmethod
    def _route(db, cwd):
        path = Path(normalized(cwd))
        matches = {row["project"] for row in db.execute("SELECT path,project FROM root")
                   if path.is_relative_to(row["path"])}
        if len(matches) == 1:
            return next(iter(matches)), None
        return None, "ambiguous-project" if matches else "outside-project"

    def route(self, cwd):
        with self.connection() as db:
            return self._route(db, cwd)[0]

    def outside_all_projects(self, cwd):
        with self.connection() as db:
            return self._route(db, cwd)[1] == "outside-project"

    @staticmethod
    def _root_for(db, project, path):
        choices = [Path(row["path"]) for row in
                   db.execute("SELECT path FROM root WHERE project=?", (project,))
                   if path.is_relative_to(row["path"])]
        return max(choices, key=lambda item: len(item.parts), default=None)

    def root_for(self, project, cwd):
        if not Path(cwd).is_absolute():
            return None
        path = Path(normalized(cwd))
        with self.connection() as db:
            found, _ = self._route(db, path)
            return self._root_for(db, found, path) if found == project else None

    def set_codex_user_scope(self, root, profiles, *, enabled):
        with self.connection(write=True) as db:
            sql = ("INSERT OR IGNORE INTO codex_user_scope VALUES (?,?,?)" if enabled else
                   "DELETE FROM codex_user_scope WHERE root=? AND surface=? AND profile=?")
            db.executemany(sql, ((normalized(root), surface, profile) for surface, profile in profiles))

    def clear_codex_user_scope(self, root):
        if self.database.is_file():
            with self.connection(write=True) as db:
                if self._has_user_scope(db):
                    db.execute("DELETE FROM codex_user_scope WHERE root=?", (normalized(root),))

    @staticmethod
    def _has_user_scope(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE name='codex_user_scope'").fetchone() is not None

    def codex_user_profiles(self, root):
        if not self.database.is_file():
            return set()
        with self.connection() as db:
            if not self._has_user_scope(db):
                return set()
            return {tuple(row) for row in db.execute(
                "SELECT surface,profile FROM codex_user_scope WHERE root=?", (normalized(root),))}

    def codex_user_roots(self, sessions):
        if not self.database.is_file():
            return []
        with self.connection() as db:
            if not self._has_user_scope(db):
                return []
            return [row["root"] for row in db.execute("""
                SELECT DISTINCT connection.root FROM codex_user_scope AS connection
                JOIN root ON root.path=connection.root
                JOIN binding ON binding.project=root.project AND binding.tool='codex'
                    AND binding.surface=connection.surface AND binding.profile=connection.profile
                WHERE binding.sessions=? ORDER BY connection.root
                """, (configured_path(sessions),))]

    def _codex_user_allowed(self, db, project, cwd, surface, profile):
        cwd = Path(normalized(cwd))
        root = self._root_for(db, project, cwd)
        if root is None or not self._has_user_scope(db):
            return False
        if not db.execute(
            "SELECT 1 FROM codex_user_scope WHERE root=? AND surface=? AND profile=?",
            (str(root), surface, profile),
        ).fetchone():
            return False
        # A separate repository under the linked root needs its own consent.
        return not any((path / ".git").exists() for path in (cwd, *cwd.parents)
                       if path.is_relative_to(root) and path != root)

    def codex_user_allowed(self, project, cwd, surface, profile):
        with self.connection() as db:
            return self._codex_user_allowed(db, project, cwd, surface, profile)

    def bindings(self, project):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM binding WHERE project=? ORDER BY tool,surface,profile", (project,))]

    def _preflight(self, db, event, *, codex_user=False):
        project, error = self._route(db, event.cwd)
        if error:
            return project, error
        if codex_user and (event.tool != "codex" or not self._codex_user_allowed(
            db, project, event.cwd, event.surface, event.profile
        )):
            return project, "not-connected"
        scope = (project, event.tool, event.surface, event.profile)
        if db.execute(
            "SELECT 1 FROM binding WHERE project=? AND tool=? AND surface=? AND profile=?", scope
        ).fetchone() is None:
            return project, "unbound"
        previous = db.execute(
            "SELECT surface,profile FROM session WHERE project=? AND tool=? AND session=?",
            (project, event.tool, event.session),
        ).fetchone()
        if previous is not None and tuple(previous) != (event.surface, event.profile):
            return project, "source-conflict"
        return project, None

    def ingest(self, event, *, spool=True, same_project=None, codex_user=False, deduplicate=False):
        if event.evaluation:
            return "excluded"
        with self.connection() as db:
            project, error = self._preflight(db, event, codex_user=codex_user)
        if error or (same_project is not None and project != same_project):
            return error or "scope-changed"
        text = event.text
        event_id = digest(json_text([project, text]).encode())
        try:
            with self.connection(write=True) as db:
                current, error = self._preflight(db, event, codex_user=codex_user)
                if error or current != project:
                    return error or "scope-changed"
                pair = (project, event.tool, event.session)
                scope = (event.surface, event.profile)
                db.execute("INSERT OR IGNORE INTO session VALUES (?,?,?,?,?)", (*pair, *scope))
                if event.kind != "child":
                    db.execute("""INSERT OR IGNORE INTO work
                        (project,tool,session,turn,surface,profile) VALUES (?,?,?,?,?,?)""",
                        (*pair, event.turn, *scope))
                inserted = db.execute("""INSERT OR IGNORE INTO observation
                    (id,project,tool,session,turn,kind,payload) VALUES (?,?,?,?,?,?,?)""",
                    (event_id, *pair, event.turn, event.kind, text)).rowcount
                if deduplicate and not inserted:
                    return "duplicate"
        except sqlite3.OperationalError as error:
            error_code = getattr(error, "sqlite_errorcode", 0)
            if not spool or error_code & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            suffix = "-user.json" if codex_user else ".json"
            pending_event = self.inbox / (event_id + suffix)
            envelope = [project, asdict(event), "codex-user"] if codex_user else [project, asdict(event)]
            body = json_text(envelope).encode()
            try:
                atomic_write(pending_event, body)
            except PermissionError:
                # Windows can deny replacing a duplicate that another writer has already saved.
                if pending_event.read_bytes() != body:
                    raise
            return "spooled"
        return "stored"

    def drain(self, *, limit=None):
        count = 0
        for path in sorted(self.inbox.glob("*.json"))[:limit]:
            try:
                project, body, *source = json.loads(path.read_text(encoding="utf-8"))
                if source not in ([], ["codex-user"]):
                    raise ValueError("Invalid spooled event source")
                self.ingest(Event(**body), spool=False, same_project=project, codex_user=bool(source))
            except FileNotFoundError:
                continue
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    break
                raise
            except (TypeError, ValueError):
                try:
                    path.replace(path.with_suffix(".invalid"))
                except FileNotFoundError:
                    pass
                continue
            path.unlink(missing_ok=True)
            count += 1
        return count

    def work(self, project):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM work WHERE project=? ORDER BY tool,session,turn", (project,))]

    def observations(self, project):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM observation WHERE project=? ORDER BY received_at,id", (project,))]

    def observed_turn(self, work):
        with self.connection() as db:
            return [Event(**json.loads(row["payload"])) for row in db.execute(
                "SELECT payload FROM observation WHERE project=? AND tool=? AND session=? AND turn=?",
                self.work_key(work))]

    @staticmethod
    def work_key(work):
        return tuple(work[key] for key in ("project", "tool", "session", "turn"))

    def finish(self, work, state, reason, input_id=None):
        if state not in ("confirmed", "excluded", "observed"):
            raise ValueError("Invalid completion state")
        with self.connection(write=True) as db:
            db.execute("""UPDATE work SET state=?,reason=?,input_id=?
                WHERE project=? AND tool=? AND session=? AND turn=? AND state='observed'""",
                (state, reason, input_id, *self.work_key(work)))

    def set_capability(self, project, tool, surface, profile, mode, state, evidence, *, preserve_passed=False):
        if mode not in CAPABILITIES or state not in STATES:
            raise ValueError("Invalid capability or status")
        with self.connection(write=True) as db:
            db.execute("""INSERT INTO capability VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(project,tool,surface,profile,mode)
                DO UPDATE SET state=excluded.state,evidence=excluded.evidence
                WHERE NOT ? OR capability.state != 'passed'""",
                (project, tool, surface, profile, mode, state, evidence, preserve_passed))

    def capabilities(self, project, surface=None):
        with self.connection() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM capability WHERE project=?", (project,))]
        result = []
        for binding in self.bindings(project):
            if surface and binding["surface"] != surface:
                continue
            states = {mode: {"state": "untested", "label": STATES["untested"], "evidence": None}
                      for mode in CAPABILITIES}
            for row in rows:
                if all(row[key] == binding[key] for key in ("tool", "surface", "profile")):
                    states[row["mode"]] = {"state": row["state"], "label": STATES[row["state"]],
                                           "evidence": row["evidence"]}
            result.append({key: binding[key] for key in ("tool", "surface", "profile")} | {"states": states})
        return result
