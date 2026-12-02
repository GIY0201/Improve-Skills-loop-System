# Improve-Skills-loop-System

A local skill-learning engine for Codex, Claude Code, Antigravity and Traycer.
It registers the project you choose, connects supported clients through project
hooks, and keeps trial versions and verification evidence in a local SQLite store.

## Install and connect a project

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/), and
set up the AI clients you want to use. The package requires Python 3.11 or newer.
Open a terminal in the project you want to connect.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
skill-learning setup
```

If the terminal cannot find `skill-learning`, run `uv tool update-shell` and
open a new terminal. To install and connect the current project in one line:

**PowerShell**

```powershell
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash or Zsh**

```sh
uv tool install 'git+https://github.com/GIY0201/Improve-Skills-loop-System.git' && "$(uv tool dir --bin)/skill-learning" setup
```

`setup` detects local clients and binds their transcript directories. It adds
the engine's hooks to the three project settings files below and preserves
existing settings and hook entries. You can preview the changes or limit the
installation to particular clients:

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

Reopen the project or start a new session after setup. Follow the client's
official trust prompts before running hooks. In Codex, review the definitions
with `/hooks`. Setup does not approve hooks, sign in, or create a scheduled task.
The generated project settings contain machine-specific paths. Keep these
entries local when committing shared settings files.

## Supported connections

| Client | Project settings | Available workflow |
| --- | --- | --- |
| Codex CLI and Traycer Codex | `.codex/hooks.json` | Automatic event intake and trial notices, local verification and replay |
| Claude Code and Traycer Claude Code | `.claude/settings.json` | Automatic event intake and trial notices, local verification and replay |
| Antigravity App and CLI | `.agents/hooks.json` | Input observation and opt-in trial notices with native file-read evidence |
| Traycer Antigravity ACP | Transcript binding | Import a selected transcript. Automatic trial application and replay are unsupported. |

Traycer's ambient connections use the default Codex and Claude homes. Managed
connections are detected from local Traycer account profiles with an existing
sessions or projects directory. If you use a custom transcript directory, bind it
explicitly with `skill-learning bind --help`. For ACP, select a transcript from the
registered project and pass its full path to the importer:

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

## Use and remove

After a supported turn completes, run `skill-learning work --project .` to
reconcile its native record. Corrections with verified output can produce a trial
version. Use `skill-learning status --project .` to see the versions and
`skill-learning activate --help` to choose one explicitly. Use `review --help`
for Codex and Claude replay and `rollback --help` to restore a prior version.

Run these commands from a connected project when removing the engine:

```text
skill-learning teardown
uv tool uninstall portable-skill-learning
```

`teardown` removes the hook entries installed by setup in that project. It
retains existing settings, local evidence and the project registration. Run it
in every connected project before uninstalling the CLI.

## Development

```text
uv run --no-project --with pytest python -m pytest
```
