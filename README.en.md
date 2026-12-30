# Improve Skills Loop System

**English** · [한국어](README.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md)

**Teach one agent a rule and reuse it with another in the same project.** Ask Claude Code to put the source under each summary title. The next time you ask Codex for a summary, it can pick up that rule.

![Claude Code learns where the source belongs. Codex can use the verified procedure on the next summary in the same project.](docs/images/loop.en.svg)

The system works with Codex, Claude Code, Antigravity and Traycer. Connected clients share **the procedure and how to check it**. The original conversation stays in its client. Skill versions and evaluation results live in a local SQLite database.

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and set up at least one supported client. The package needs Python 3.11 or newer. If necessary, uv downloads it for you. Run these commands **inside the project you want to connect**.

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

`setup` registers the transcript folders of detected clients and adds learning hooks while preserving existing settings and hooks. To preview changes, replace the second command with `skill-learning setup --dry-run`. Repeat only the setup step for each additional project.

The first interactive `setup` asks when to review skills daily across all connected projects. Enter local time such as `07:30` to opt in. Model charges may apply. Press Enter to skip and suppress later prompts. Existing schedules are preserved. For scripts, use `--daily-at 07:30` or `--skip-daily`. Noninteractive setup without a time and `--dry-run` never register a job.

1. **Check the hooks.** In each Codex profile, inspect and approve the new hooks in `/hooks`. Review the workspace trust prompt if Antigravity shows one. Claude Code needs no separate approval step.
2. **Start a new chat.** Clients load hooks when a session starts. A chat that was open during setup will miss them.
3. **Check the connection.** Use the commands below to see any remaining setup steps and, after your first task, active versions and read records.

```text
skill-learning doctor --project .
skill-learning status --project .
```

<details>
<summary>If the command is missing or you prefer a single install command</summary>

