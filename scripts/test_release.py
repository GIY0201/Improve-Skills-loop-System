"""Exercise the publication decisions without network access or real credentials."""
from pathlib import Path
import subprocess

import pytest

import release as r


TAG = "v1.2.3"


def metadata(hashes=None):
    hashes = hashes or {name: "a" * 64 for name in r.names(TAG)}
    gh = {"tag_name": TAG, "draft": False, "prerelease": False,
          "assets": [{"name": name, "digest": "sha256:" + digest, "state": "uploaded"}
                     for name, digest in hashes.items()]}
    pypi = {"info": {"name": r.PROJECT, "version": TAG[1:]},
            "urls": [{"filename": name, "digests": {"sha256": digest}, "yanked": False}
                     for name, digest in hashes.items()]}
    return gh, pypi


@pytest.mark.parametrize("tag", ["v1.2.4", "v1.2.3-rc1", "v1.2", "v01.2.3", "1.2.3"])
def test_tag_must_match_package(tmp_path, monkeypatch, tag):
    monkeypatch.chdir(tmp_path)
    Path("pyproject.toml").write_text(f'[project]\nname="{r.PROJECT}"\nversion="1.2.3"')
    assert r.package_tag(TAG) == TAG
    with pytest.raises(SystemExit):
        r.package_tag(tag)


def test_new_empty_complete_and_partial():
    gh, pypi = metadata()
    assert r.state(TAG, None, None) == "create"
    assert r.state(TAG, dict(gh, assets=[]), None) == "attach"
    assert r.state(TAG, gh, None) == "github-only"
    assert r.state(TAG, gh, pypi) == "complete"
    with pytest.raises(SystemExit):
        r.state(TAG, gh, pypi, {name: "b" * 64 for name in r.names(TAG)})
    with pytest.raises(SystemExit):
        r.state(TAG, None, pypi)


@pytest.mark.parametrize("fault", ["draft", "prerelease", "partial", "digest", "yanked", "missing"])
def test_never_overwrite_unconfirmed_release(fault):
    gh, pypi = metadata()
    if fault in ("draft", "prerelease"):
        gh[fault] = True
    elif fault == "partial":
        gh["assets"].pop()
    elif fault == "digest":
        pypi["urls"][0]["digests"]["sha256"] = "f" * 64
    elif fault == "yanked":
        pypi["urls"][0]["yanked"] = True
    else:
        pypi["urls"].pop()
    with pytest.raises(SystemExit):
        r.state(TAG, gh, pypi)


@pytest.mark.parametrize("annotated", [True, False])
def test_tag_and_main_must_still_match(monkeypatch, annotated):
    refs = "abc\trefs/heads/main\n"
    if annotated:
        refs += "xyz\trefs/tags/v1.2.3\nabc\trefs/tags/v1.2.3^{}\n"
    else:
        refs += "abc\trefs/tags/v1.2.3\n"
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: refs)
    r.check_target(TAG, "abc")
    refs = refs.replace("abc\trefs/heads/main", "def\trefs/heads/main")
    with pytest.raises(SystemExit):
        r.check_target(TAG, "abc")


@pytest.mark.parametrize("mode", ["github-only", "create"])
def test_no_rebuild_of_existing_assets_or_downgrade(mode, monkeypatch):
    monkeypatch.setattr(r, "inspect", lambda tag: mode)
    monkeypatch.setattr(r, "get_json", lambda url: {"info": {"version": "1.2.4"}})
    monkeypatch.setattr(r, "check_target", lambda *a: pytest.fail("not publishable"))
    with pytest.raises(SystemExit):
        r.plan(TAG, "abc")


@pytest.mark.parametrize("mode", ["create", "attach"])
def test_one_build_for_both_channels(tmp_path, monkeypatch, mode):
    for name in r.names(TAG):
        (tmp_path / name).write_bytes(name.encode())
    gh, pypi = metadata(r.files(TAG, tmp_path))
    calls = []

    def run(command, **kwargs):
        assert kwargs["check"] and "--clobber" not in command
        assert {p.name for p in command if isinstance(p, Path)} == r.names(TAG)
        if calls:
            assert command[:3] == ["uv", "--no-config", "publish"]
            assert kwargs["env"]["UV_PUBLISH_TOKEN"] == "fixture-only"
        else:
            assert command[:3] == ["gh", "release", "create" if mode == "create" else "upload"]
            assert "env" not in kwargs and (("--verify-tag" in command) == (mode == "create"))
        calls.append(command[0])

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(r, "inspect",
                        lambda tag, expected: r.state(tag, gh, pypi if len(calls) == 2 else None, expected))
    r.upload(TAG, mode, tmp_path, "fixture-only")
    assert calls == ["gh", "uv"]


def test_changed_asset_blocks_second_upload(tmp_path, monkeypatch):
    for name in r.names(TAG):
        (tmp_path / name).write_bytes(b"original")
    calls = []

    def run(command, **kwargs):
        calls.append(command[0])
        next(tmp_path.iterdir()).write_bytes(b"changed")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(r, "inspect", lambda *args: "github-only")
    with pytest.raises(SystemExit, match="Build changed"):
        r.upload(TAG, "create", tmp_path, "fixture-only")
    assert calls == ["gh"]


def test_completed_release_skips_build_and_upload(monkeypatch):
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kw: "")
    monkeypatch.setattr(r, "plan", lambda *a: "complete")
    monkeypatch.setattr(r, "build_local", lambda *a: pytest.fail("already published"))
    r.local(TAG, True)
