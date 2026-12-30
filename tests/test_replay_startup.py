"""Never start a model or rely on installed credentials in replay contract tests."""

import io
import json
from types import SimpleNamespace

import pytest

from portable_skill_learning import replay


def request(tmp_path):
    return replay.ReplayInput(tmp_path, tmp_path, "example", (), "hash", None, "", "fixture", "medium", 3)


def codex_process(monkeypatch, replies):
    state = SimpleNamespace(sent=[], starts=0)

    def start(command, **options):
        state.starts += 1
        state.command = command
        state.env = options["env"]
        return SimpleNamespace(
            stdin=SimpleNamespace(write=lambda line: state.sent.append(json.loads(line)),
                                  flush=lambda: None, close=lambda: None),
            stdout=io.StringIO("".join(json.dumps(row) + "\n" for row in replies)),
            wait=lambda timeout: 0,
        )

    monkeypatch.setattr(replay.shutil, "which", lambda _: "codex")
    monkeypatch.setattr(replay.subprocess, "Popen", start)
    return state


def handshake():
    return [{"id": 1, "result": {}}, {"id": 2, "result": {"account": {"type": "chatgpt"}}},
            {"id": 3, "result": {"thread": {"id": "t", "ephemeral": True},
                                 "model": "fixture", "reasoningEffort": "medium"}},
            {"id": 4, "result": {"data": [{"name": "hooks", "enabled": False}]}}]


@pytest.mark.parametrize("number,method", list(enumerate(
    ["initialize", "account/read", "thread/start", "experimentalFeature/list", "turn/start"], 1)))
def test_codex_rpc_failure_identifies_stage_no_raw_message_or_retry(tmp_path, monkeypatch, number, method):
    replies = handshake()[:number-1]
    replies.append({"id": number, "error": {"code": -32600, "message": "failed to load configuration /PRIVATE/path",
                                            "data": {"token": "PRIVATE"}}})
    state = codex_process(monkeypatch, replies)
    with pytest.raises(replay.ReplayError) as caught:
        replay.run_codex(request(tmp_path))
    reason = str(caught.value)
    assert method in reason and "-32600" in reason and "configuration" in reason
    assert "PRIVATE" not in reason
    assert state.starts == 1 and state.sent[-1]["method"] == method
    assert sum(row["method"] == "turn/start" for row in state.sent) == int(number == 5)


@pytest.mark.parametrize("feature", ["hooks", "apps", "plugins", "memories", "chronicle"])
def test_codex_profile_overrides_and_fail_closed_second_page(tmp_path, monkeypatch, feature):
    replies = handshake()
    replies[-1]["result"]["nextCursor"] = "next"
    replies.append({"id": 4, "result": {"data": [{"name": feature, "enabled": True}]}})
    state = codex_process(monkeypatch, replies)
    with pytest.raises(replay.ReplayError, match="isolation"):
        replay.run_codex(request(tmp_path))
    assert state.env["CODEX_HOME"] == str(tmp_path)
    assert set(['sandbox_mode="read-only"', 'approval_policy="never"', "features.plugins=false",
                "features.memories=false", "features.chronicle=false", "mcp_servers={}"]) <= set(state.command)
    assert state.sent[-1]["params"]["cursor"] == "next"
    assert not any(row["method"] == "turn/start" for row in state.sent)


@pytest.mark.parametrize("tools", [[], ["Bash"]])
def test_claude_review_uses_isolated_settings_and_checks_native_proof(tmp_path, monkeypatch, tools):
    monkeypatch.setattr(replay.shutil, "which", lambda _: "claude")

    def fake(argv, env, **options):
        assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
        assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path)
        assert env[replay.EVALUATION] == "1"
        assert json.loads(argv[argv.index("--settings")+1])["disableAllHooks"] is True
        assert argv[argv.index("--tools")+1] == "" and "--strict-mcp-config" in argv
        assert "--no-session-persistence" in argv
        data = [dict(type="system", subtype="init", tools=tools, mcp_servers=[], model="fixture", session_id="s"),
                dict(type="assistant", message=dict(model="fixture", content=[dict(type="text", text="ok")])),
                dict(type="result", subtype="success", session_id="s", result="ok", is_error=False)]
        return SimpleNamespace(returncode=0, stdout="\n".join(map(json.dumps, data)))

    monkeypatch.setattr(replay.subprocess, "run", fake)
    if tools:
        with pytest.raises(replay.ReplayError):
            replay.run_claude(request(tmp_path))
    else:
        assert replay.run_claude(request(tmp_path))["text"] == "ok"