If `skill-learning` is missing, run `uv tool update-shell` and open a new terminal. For a fresh installation, you can install and connect the current project in one command.

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash / Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
```

</details>

## How a rule reaches the next task

1. **Reflect.** A lasting instruction such as “from now on”, three turns, or six tool calls can trigger a short review at the end of a turn. The current model proposes a skill only for a reusable correction or a fix demonstrated by a successful check.
2. **Verify.** The engine checks that the turn finished and that the cited evidence matches the client's own record before storing the procedure and its check. The review uses the current session's model and tool permissions.
3. **Share a trial.** Newly connected profiles in this project receive the shared trial too. Profiles already trying a different version of the same skill wait until that trial is kept or rolled back.
4. **Reuse.** When a request matches a saved task phrase, the hook asks the agent to read that specific version. Look under `active` in `status` for versions and `usage` for evidence of reads.

`skill-learning work --project .` retries pending proposals and lists profiles still trying another version.

`work` and live `daily-review` recheck missing reads from long conversations. A Codex turn containing shell notices can prove a read with a matching issued receipt and full text. It cannot teach a rule. `reads_recorded` counts new daily read records. Check the actual answer separately for application.

<details>
<summary>Try a correction that can be checked against a file</summary>

In a sample project, send these five lines as a single message. After the agent updates `summary.md` and the turn ends, run `skill-learning work --project .`. The `verification` path is relative to the project. The check looks for an exact line matching `expected` in the changed file. Inspect its position under the title yourself.

```text
SKILL CORRECTION summary-source
trigger: document summary
procedure: Write the summary in summary.md with a source line directly under the title.
verification: summary.md
expected: Source · notes.md
```

</details>

## Supported clients and connections

By default, `setup` connects every detected client. Repeat `--target` to select only the clients you want. For example, `--target codex --target traycer` connects the standalone Codex CLI alongside Traycer.

| `--target` | Client and hook location | Supported features |
|---|---|---|
| `codex` | Codex CLI · `$CODEX_HOME/hooks.json` | End-of-turn learning, shared trials, native verification and replay |
| `claude` | Claude Code · `.claude/settings.json` | End-of-turn learning, shared trials, native verification and replay |
| `antigravity` | Antigravity App / CLI · `.agents/hooks.json` | Learning from input matched to a parent `Stop`, shared trials and verified file reads |
| `traycer` | Default and managed Codex and Claude Code profiles in Traycer | Corresponding client workflows and ACP import when detected |
| `traycer-acp` | Traycer Antigravity ACP · transcript directory | Selected transcript import only, no hooks |

<details>
<summary>Setup examples and Codex approvals</summary>

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

Codex uses `~/.codex/hooks.json` by default. It collects evidence only for approved projects and selected profiles. Approve the hooks again if their definitions change. If user hooks are unavailable, `skill-learning setup --target codex --codex-scope project` installs `.codex/hooks.json` instead. Codex may also request folder trust. Keep settings with machine-specific paths local.

`setup` prints per-profile launch commands in the terminal and in `next_steps` in the JSON output. It adds `--no-daemon` for long Traycer-managed paths to avoid `path must be shorter than SUN_LEN`. Use `doctor` to check folder trust and the number of approved hooks.

</details>

<details>
<summary>Offer to connect new folders at startup</summary>

```text
skill-learning onboarding-install --dry-run
skill-learning onboarding-install
```

This adds a startup check to detected Codex and Claude Code profiles, including Traycer profiles. Approve it in Codex `/hooks` and start a new session. In an unconnected folder, choose Connect before the first task to run setup, Skip for this session, or Exclude to suppress future prompts for that folder.

Restore the prompt with `skill-learning onboarding-exclude --project <folder> --include` or remove the startup check with `skill-learning onboarding-install --remove`.

</details>

<details>
<summary>Missing clients, Traycer profiles and ACP import</summary>

`No supported client found` means setup could not locate a client folder or executable on `PATH`. Start the client once and retry, or choose the relevant command below.

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

Codex and Claude can connect before first launch using `~/.codex/sessions` and `~/.claude/projects` or their equivalents under `CODEX_HOME` and `CLAUDE_CONFIG_DIR`. Launch Antigravity once to create its folders first.

`--target traycer` excludes standalone clients. Add `--target codex` or `--target claude` for those. Ambient connections use the clients' default homes. Managed profiles are detected through `sessions` or `projects` under Traycer accounts. See `skill-learning bind --help` for custom paths. For ACP, provide the full path to a selected transcript in the registered project.

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

</details>

## Automatic SkillOpt-style evaluation and improvement

This mode is off by default. Replace `MODEL_ID` with an exact model ID for the signed-in account. Defaults are Codex, `standalone` and `medium`. Add `--profile traycer-ambient` for Traycer or `--tool claude` for Claude Code.

```text
skill-learning optimize --project . --model MODEL_ID --dry-run
skill-learning optimize --project . --model MODEL_ID --enable
skill-learning daily-review --dry-run
```

`--enable` saves project settings without making model calls or registering an OS task. Schedule `daily-review` as described below. It selects one skill per project, giving manual packs priority and reserving their skills for manual evaluation. Use `skill-learning optimize --project .` to run now with saved settings, or add `--disable` to stop scheduled optimization. For a one-off run specify `--model MODEL_ID` without `--enable`.

The selected model receives the skill text and creates four synthetic, text-only cases across two topics. Separate sessions compare the profile's previous version (or no skill) with the trial and grade both sides twice, hiding version labels and reversing order. Clear results automatically keep or roll back that profile's trial. With an inconclusive result and at least one missed check, the editor can revise the procedure and verification once using question scores. The revision must beat both versions on four fresh cases before adoption. It becomes the project's shared version unless superseded by a newer correction. An inconclusive revision leaves the original trial in place.

Expect 11 additional calls for an early decision and up to 33 for the full cycle. Set `--budget` from 1 to 33 per invocation. A `partial` run resumes automatically. Retry an `error` manually after fixing the cause. Use a new `--round` to revisit an `extend` result. Inspect `optimization_config` and `optimizations` in `skill-learning status --project .`. Cases, answers and scores are stored locally in SQLite. Synthetic answers cannot verify actual command execution or file changes.

## Manually decide whether to keep a trial

![Compare two versions on the same task. Readers score the outputs without seeing version names. You decide what to do next.](docs/images/review.en.svg)

Sharing a trial and evaluating it are separate steps. Run or schedule `skill-learning review` to replay the same task in isolated Codex or Claude Code sessions, once per version. For a first version, the baseline runs without the skill. These evaluations use additional model calls.

**One case is enough to try the workflow.** A keep or rollback recommendation requires two cases per topic across two topics, with distinct fixed materials for each topic. Readers score the same questions twice without seeing version names and record whether the source material was preserved. Submit their observations with `skill-learning assess`.

| Recommendation | What the evidence shows |
|---|---|
| `keep` | All four trials preserve the source and improve more than the variation between readings. |
| `extend` | Evidence is insufficient, gains are small, or results are mixed. |
| `rollback` | With a complete evidence set, a trial loses source information or at least two pairs decline beyond scoring variation. |

<details>
<summary>Run a comparison, score it and apply your decision</summary>

Run `skill-learning status --project .`. In `active`, take `profile` and `skill` for the command and copy `current` into `trial` below. Set `model` and `effort` to values available to your signed-in profile. Save one to four cases that you set aside when creating the trial in `review.json`.

```json
{
  "trial": "replace-with-current-version",
  "model": "replace-with-model-id",
  "effort": "medium",
  "cases": [
    {
      "id": "case-1",
      "prompt": "Summarize this note from launch.md. The pilot starts on Friday.",
      "rubric": "Does the summary retain Friday and cite launch.md directly below the title?",
      "materials": {}
    }
  ]
}
```

This example tests the mechanics. For a full assessment, give each case a unique `id` and a `topic`. In `materials` map each UTF-8 file's path, relative to the folder containing `review.json`, to its SHA-256 hash.

```text
skill-learning review --project . --profile standalone --skill summary-source --round round-1 --manifest review.json
```

The default is Codex. Add `--tool claude` for Claude Code. Repeating the same round reuses finished results and runs only missing comparisons. Change `--round` when changing tools, profiles, trials or manifests.

After blind scoring, save `scores.json` in this format. Match `case` to the case ID and copy each side's `evidence.runtime_id` from `completed`. Replace the illustrative booleans with actual reader observations. Each inner list gives pass/fail results for the same questions in the same order.

```json
{
  "pairs": [
    {
      "case": "case-1",
      "baseline": {
        "runtime_id": "replace-with-baseline-id",
        "scores": [[true, false], [true, false]],
        "preserved": true
      },
      "trial": {
        "runtime_id": "replace-with-trial-id",
        "scores": [[true, true], [true, true]],
        "preserved": true
      }
    }
  ]
}
```

```text
skill-learning assess --project . --review REVIEW_ID --evidence scores.json
```

Replace `REVIEW_ID` with the review's `id`. Recommendations do not switch versions. For `keep`, use `current` as `VERSION_ID`. Rollback restores the profile's previous selection. Run **only the command you choose** below, adding `--tool claude` for Claude Code. Run neither to extend the trial.

```text
skill-learning keep --project . --profile standalone --skill summary-source --version VERSION_ID
```

```text
skill-learning rollback --project . --profile standalone --skill summary-source
```

</details>

## Schedule evaluations

The scheduler prioritizes prepared cases and can generate and score tasks for projects with automatic mode enabled. A `daily-review` state of `complete` means the scan finished. Check `attempted_reviews` and `waiting_projects` for review attempts and projects still waiting.

Run `skill-learning daily-review --dry-run` to check each project without calling a model.

- For `no-active-trial`, inspect `active` and `reflections` in `skill-learning status --project .`. Newly discarded drafts have a `reason`. The code `evidence-not-verified` means the excerpt could not be verified against a user correction or successful check.
- For `no-manifest`, choose a tool and profile in `trial_targets`. Copy its `trial` into the review JSON and save it at the given `manifest` path. Exclude requests from earlier turns cited as evidence for the skill.
- For `invalid-manifest`, check the filename and JSON format. A state of `ready` means a comparison was selected. Material checksums and runtime authorization are checked during execution.

<details>
<summary>Check all connected projects daily</summary>

If you skipped scheduling, run `skill-learning daily-install --at 07:30` later. This uses launchd on macOS, Task Scheduler on Windows and a systemd user timer on Linux. Manage existing jobs in the OS scheduler. The Windows example specifies the account.

```powershell
skill-learning daily-review --dry-run
skill-learning daily-install --account "$env:USERDOMAIN\$env:USERNAME" --at 05:00
```

The default path is `~/.portable-skill-learning/daily-reviews/<project-id>/review-queue/<skill>.json`. Place the manifest and its materials in the project's queue shown in the preview. Name the JSON file after the skill. Each run discovers connected projects and starts or resumes at most one ready comparison per project. Results go to `daily-reviews/last-run.json` under the state directory.

The default tool is Codex. Add `"tool": "claude"` to a Claude Code manifest. If `profile` is absent, the runner prefers `traycer-ambient` and can use another matching profile. To retain existing queues, repeat `--queue PROJECT DIRECTORY` in the preview and `daily-install` commands.

</details>

<details>
<summary>Schedule one specific review on Windows</summary>

Open PowerShell in the project. Replace the profile, skill and time below. Include the UTC offset in `--due`. The example runs at 05:00 in Korea.

```powershell
skill-learning schedule `
  --project . --profile 'standalone' --skill 'example-skill' `
  --round 'round-1' --manifest '.\review.json' `
  --account (whoami) --due '2027-01-15T05:00:00+09:00'
```

