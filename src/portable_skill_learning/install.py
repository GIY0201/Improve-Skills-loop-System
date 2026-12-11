"""Project-local connector discovery and reversible hook setup."""

import json
import os
import shutil
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .adapters import antigravity, claude, codex
from .store import atomic_write, configured_path, digest, normalized


TARGETS = ("codex", "claude", "antigravity", "traycer", "traycer-acp")
ADAPTERS = {"codex": codex, "claude": claude, "antigravity": antigravity}
COMMAND_MODULE = "portable_skill_learning.cli"


@dataclass(frozen=True)
class Binding:
    tool: str
    surface: str
    profile: str
    sessions: str


def _managed_profiles(directory, subdirectory):
    if not directory.is_dir():
        return []
    return sorted(entry / subdirectory for entry in directory.iterdir()
                  if entry.is_dir() and (entry / subdirectory).is_dir())


def discover(targets):
    home = Path.home()
    requested = set(targets)
    auto = not requested
    traycer = home / ".traycer" / "host"
    accounts = traycer / "harness-accounts"
    bindings = []
    skipped = []

    for tool, client, default, variable, subdirectory, account_group in (
        ("codex", "codex", home / ".codex", "CODEX_HOME", "sessions", "codex"),
        ("claude", "claude", home / ".claude", "CLAUDE_CONFIG_DIR", "projects", "claude-code"),
    ):
        configured = Path(os.environ.get(variable) or default).expanduser()
        if tool in requested or (auto and (configured.is_dir() or shutil.which(client))):
            bindings.append(Binding(tool, "standalone", "standalone", configured_path(configured / subdirectory)))
        elif auto:
            skipped.append(tool)

        if "traycer" in requested or (auto and traycer.is_dir()):
            managed = _managed_profiles(accounts / account_group, subdirectory)
            if default.is_dir() or shutil.which(client) or managed or "traycer" in requested:
                bindings.append(Binding(tool, "traycer-ambient", "traycer-ambient",
                                        configured_path(default / subdirectory)))
            for path in managed:
                if configured_path(path) != configured_path(default / subdirectory):
                    profile = "traycer-" + digest(configured_path(path).encode())[:16]
                    bindings.append(Binding(tool, "traycer-managed", profile, configured_path(path)))

    standalone = home / ".gemini" / "antigravity-cli"
    desktop = home / ".gemini" / "antigravity"
    if (auto or "antigravity" in requested) and (standalone.is_dir() or shutil.which("agy")):
        bindings.append(Binding("antigravity", "standalone", "cli", configured_path(standalone / "brain")))
    if (auto or "antigravity" in requested) and desktop.is_dir():
        bindings.append(Binding("antigravity", "standalone-app", "app", configured_path(desktop / "brain")))
    if (auto or "antigravity" in requested) and not any(b.tool == "antigravity" for b in bindings):
        skipped.append("antigravity")

    acp = home / ".gemini" / "antigravity-acp"
    if ("traycer-acp" in requested or (auto or "traycer" in requested)
            and (acp.is_dir() or (traycer / "providers" / "antigravity").is_dir())):
        bindings.append(Binding("antigravity", antigravity.ACP_SURFACE, "traycer-acp", configured_path(acp / "brain")))
    elif "traycer" in requested:
        skipped.append("traycer-acp")
    return bindings, skipped


