"""Write local metadata for Codex hook diagnostics in one isolated project."""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


EVENTS = {"UserPromptSubmit", "Stop", "SubagentStop"}
PROMPT_FIXTURES = {
    "ALPHA 한 단어로만 답해": "A",
    "BETA 한 단어로만 답해": "B",
}
REPLY_FIXTURES = {"ALPHA": "A", "BETA": "B"}


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        return value
    return None


def profile_home():
    configured = os.environ.get("CODEX_HOME")
    if not configured:
        return "ambient"
    path = Path(configured).resolve()
    if path == Path.home() / ".codex":
        return "ambient"
    managed_base = Path.home() / ".traycer" / "host" / "harness-accounts" / "codex"
    if path.is_relative_to(managed_base):
        return "traycer-managed"
    return "other"


def make_record(payload, root, revision):
    event = payload.get("hook_event_name")
    cwd = payload.get("cwd")
    if not isinstance(event, str) or event not in EVENTS:
        return None
    if not isinstance(cwd, str) or not cwd or Path(cwd).resolve() != root:
        return None

    if event == "UserPromptSubmit":
        fixture_text = payload.get("prompt")
        fixtures = PROMPT_FIXTURES
    else:
        fixture_text = payload.get("last_assistant_message")
        fixtures = REPLY_FIXTURES
    fixture = fixtures.get(fixture_text.strip()) if isinstance(fixture_text, str) else None

    stop_active = payload.get("stop_hook_active")
    record = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "revision": revision,
        "profile_home": profile_home(),
        "session_id": identifier(payload.get("session_id")),
        "turn_id": identifier(payload.get("turn_id")),
        "fixture": fixture,
        "stop_hook_active": stop_active if isinstance(stop_active, bool) else None,
    }
    if event == "SubagentStop":
        record["agent_id"] = identifier(payload.get("agent_id"))
        record["agent_type"] = identifier(payload.get("agent_type"))
    return record


def write_record(directory, record):
    directory.mkdir(exist_ok=True)
    destination = directory / f"{uuid4()}.json"
    temporary = destination.with_suffix(".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False)
            output.write("\n")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--revision", choices=("initial", "changed"), required=True)
    args = parser.parse_args()

    try:
        root = args.root.resolve(strict=True)
        payload = json.load(sys.stdin.buffer)
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        record = make_record(payload, root, args.revision)
        if record is not None:
            fault = root / ".codex" / "fail-next-stop"
            if record["event"] == "Stop":
                try:
                    fault.unlink()
                except FileNotFoundError:
                    pass
                else:
                    raise OSError("requested one-time diagnostic write failure")
            write_record(root / ".probe-events", record)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Codex diagnostic hook failed ({type(error).__name__})", file=sys.stderr)
        return 1

    print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
