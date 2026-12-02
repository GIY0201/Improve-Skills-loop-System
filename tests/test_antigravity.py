import json
import re

import pytest

from portable_skill_learning.adapters import antigravity
from portable_skill_learning.cli import _dispatch, _parser
from portable_skill_learning.reflection import DRAFT_PREFIX, ReflectionBook
from portable_skill_learning.store import Event, Store, digest
from portable_skill_learning.trials import TrialBook
from portable_skill_learning.worker import process

CONVERSATION = "4b480115-49d5-47b9-8fdc-f79881f7b669"


@pytest.fixture
def scoped(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    sessions = tmp_path / "brain"
    path = sessions.joinpath(CONVERSATION, *antigravity.TRANSCRIPT)
    path.parent.mkdir(parents=True)
    store = Store(tmp_path / "state")
    store.register("p", root)
    store.bind("p", "antigravity", "standalone", "ambient", sessions)
    payload = {"hookEventName": "PreInvocation", "cwd": str(root), "workspacePaths": [str(root)],
               "conversationId": CONVERSATION, "transcriptPath": str(path), "lastUserInput": "repeat"}
    return store, root, path, payload


def _input(index, text="repeat", **changes):
    return {"step_index": index, "type": "USER_INPUT", "source": "USER_EXPLICIT", "status": "DONE",
            "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n",
            **changes}


def _write(path, *rows):
    path.write_bytes("".join(json.dumps(row) + "\n" for row in rows).encode())


@pytest.mark.parametrize("surface", ("standalone", "standalone-app"))
def test_distinct_repeated_prompts_and_delayed_step_remain_observations(scoped, tmp_path, surface):
    store, root, path, payload = scoped
    if surface == "standalone-app":
        source = tmp_path / "app-brain"
        path = source.joinpath(CONVERSATION, *antigravity.TRANSCRIPT)
        path.parent.mkdir(parents=True)
        store.bind("p", "antigravity", surface, "ambient", source)
        payload = dict(payload, cwd=str(root), transcriptPath=str(path))
    first = _input(0)
    response = {"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE"}
    second = _input(2)
    _write(path, first, response)
    antigravity.capture(store, dict(payload, initialNumSteps=1))
    antigravity.capture(store, dict(payload, initialNumSteps=1, invocationNum=1))
    antigravity.capture(store, dict(payload, initialNumSteps=3))
    assert len(store.observations("p")) == 1
    path.write_bytes(path.read_bytes() + json.dumps(second).encode()[:20])
    antigravity.capture(store, dict(payload, initialNumSteps=3))
    assert len(store.work("p")) == 1
    _write(path, first, response, second)
    antigravity.capture(store, dict(payload, initialNumSteps=3))
    for reason, continuing in (("NO_TOOL_CALL", True), ("USER_CANCELED", False), ("NO_TOOL_CALL", False)):
        antigravity.capture(store, dict(payload, hookEventName="Stop", terminationReason=reason,
                                        continuationActive=continuing))
    result = process(store, "p")
    assert result["confirmed"] == 0 and result["observed"] == 2
    assert [(row["turn"], row["state"]) for row in store.work("p")] == [
        ("step-0", "observed"), ("step-2", "observed")]
    assert {row["surface"] for row in store.work("p")} == {surface}
    assert {json.loads(row["payload"])["prompt_hash"] for row in store.observations("p")} == {digest(b"repeat")}


def test_import_requires_bound_scope_and_never_promotes_completion(scoped, tmp_path):
    store, root, path, payload = scoped
    other = tmp_path / "other"
    other.mkdir()
    store.register("other", other)
    _write(path, _input(0), _input(1, source="SYSTEM"), _input(2, status="ERROR"))
    antigravity.capture(store, dict(payload, initialNumSteps=1, workspacePaths=[str(root), str(other)]))
    antigravity.capture(store, dict(payload, initialNumSteps=1, lastUserInput="different"))
    assert not store.work("p")
    with pytest.raises(ValueError, match="one bound"):
        antigravity.import_transcript(store, "p", root, "unauthorized-profile", path)
    with pytest.raises(ValueError, match="one bound"):
        antigravity.import_transcript(store, "other", other, "ambient", path)
    for _ in range(2):
        result = antigravity.import_transcript(store, "p", root, "ambient", path)
        assert result["input_steps"] == {"step-0": "stored"}
    assert len(store.observations("p")) == 1
    states = store.capabilities("p")[0]["states"]
    assert [states[mode]["state"] for mode in ("collect", "apply", "compare")] == [
        "insufficient", "untested", "untested"]


def test_antigravity_cli_setup_leaves_existing_settings_and_rejects_other_surface(scoped):
    store, root, path, _ = scoped
    parser = _parser()
    args = parser.parse_args(["bind", "--tool", "antigravity", "--project", str(root),
                              "--profile", "ambient", "--surface", "traycer-managed",
                              "--sessions", str(path.parents[3])])
    with pytest.raises(ValueError, match="standalone CLI"):
        _dispatch(args, store)
    settings = antigravity.install_hooks(store, root)
    assert antigravity.install_hooks(store, root) == settings
    assert antigravity.uninstall_hooks(store, root)
    settings.write_bytes(b'{"existing": {}}')
    with pytest.raises(ValueError, match="existing"):
        antigravity.install_hooks(store, root)
    with pytest.raises(ValueError, match="outside this package"):
        antigravity.uninstall_hooks(store, root)
    assert settings.read_bytes() == b'{"existing": {}}'


def test_traycer_acp_uses_selected_transcript_import_only(scoped, tmp_path):
    store, _, _, _ = scoped
    project = tmp_path / "acp-project"
    project.mkdir()
    sessions = tmp_path / "acp-brain"
    transcript = sessions.joinpath(CONVERSATION, *antigravity.TRANSCRIPT)
    transcript.parent.mkdir(parents=True)
    store.register("acp", project)
    parser = _parser()
    connection = ["--project", str(project), "--profile", "ambient", "--surface", "traycer-acp",
                  "--sessions", str(sessions)]
    with pytest.raises(ValueError, match="reserved for Antigravity"):
        _dispatch(parser.parse_args(["bind", *connection]), store)
    _dispatch(parser.parse_args(["bind", "--tool", "antigravity", *connection]), store)
    with pytest.raises(ValueError, match="selected transcript import only"):
        antigravity.install_hooks(store, project)
    assert not (project / ".agents" / "hooks.json").exists()

    _write(transcript, _input(0), _input(1, source="SYSTEM"), _input(2))
    with pytest.raises(ValueError, match="one bound"):
        antigravity.capture(store, {"hookEventName": "PreInvocation", "cwd": str(project),
            "workspacePaths": [str(project)], "initialNumSteps": 1, "conversationId": CONVERSATION,
            "transcriptPath": str(transcript), "lastUserInput": "repeat"})
    assert not store.work("acp")
    command = ["import-antigravity", "--project", str(project), "--profile", "ambient",
               "--transcript", str(transcript)]
    for _ in range(2):
        result = _dispatch(parser.parse_args(command), store)
        assert set(result["input_steps"]) == {"step-0", "step-2"}
    assert len(store.observations("acp")) == 2
    assert all(row["state"] == "observed" for row in store.work("acp"))
    assert process(store, "acp")["confirmed"] == 0
    states = store.capabilities("acp", "traycer-acp")[0]["states"]
    assert [states[mode]["state"] for mode in ("collect", "apply", "compare")] == [
        "insufficient", "unsupported", "unsupported"]


def test_antigravity_trial_notice_and_native_read_are_attributed(scoped, tmp_path):
    store, root, path, payload = scoped
    store.bind("p", "codex", "standalone", "fixture", tmp_path / "codex")
    book = TrialBook(store)

    def create_version(tag):
        source = Event(str(root), "codex", "standalone", "fixture", "source", tag, "input")
        store.ingest(source)
        work = next(row for row in store.work("p") if row["turn"] == tag)
        store.finish(work, "confirmed", "fixture", tag)
        return book.propose(work, {"skill": "example", "trigger": "repeat",
                                   "procedure": f"Procedure {tag}", "verification": "Verify fixture",
                                   "artifact_hash": digest(tag.encode())})

    version = create_version("v1")
    book.activate("p", "antigravity", "ambient", "example", version, compatible=True)
    first = _input(0)
    _write(path, first)
    hook = dict(payload, initialNumSteps=1)
    notice = antigravity.capture(store, hook)["injectSteps"]
    pinned = notice[0]["systemMessage"]["systemMessage"].splitlines()[-1].removeprefix("example: ")
    assert antigravity.capture(store, hook) is None

    plan = {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
            "tool_calls": [{"name": "read_file", "args": {"Path": pinned}}]}
    line_text = book.version("p", version)["body"].splitlines()
    body = "\n".join(f"{index}: {text}" for index, text in enumerate(line_text, 1))
    result = {"step_index": 2, "type": "GENERIC", "source": "MODEL", "status": "DONE",
              "content": f"Showing lines 1-{len(line_text)} of {len(line_text)}\n{body}"}
    _write(path, first, plan)
    assert process(store, "p")["reads"] == 0
    _write(path, first, plan, dict(result, content=result["content"] + " tampered"))
    assert process(store, "p")["reads"] == 0
    _write(path, first, plan, result, _input(3))
    assert antigravity.capture(store, dict(payload, initialNumSteps=4)) is None
    assert process(store, "p")["reads"] == 1
    assert process(store, "p")["reads"] == 0
    assert book.usages("p")[0]["version"] == version

    version_two = create_version("v2")
    book.keep("p", "antigravity", "ambient", "example", version)
    book.activate("p", "antigravity", "ambient", "example", version_two, compatible=True)
    _write(path, first, plan, result, _input(3), _input(4))
    assert "injectSteps" in antigravity.capture(store, dict(payload, initialNumSteps=5))
    assert book.rollback("p", "antigravity", "ambient", "example") == version
    _write(path, first, plan, result, _input(3), _input(4), _input(5))
    assert "injectSteps" in antigravity.capture(store, dict(payload, initialNumSteps=6))


def test_antigravity_can_author_with_the_current_model_and_share_after_stop(scoped, tmp_path, monkeypatch):
    store, root, path, payload = scoped
    text = "From now on, add one source line below the title when writing a summary."
    source = _input(0, text)
    response = {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
                "content": "Understood."}
    _write(path, source, response)
    hook = dict(payload, initialNumSteps=1, lastUserInput=text)
    assert antigravity.capture(store, hook) is None
    stop = dict(hook, hookEventName="Stop", executionNum=0, continuationActive=False,
                terminationReason="NO_TOOL_CALL", fullyIdle=True)
    assert antigravity.capture(store, dict(stop, lastUserInput="another turn")) is None
    assert antigravity.capture(store, dict(stop, fullyIdle=False)) is None
    assert antigravity.capture(store, dict(stop, terminationReason="USER_CANCELED")) is None
    continuation = antigravity.capture(store, stop)
    assert continuation["decision"] == "continue"
    token = re.search(rf"\b{DRAFT_PREFIX} ([a-f0-9]{{32}})\b", continuation["reason"])[1]
    draft = {"skill": "summary", "base": None, "triggers": ["summary"],
             "procedure": "Add the source below the title.", "verification": "Check the line below the title.",
             "basis": "user-correction", "evidence": text}
    assert antigravity.capture(store, stop) is None
    assert process(store, "p")["proposals"] == []
    _write(path, source, response, dict(response, step_index=2, content="", tool_calls=[
        {"name": "run_command", "args": {"CommandLine": f"echo {DRAFT_PREFIX}"}}]),
        {"step_index": 3, "type": "GENERIC", "source": "MODEL", "status": "DONE", "content":
         f"Created At: 2026-12-02T15:00:00+09:00\nCommand exited with code 0.\n\nCommand output:\n"
         f"{DRAFT_PREFIX} {token} {json.dumps(draft)}\n"},
        dict(response, step_index=4, content="I will add the source."))
    launched = []
    monkeypatch.setattr(antigravity, "launch_settlement", lambda _, value: launched.append(value))
    assert antigravity.capture(store, dict(stop, executionNum=1, continuationActive=True)) is None
    assert launched == [token]
    assert ReflectionBook(store).pending("p")[0]["turn"] == "step-0"
    store.bind("p", "codex", "standalone", "receiver", tmp_path / "codex")
    result = process(store, "p")
    version, = result["proposals"]
    assert result["confirmed"] == 1
    assert {item["current"] for item in TrialBook(store).active("p")} == {version}
    assert TrialBook(store).version("p", version)["tool"] == "antigravity"