@contextmanager
def _lock(store):
    store.directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(store.directory / "setup-lock.sqlite3", timeout=10, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield
    finally:
        db.close()


def _project_root(store, root):
    root = Path(root).resolve(strict=True)
    if not root.is_dir() or Path.home().resolve().is_relative_to(root) or store.directory.is_relative_to(root):
        raise ValueError("Choose a project folder with the engine state stored outside it")
    return root


def _project_id(store, root):
    stable_id = "project-" + digest(normalized(root).encode())[:20]
    if not store.database.exists():
        return stable_id
    canonical = Path(normalized(root))
    with store.connection() as db:
        roots = {Path(row["path"]): row["project"] for row in db.execute("SELECT path,project FROM root")}
    overlaps = {project for path, project in roots.items()
                if canonical.is_relative_to(path) or path.is_relative_to(canonical)}
    if not overlaps:
        return stable_id
    if canonical in roots and overlaps == {roots[canonical]}:
        return roots[canonical]
    raise ValueError("Project overlaps a registered root. Use that root or a separate project folder.")


def _settings_path(root, tool):
    if tool == "claude":
        path = claude.hook_path(root, project_settings=True)
    else:
        path = ADAPTERS[tool].hook_path(root)
    if path.parent.resolve() != path.parent or path.is_symlink():
        raise ValueError(f"Hook settings must be a regular file within the project: {path}")
    return path


def _unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate settings key: {key}")
        obj[key] = value
    return obj


def _parse(raw):
    obj = json.loads(raw, object_pairs_hook=_unique_keys) if raw is not None else {}
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON settings object")
    return obj


def _read(path):
    return path.read_bytes() if path.exists() else None


def _engine_hook(value):
    if isinstance(value, dict):
        return (isinstance(value.get("command"), str) and COMMAND_MODULE in value["command"]
                or any(_engine_hook(item) for item in value.values()))
    if isinstance(value, list):
        return any(_engine_hook(item) for item in value)
    return False


def _serialize(document):
    return (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _receipt_path(store, root):
    return store.directory / "installations" / (digest(normalized(root).encode()) + ".json")


def _receipt(path, root):
    if not path.exists():
        return {"root": normalized(root), "hooks": {}}
    saved = _parse(path.read_bytes())
    if saved.get("root") != normalized(root) or not isinstance(saved.get("hooks"), dict):
        raise ValueError("Setup receipt does not belong to this project")
    return saved


def _remove(document, tool, entry):
    if tool == "antigravity":
        group = antigravity.HOOK_GROUP
        if (group in document and document[group] != entry["entries"]
                and not antigravity.is_input_only_upgrade(document[group], entry["entries"])):
            raise ValueError("The recorded Antigravity hook group was edited")
        document.pop(group, None)
        return
    events = document.get("hooks", {})
    if not isinstance(events, dict):
        raise ValueError("Expected a hooks object")
    for name, groups in entry["entries"].items():
        current = events.get(name, [])
        if not isinstance(current, list):
            raise ValueError(f"Expected a hook list for {name}")
        for group in groups:
            if current.count(group) > 1:
                raise ValueError(f"Ambiguous managed hook in {name}")
            if group in current:
                current.remove(group)
        if not current and name in entry["created_events"]:
            events.pop(name, None)
    if not events and entry["created_hooks"]:
        document.pop("hooks", None)


def _prepare(path, tool, store, prior):
    raw = _read(path)
    document = _parse(raw)
    generated = ADAPTERS[tool].generated_hooks(store)
    if prior:
        _remove(document, tool, prior)
    if (tool == "antigravity" and antigravity.HOOK_GROUP in document) or _engine_hook(document):
        raise ValueError(f"Another engine installation already owns hooks in {path}")
    if tool == "antigravity":
        entry = {"entries": generated[antigravity.HOOK_GROUP], "created_file": raw is None}
        document.update(generated)
    else:
        created_hooks = "hooks" not in document
        hooks = document.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"Expected a hooks object in {path}")
        generated = generated["hooks"]
        entry = {"entries": generated, "created_file": raw is None, "created_hooks": created_hooks,
                 "created_events": [name for name in generated if name not in hooks]}
        for name, groups in generated.items():
            current = hooks.setdefault(name, [])
            if not isinstance(current, list):
                raise ValueError(f"Expected a hook list for {name} in {path}")
            current.extend(groups)
    if prior:
        # Persist the original ownership boundary through reinstalls.
        entry.update({key: value for key, value in prior.items() if key != "entries"})
        if (entry["entries"] != prior["entries"] and not (tool == "antigravity"
                and antigravity.is_input_only_upgrade(prior["entries"], entry["entries"]))):
            raise ValueError(f"The hook executable changed. Run teardown before reinstalling: {path}")
    return entry, raw, _serialize(document)


def _contains_groups(events, expected):
    return isinstance(events, dict) and all(
        isinstance(events.get(event), list) and all(group in events[event] for group in groups)
        for event, groups in expected.items()
    )


def _prepare_codex_user(store, home, *, remove=False):
    path = home / "hooks.json"
    if path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError(f"Codex user hook settings must be a regular profile file: {path}")
    raw = _read(path)
    document = _parse(raw)
    expected = codex.generated_hooks(store, user_scope=True)["hooks"]
    hooks = document.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"Expected a hooks object in {path}")
    changed = False
    for event, groups in expected.items():
        current = hooks.get(event, [])
        if not isinstance(current, list):
            raise ValueError(f"Expected a hook list for {event} in {path}")
        owned = [group for group in current if _codex_user_group(group)]
        if owned and owned != groups:
            raise ValueError(f"A different skill-learning installation already owns user hooks in {path}")
        if remove and owned:
            for group in owned:
                current.remove(group)
            changed = True
        elif not remove and not owned:
            hooks[event] = current + groups
            changed = True
    return path, raw, _serialize(document) if changed else raw


