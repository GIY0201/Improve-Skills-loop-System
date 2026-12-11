"""Read-only checks for the steps that setup leaves to the user.

Codex runs a project hook only after the user trusts the project folder and
reviews the hook in Codex itself. This module reads the approvals that Codex
stored in each profile's config.toml and never writes them.
"""

import json
import os
import re
import sys
import tomllib
from pathlib import Path
from shlex import quote as posix_quote

from .adapters import antigravity, codex
from .install import COMMAND_MODULE, _installed_codex_user

PROJECT_MARKERS = (".git", ".codex", ".claude", ".agents", "pyproject.toml", "package.json",
                   "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "requirements.txt", "setup.py")
# Codex keeps a Unix socket under CODEX_HOME. Its path must be shorter than sun_path.
SOCKET_LIMIT = 104 if sys.platform == "darwin" else 108
SCAN_LIMIT = 500


def nested_projects(root):
    """Return child folders that look like separate projects when the root is not one."""
    root = Path(root)
    if (root / ".git").exists():
        return []
    try:
        children = sorted(child for child in root.iterdir() if child.is_dir() and not child.name.startswith("."))
    except OSError:
        return []
    found = [child.name for child in children[:SCAN_LIMIT]
             if any((child / marker).exists() for marker in PROJECT_MARKERS)]
    return found if len(found) >= 2 else []


def parent_folder_warning(root):
    found = nested_projects(root)
    if not found:
        return []
    names = ", ".join(found[:5]) + (", ..." if len(found) > 5 else "")
    return [f"{root} contains {len(found)} project folders ({names}). "
            "Run setup in each project folder you want to connect."]


def _snake(event):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", event).lower()


def _key(source, rest):
    return os.path.normcase(os.path.abspath(source)) + ":" + rest


def engine_hook_keys(hooks_file, *, user_scope=None):
    """Codex approval keys for the engine hooks in a project hooks.json."""
    try:
        document = json.loads(Path(hooks_file).read_bytes())
    except (OSError, ValueError):
        return []
    events = document.get("hooks") if isinstance(document, dict) else None
    keys = []
    for event, groups in (events.items() if isinstance(events, dict) else ()):
        for group_index, group in enumerate(groups if isinstance(groups, list) else []):
            hooks = group.get("hooks") if isinstance(group, dict) else None
            for hook_index, hook in enumerate(hooks if isinstance(hooks, list) else []):
                command = hook.get("command") if isinstance(hook, dict) else None
                if not isinstance(command, str) or COMMAND_MODULE not in command:
                    continue
                is_user = command.endswith(" hook --scope user")
                if user_scope is None or is_user == user_scope:
                    keys.append(_key(hooks_file, f"{_snake(event)}:{group_index}:{hook_index}"))
    return keys


def _config(home):
    try:
        return tomllib.loads((Path(home) / "config.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def _folder_trusted(config, root):
    projects = config.get("projects")
    if not isinstance(projects, dict):
        return False
    trusted = {os.path.normcase(os.path.abspath(path)) for path, entry in projects.items()
               if isinstance(entry, dict) and entry.get("trust_level") == "trusted"}
    # Codex trusts a Git checkout at its repository root.
    git_root = next((path for path in (root, *root.parents) if (path / ".git").exists()), None)
    candidates = {root} | ({git_root} if git_root else set())
    return any(os.path.normcase(str(path)) in trusted for path in candidates)


def _approved_keys(config):
    hooks = config.get("hooks")
    state = hooks.get("state") if isinstance(hooks, dict) else None
    approved = set()
    for key, entry in (state or {}).items():
        parts = key.rsplit(":", 3)
        if (len(parts) == 4 and isinstance(entry, dict) and entry.get("trusted_hash")
                and entry.get("enabled", True) is not False):
            approved.add(_key(parts[0], ":".join(parts[1:])))
    return approved


def needs_no_daemon(home):
    socket = Path(home) / "app-server-control" / "app-server-control.sock"
    return len(os.fsencode(str(socket))) >= SOCKET_LIMIT


def approval_command(home, root, *, windows=None):
    windows = os.name == "nt" if windows is None else windows
    flag = " --no-daemon" if needs_no_daemon(home) else ""
    if windows:
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"
        return (f"$env:CODEX_HOME = {quote(home)}; Set-Location -LiteralPath {quote(root)}; "
                f"codex{flag}; Remove-Item Env:CODEX_HOME")
    return f"cd {posix_quote(str(root))} && CODEX_HOME={posix_quote(str(home))} codex{flag}"


def _profiles(store, project):
    profiles = {}
    for binding in store.bindings(project):
        if binding["tool"] != "codex":
            continue
        home = Path(binding["sessions"]).parent
        entry = profiles.setdefault(os.path.normcase(str(home)), {"home": home, "surfaces": set(), "bindings": set()})
        entry["surfaces"].add(binding["surface"])
        entry["bindings"].add((binding["surface"], binding["profile"]))
    for entry in profiles.values():
        if "traycer-managed" in entry["surfaces"]:
            entry["label"] = f"Traycer managed Codex profile ({entry['home'].name})"
        elif entry["surfaces"] == {"traycer-ambient"}:
            entry["label"] = "Traycer Codex (default profile)"
        elif "traycer-ambient" in entry["surfaces"]:
            entry["label"] = "Codex CLI and Traycer Codex (default profile)"
        else:
            entry["label"] = "Codex CLI"
    return sorted(profiles.values(), key=lambda entry: ("traycer-managed" in entry["surfaces"], str(entry["home"])))


def codex_approval(store, project, root):
    """Folder trust and hook approvals that Codex recorded for this project, per profile."""
    root = Path(root).resolve()
    project_expected = set(engine_hook_keys(root / ".codex" / "hooks.json", user_scope=False))
    registered = store.codex_user_profiles(root)
    result = []
    for entry in _profiles(store, project):
        home = entry["home"].resolve()
        user = bool(entry["bindings"] & registered)
        if not user and not project_expected:
            continue
        expected = set(engine_hook_keys(home / "hooks.json", user_scope=True)) if user else project_expected
        config = _config(home)
        folder = None if config is None else _folder_trusted(config, root)
        keys = _approved_keys(config or {})
        approved = len(expected & keys)
        count = len(codex.EVENTS) if user else len(expected)
        fallback = user and bool(folder) and bool(project_expected) and project_expected <= keys
        installed = not user or (bool(expected) and _installed_codex_user(store, home))
        result.append({"profile": entry["label"], "home": str(home), "scope": "user" if user else "project",
                       "folder_trusted": folder, "hooks_approved": approved, "hooks_expected": count,
                       "approved": installed and (user or bool(folder)) and approved == count,
                       "project_fallback_approved": fallback,
                       "command": approval_command(home, root)})
    return result


def _approval_step(approvals):
    pending = [item for item in approvals if not item["approved"]]
    if not pending:
        return "Codex hooks are approved in every detected Codex profile." if approvals else None
    lines = ["Approve the Codex hooks. Run each command and open /hooks in that profile. "
             "User hooks are approved once per profile. For project hooks, also trust the folder if asked."]
    for item in pending:
        if item["folder_trusted"] is None:
            state = "config.toml could not be read"
        else:
            state = f"{item['scope']} hooks {item['hooks_approved']}/{item['hooks_expected']} approved"
            if item["scope"] == "project":
                folder = "trusted" if item["folder_trusted"] else "not trusted"
                state = f"folder {folder}, {state}"
            elif item["project_fallback_approved"]:
                state += ", approved project hooks remain available"
        lines.append(f"   {item['profile']}: {state}\n   {item['command']}")
    return "\n".join(lines)


def after_setup(store, result):
    """Warnings and next steps to show after setup or a dry run."""
    root = Path(result["root"])
    extra = {"warnings": parent_folder_warning(root)}
    if result["dry_run"]:
        return extra
    approvals = codex_approval(store, result["project"], root)
    steps = [step for step in (_approval_step(approvals),) if step]
    if any(item["tool"] == "antigravity" and item["surface"] != antigravity.ACP_SURFACE
           for item in result["connections"]):
        steps.append("Antigravity asks whether to trust this workspace's hooks when you open the "
                     "project. Allow it.")
    steps.append("Start a new chat or session. Clients read hook settings when a session starts.")
    steps.append("Check the connections with: skill-learning doctor --project .")
    return extra | {"codex_approval": approvals, "next_steps": steps}


def for_doctor(store, project, root):
    approvals = codex_approval(store, project, root)
    step = _approval_step(approvals)
    pending = step is not None and any(not item["approved"] for item in approvals)
    return {"codex_approval": approvals, "next_steps": [step] if pending else []}


def render(result):
    """Plain text for stderr, so stdout stays JSON."""
    if not isinstance(result, dict):
        return ""
    lines = [f"Warning: {warning}" for warning in result.get("warnings") or []]
    steps = result.get("next_steps") or []
    if steps:
        lines.append("Next steps:")
        lines.extend(f"{index}. {step}" for index, step in enumerate(steps, 1))
    return "\n".join(lines)