Look up the returned task name in Task Scheduler. The account must be signed in. A missed run may start after the machine wakes.

</details>

<details>
<summary>Schedule a fixed round on Windows, Linux or macOS</summary>

These examples run a particular `review.json` at 05:00 local time. Completed results for the same round are reused. Give each project its own task name and absolute paths. Use the connected account and ensure `codex` is on its `PATH`. For a custom state directory, put `--state <absolute-path>` before `review` or `schedule`.

**Windows** · In [Task Scheduler](https://learn.microsoft.com/en-us/windows/win32/taskschd/starting-an-executable-daily), create a daily trigger and a **Start a program** action. Set the program to the path from `(Get-Command skill-learning).Source`. Adapt these arguments.

```text
review --project "C:\path\to\project" --profile standalone --skill example-skill --round round-1 --manifest "C:\path\to\review.json"
```

**Linux / macOS** · Save this as `run-skill-review.sh`. Find the executables with `command -v skill-learning` and `command -v codex`. Replace the paths, profile and skill.

```sh
#!/bin/sh
set -eu
export PATH="/absolute/path/to/codex-bin:$PATH"
exec "/absolute/path/to/skill-learning" review \
  --project "/absolute/path/to/project" --profile standalone \
  --skill example-skill --round round-1 --manifest "/absolute/path/to/review.json"
```

**Linux · [systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)**

`~/.config/systemd/user/skill-review.service`

```ini
[Service]
Type=oneshot
ExecStart=/bin/sh "/absolute/path/to/run-skill-review.sh"
```

`~/.config/systemd/user/skill-review.timer`

```ini
[Timer]
OnCalendar=*-*-* 05:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

Save both files, enable the timer and check the next run.

```sh
systemctl --user daemon-reload
systemctl --user enable --now skill-review.timer
systemctl --user list-timers skill-review.timer
```

**macOS · [launchd](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)**

`~/Library/LaunchAgents/com.example.skill-review.plist`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>com.example.skill-review</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/sh</string>
      <string>/absolute/path/to/run-skill-review.sh</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
      <key>Hour</key>
      <integer>5</integer>
      <key>Minute</key>
      <integer>0</integer>
    </dict>
  </dict>
</plist>
```

Validate the file, load it and inspect the job from your signed-in account.

```sh
plutil -lint "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl print "gui/$(id -u)/com.example.skill-review"
```

</details>

## Update and removal

**Automatic updates from stable GitHub releases are opt-in.** Starting with 0.1.8, an input in a connected project or a `daily-review` run can start a background check once every 24 hours. No checks run while idle. For a standard uv installation on 0.1.7 or earlier, upgrade once with the first command before enabling updates.

```text
uv tool upgrade improve-skills-loop-system
skill-learning update --enable
```

Use `skill-learning update --status` for settings and the last result, `--check` for a read-only version check, `--now` for a one-time upgrade, and `--disable` to stop automatic checks or before uninstalling. Per-user settings live in `~/.portable-skill-learning/updates`, independent of `--state`.

Only standard unpinned uv tool installs qualify. To switch a Git, local or pinned install to the stable channel, run `uv tool install --force --reinstall improve-skills-loop-system` once after 0.1.8 ships, then enable updates. Skip this command to retain a pin.

The updater requires a newer stable GitHub tag and matching GitHub, PyPI and downloaded wheel SHA-256 hashes. It verifies the previous wheel first, leaves the current version intact on lookup or verification failure and attempts recovery if installation or the CLI check fails. It leaves project data, learned skills and hooks alone. [Release instructions](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/docs/releasing.md)

To move an existing project to user hooks, rerun `skill-learning setup` with the original targets. Project hooks stay available while you approve user hooks. The same Codex event is processed once even if both hooks receive it. Saved evidence and schedules are retained.

<details>
<summary>Install from GitHub or migrate from the old PyPI package</summary>

To install the latest commit from `main` before a release, you need Git.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

For migration from `portable-skill-learning`, first run `skill-learning teardown` in every connected project to remove the old hook connections. Saved skills and evidence remain.

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

Run `skill-learning setup` again with each project's previous targets, approve the new Codex hooks if applicable, then open a new session.

</details>

<details>
<summary>Disconnect projects and uninstall the package</summary>

Run `skill-learning teardown` in each connected project. This revokes its user-hook connection and removes managed project hooks while preserving existing settings and evidence. Once all projects are disconnected, remove the shared Codex learning hooks.

```text
skill-learning codex-user-uninstall
```

If enabled, remove the startup check with `skill-learning onboarding-install --remove`. Finally, run `uv tool uninstall improve-skills-loop-system`.

</details>

## Design and development

Two projects informed the design. Nous Research's [Hermes Agent](https://github.com/NousResearch/hermes-agent) inspired learning reusable skills from corrections and verified fixes during work. Microsoft's [SkillOpt](https://github.com/microsoft/SkillOpt) inspired testing changes on tasks held back from the edit. You can try a rule on the next task and use the comparison to decide whether to keep it.

Run the tests from the [repository](https://github.com/GIY0201/Improve-Skills-loop-System) root. See `skill-learning <command> --help` for individual command options.

```text
uv run --no-project --with pytest python -m pytest
```

[MIT license](LICENSE)