def uninstall_codex_user(store, targets):
    bindings, _ = discover(targets)
    homes = sorted({Path(row.sessions).parent for row in bindings if row.tool == "codex"})
    with _lock(store):
        changes = []
        for home in homes:
            connected = store.codex_user_roots(home / "sessions")
            if connected:
                raise ValueError("Disconnect or move these projects to project hooks first: " + ", ".join(connected))
            changes.append(_prepare_codex_user(store, home, remove=True))
        _write_changes(changes)
    return {"updated_hook_files": [str(path) for path, before, after in changes if before != after]}


def _codex_user_group(group):
    callbacks = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(callbacks, list):
        return False
    for callback in callbacks:
        command = callback.get("command") if isinstance(callback, dict) else None
        if isinstance(command, str) and COMMAND_MODULE in command and command.endswith(" hook --scope user"):
            return True
    return False


def _installed_codex_user(store, home):
    path = home / "hooks.json"
    if not path.is_file() or path.is_symlink() or path.parent.resolve() != path.parent:
        return False
    document = _parse(path.read_bytes())
    return _contains_groups(document.get("hooks"), codex.generated_hooks(store, user_scope=True)["hooks"])


def connected_tools(store, root, project, *, codex_binding=None):
    """Find installed connectors even when registration and evidence outlive teardown."""
    bindings = store.bindings(project)
    receipt_path = _receipt_path(store, root)
    hooks = _receipt(receipt_path, root)["hooks"]
    connected = set()
    for tool in {row["tool"] for row in bindings if row["tool"] in ADAPTERS}:
        if tool == "codex":
            authorized = store.codex_user_profiles(root)
            current = [codex_binding] if codex_binding is not None else bindings
            if any((row["surface"], row["profile"]) in authorized and row["tool"] == "codex"
                   and _installed_codex_user(store, Path(row["sessions"]).parent) for row in current):
                connected.add(tool)
                continue
        paths = [_settings_path(root, tool)]
        if tool == "claude":
            paths.append(claude.hook_path(root))
        for path in paths:
            if path.is_symlink() or not path.is_file():
                continue
            document = _parse(path.read_bytes())
            managed = hooks.get(tool)
            generated = ADAPTERS[tool].generated_hooks(store)
            expected = managed["entries"] if managed and path == paths[0] else generated.get("hooks")
            if tool == "antigravity":
                expected = managed["entries"] if managed else generated[antigravity.HOOK_GROUP]
                current = document.get(antigravity.HOOK_GROUP)
                matches = current == expected or antigravity.is_input_only_upgrade(current, expected)
            else:
                matches = _contains_groups(document.get("hooks"), expected)
            if matches:
                connected.add(tool)
                break
    if receipt_path.is_file() and not hooks and any(row["surface"] == antigravity.ACP_SURFACE for row in bindings):
        connected.add("antigravity")
    return connected


def bind_surface(store, project, tool, surface, profile, sessions):
    store.bind(project, tool, surface, profile, sessions)
    if surface == antigravity.ACP_SURFACE:
        for mode in ("apply", "compare"):
            store.set_capability(project, tool, surface, profile, mode, "unsupported",
                                 "Traycer ACP supports selected transcript import only")


def _write_changes(changes):
    for path, original, outcome in changes:
        if path.is_symlink() or path.parent.resolve() != path.parent or _read(path) != original:
            raise ValueError(f"Hook settings changed during setup. Retry after checking {path}")
        if original == outcome:
            continue
        if outcome is None:
            path.unlink()
        else:
            mode = stat.S_IMODE(path.stat().st_mode) if original is not None else 0o600
            atomic_write(path, outcome, mode=mode)


