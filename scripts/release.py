"""Check release state, or build and release a stable tag without an Actions runner."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request

REPO = "GIY0201/Improve-Skills-loop-System"
PROJECT = "improve-skills-loop-system"
REMOTE = f"https://github.com/{REPO}.git"
STABLE = r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def number(version):
    require(re.fullmatch(STABLE, version), f"Not a stable X.Y.Z version: {version}")
    return tuple(map(int, version.split(".")))


def package_tag(tag=None):
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    require(project["name"] == PROJECT, "Unexpected project")
    number(project["version"])
    expected = "v" + project["version"]
    require(tag is None or tag == expected, f"Expected tag {expected}")
    return expected


def names(tag):
    base = PROJECT.replace("-", "_") + "-" + tag[1:]
    return {base + "-py3-none-any.whl", base + ".tar.gz"}


def files(tag, directory):
    paths = list(Path(directory).iterdir())
    require({p.name for p in paths} == names(tag), "Expected only the wheel and sdist")
    require(all(p.is_file() and not p.is_symlink() for p in paths), "Invalid distribution")
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def check_target(tag, commit):
    ref = f"refs/tags/{tag}"
    output = subprocess.check_output(
        ["git", "ls-remote", REMOTE, "refs/heads/main", ref, ref + "^{}"], text=True)
    refs = {name: sha for sha, name in (line.split() for line in output.splitlines())}
    require(refs.get(ref + "^{}", refs.get(ref)) == commit == refs.get("refs/heads/main"),
            "Release must point to the tested commit at the tip of main")


def get_json(url, *, allow_missing=False):
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if allow_missing and exc.code == 404:
            return None
        raise


def state(tag, release, pypi, expected=None):
    """Only a missing or asset-free release can accept new uploads."""
    if release is not None:
        require(release["tag_name"] == tag and release["draft"] is False
                and release["prerelease"] is False, "Not the requested stable release")
    assets = [] if release is None else release["assets"]
    if not assets and pypi is None:
        return "create" if release is None else "attach"
    require(len(assets) == 2 and all(a["state"] == "uploaded" for a in assets),
            "Missing or partial GitHub assets. Do not replace existing files.")
    hashes = {a["name"]: a["digest"].removeprefix("sha256:") for a in assets
              if a["digest"] and re.fullmatch(r"sha256:[a-f0-9]{64}", a["digest"])}
    require(hashes.keys() == names(tag), "Incorrect GitHub files or digests")
    require(expected is None or expected == hashes, "GitHub differs from this build")
    if pypi is None:
        return "github-only"
    require(pypi["info"]["version"] == tag[1:] and pypi["info"]["name"] == PROJECT,
            "Unexpected PyPI version or name")
    uploads = pypi["urls"]
    require(len(uploads) == 2 and all(f["yanked"] is False for f in uploads)
            and {f["filename"]: f["digests"]["sha256"] for f in uploads} == hashes,
            "GitHub and PyPI files are incomplete, yanked, or different")
    return "complete"


def inspect(tag, expected=None):
    github = get_json(f"https://api.github.com/repos/{REPO}/releases/tags/{tag}",
                      allow_missing=True)
    pypi = get_json(f"https://pypi.org/pypi/{PROJECT}/{tag[1:]}/json", allow_missing=True)
    return state(tag, github, pypi, expected)


def plan(tag, commit):
    result = inspect(tag)
    if result == "complete":
        return result
    require(result != "github-only",
            "GitHub already has assets. Re-run only the failed PyPI job with the original build.")
    latest = get_json(f"https://pypi.org/pypi/{PROJECT}/json")["info"]["version"]
    require(number(tag[1:]) > number(latest), "Refusing to publish an older version")
    check_target(tag, commit)
    return result


def verify(tag, expected=None, *, before_publish=False):
    wanted = "github-only" if before_publish else "complete"
    for delay in (0, 2, 4, 8, 16):
        if delay:
            time.sleep(delay)
        result = inspect(tag, expected)
        if result == wanted:
            print(f"{tag}: {result}, verified {', '.join(sorted(names(tag)))}")
            return
        require(result != "complete", "Already published, refusing to upload again")
    raise SystemExit(f"Expected {wanted}, observed {result}")


def build_local(work, commit, tag):
    # A clean checkout keeps untracked files and installed user hooks out of the build.
    checkout = work / "src"
    dist = work / "dist"
    home = work / "home"
    home.mkdir()
    subprocess.run(["git", "clone", "--quiet", "--no-local", "--no-checkout",
                    ".", checkout], check=True)
    subprocess.run(["git", "checkout", "--quiet", "--detach", commit], cwd=checkout, check=True)
    uv = ["uv", "--no-config"]
    env = {"PATH": os.environ["PATH"], "HOME": str(home),
           "PYTHONNOUSERSITE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    for key in ("UV_PYTHON_INSTALL_DIR", "UV_CACHE_DIR", "SYSTEMROOT", "TMPDIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    for version in ("3.11", "3.12", "3.13", "3.14"):
        print(f"Testing Python {version}", flush=True)
        subprocess.run([*uv, "run", "--isolated", "--no-project", "--python", version,
                        "--with", "pytest", "python", "-m", "pytest", "-q",
                        "tests", "scripts/test_release.py"], cwd=checkout, env=env, check=True)
    subprocess.run(["git", "diff", "--exit-code", "HEAD"], cwd=checkout, check=True)
    subprocess.run([*uv, "build", "--python", "3.14", "--no-create-gitignore", "--out-dir",
                    dist], cwd=checkout, env=env, check=True)
    files(tag, dist)
    wheel, = dist.glob("*.whl")
    subprocess.run([*uv, "run", "--no-project", "--isolated", "--offline", "--python", "3.14",
                    "--with", wheel, "skill-learning", "update", "--status"],
                   cwd=work, env=env, check=True)
    return dist


def upload(tag, mode, dist, token):
    require(mode in ("create", "attach") and token, "Upload not authorized")
    expected = files(tag, dist)
    paths = [dist / filename for filename in sorted(expected)]
    gh = ["gh", "release", "create" if mode == "create" else "upload", tag,
          *paths, "--repo", REPO]
    if mode == "create":
        gh.extend(["--verify-tag", "--generate-notes"])
    subprocess.run(gh, check=True)
    verify(tag, expected, before_publish=True)
    require(files(tag, dist) == expected, "Build changed before PyPI upload")
    subprocess.run(["uv", "--no-config", "publish", "--trusted-publishing", "never",
                    "--publish-url", "https://upload.pypi.org/legacy/", *paths],
                   env={"PATH": os.environ["PATH"], "HOME": str(dist.parent / "home"),
                        "UV_PUBLISH_TOKEN": token}, cwd=dist.parent, check=True)
    verify(tag, expected)


def local(tag, publish):
    token = os.environ.pop("UV_PUBLISH_TOKEN", None)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"]),
            "Start from a clean checkout")
    if publish:
        if plan(tag, commit) == "complete":
            print(f"{tag}: already published and verified, no changes")
            return
        require(token, "Provide a one-use UV_PUBLISH_TOKEN for this release")
    with tempfile.TemporaryDirectory(prefix="release-") as temp:
        dist = build_local(Path(temp), commit, tag)
        if not publish:
            print("Rehearsal passed. No uploads.")
            return
        mode = plan(tag, commit)
        if mode != "complete":
            upload(tag, mode, dist, token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "plan", "verify", "attached", "local"])
    parser.add_argument("--tag")
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--publish", action="store_true", help="Upload a tested local build")
    args = parser.parse_args()
    require(not args.publish or (args.action == "local" and args.tag),
            "--publish requires local and an explicit --tag")
    tag = package_tag(args.tag)
    if args.action == "check":
        print(tag)
    elif args.action == "local":
        local(tag, args.publish)
    elif args.action == "plan":
        result = plan(tag, os.environ["GITHUB_SHA"])
        print(f"{tag}: {result}")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print(f"mode={result}", file=out)
    else:
        require(args.action != "attached" or args.dist, "Expected --dist")
        verify(tag, files(tag, args.dist) if args.dist else None,
               before_publish=args.action == "attached")


if __name__ == "__main__":
    main()