def setup(store, root, targets=(), *, dry_run=False, codex_scope="user"):
    root = _project_root(store, root)
    if codex_scope not in ("user", "project"):
        raise ValueError("Invalid Codex hook scope")
    if dry_run:
        return _setup(store, root, targets, dry_run=True, codex_scope=codex_scope)
    with _lock(store):
        return _setup(store, root, targets, dry_run=False, codex_scope=codex_scope)


def _setup(store, root, targets, *, dry_run, codex_scope):
    bindings, skipped = discover(targets)
    if not bindings:
        raise ValueError("No supported client found. Start the client once or select --target explicitly.")
    project = _project_id(store, root)
    previous = store.bindings(project) if store.database.exists() else []
    receipt_path = _receipt_path(store, root)
    receipt = _receipt(receipt_path, root)
    changes = []
    files = []
    tools = sorted({b.tool for b in bindings if b.surface != antigravity.ACP_SURFACE})
    if "claude" in tools:
        local = claude.hook_path(root)
        if local.is_file() and _engine_hook(_parse(local.read_bytes())):
            raise ValueError("Remove the previous engine hook from Claude settings.local.json before setup")
    for tool in tools:
        if tool == "codex" and codex_scope == "user":
            continue
        path = _settings_path(root, tool)
        entry, original, outcome = _prepare(path, tool, store, receipt["hooks"].get(tool))
        receipt["hooks"][tool] = entry
        changes.append((path, original, outcome))
        files.append(str(path))

    resolved = []
    for binding in bindings:
        matching = [row for row in previous if (row["tool"], row["surface"]) == (binding.tool, binding.surface)
                    and row["sessions"] == binding.sessions]
        if len(matching) > 1:
            raise ValueError(f"Choose a unique profile for {binding.tool}/{binding.surface}")
        profile = matching[0]["profile"] if matching else binding.profile
        if any((row["tool"], row["surface"], row["profile"]) == (binding.tool, binding.surface, profile)
               and row["sessions"] != binding.sessions for row in previous):
            raise ValueError(f"Existing {binding.tool}/{profile} uses a different transcript root")
        resolved.append(Binding(binding.tool, binding.surface, profile, binding.sessions))

    codex_profiles = [row for row in resolved if row.tool == "codex"]
    user_files = []
    if codex_scope == "user":
        homes = sorted({Path(row.sessions).parent for row in codex_profiles})
        for home in homes:
            change = _prepare_codex_user(store, home)
            changes.append(change)
            user_files.append(str(change[0]))

    if not dry_run:
        store.register(project, root)
        for binding in resolved:
            bind_surface(store, project, binding.tool, binding.surface, binding.profile, binding.sessions)
        # Record the exact entries before touching the project, so interruption is recoverable.
        atomic_write(receipt_path, _serialize(receipt), mode=0o600)
        _write_changes(changes)
        if codex_profiles:
            store.set_codex_user_scope(root, [(row.surface, row.profile) for row in codex_profiles],
                                       enabled=codex_scope == "user")

    connections = []
    for binding in resolved:
        mode = "project-hook"
        if binding.surface == antigravity.ACP_SURFACE:
            mode = "import-only"
        elif binding.tool == "codex" and codex_scope == "user":
            mode = "user-hook"
        connections.append({"tool": binding.tool, "surface": binding.surface,
                            "profile": binding.profile, "mode": mode})
    return {"project": project, "root": str(root), "dry_run": dry_run, "hook_files": files,
            "codex_user_hook_files": user_files, "connections": connections, "not_detected": skipped}


def teardown(store, root):
    root = _project_root(store, root)
    with _lock(store):
        receipt_path = _receipt_path(store, root)
        receipt = _receipt(receipt_path, root)
        changes = []
        for tool, entry in receipt["hooks"].items():
            path = _settings_path(root, tool)
            raw = _read(path)
            if raw is None:
                continue
            document = _parse(raw)
            before = _serialize(document)
            _remove(document, tool, entry)
            after = _serialize(document)
            if document and _engine_hook(document) and before == after:
                raise ValueError(f"The managed hook could not be matched in {path}")
            if not document and entry["created_file"]:
                changes.append((path, raw, None))
            elif before != after:
                changes.append((path, raw, after))
        _write_changes(changes)
        store.clear_codex_user_scope(root)
        receipt_path.unlink(missing_ok=True)
        return {"root": str(root), "updated_hook_files": [str(path) for path, _, _ in changes],
                "state_retained": True}
