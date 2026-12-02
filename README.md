# Improve-Skills-loop-System

[English](#english) | [한국어](#한국어)

## English

Improve-Skills-loop-System lets a coding agent learn a reusable procedure from
ordinary work and share the resulting skill with other connected agents in the
same project. It runs with Codex, Claude Code, Antigravity and Traycer. Skill
versions and test results live in a local SQLite database.

### Where the design comes from

The engine combines ideas from two projects.

[Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research
writes its own skills while it works. When it finds a working path after errors,
or when the user corrects its approach, it saves the procedure as a skill and
loads that skill on later tasks of the same kind. A background review after each
turn can also propose skill changes. Hermes does not rerun tasks to check whether
a change helped.

[SkillOpt](https://github.com/microsoft/SkillOpt) from Microsoft trains a skill
document with scored runs. The agent runs tasks with the current skill, a
separate model turns the results into small edits, and an edit is accepted only
if it raises the score on tasks that were held out. SkillOpt-Sleep runs this
process overnight on past sessions of local coding agents. The method needs tasks
that can be scored, and each candidate edit costs extra model calls.

From Hermes Agent, this engine takes automatic learning during work. From
SkillOpt, it takes a separate acceptance test. The previous version and the
trial run on the same input, and the engine recommends keeping the trial when
its scores improve by more than the spread between repeated scorings.

### How it works

1. Work normally. A lasting correction, three conversation turns, or six tool
   calls can trigger a short end-of-turn review. The model already in the chat
   decides whether a reusable correction or a verified fix is worth saving.
2. The engine confirms the finished turn and checks the cited evidence against
   the client's own record. It saves the procedure and how to check it. Other
   clients receive the skill, while the source conversation stays in its client.
3. The same version becomes a trial for the connected profiles in that project.
   A profile already trying another version of that skill gets the shared trial
   after its current trial is kept or rolled back. Rollback restores that
   profile's previous selection. New connected profiles get the shared trial
   automatically.
4. When a later request matches a task phrase, the hook asks the agent to read
   that exact version. `skill-learning status --project .` shows reflections,
   active versions and verified reads. `skill-learning work --project .` retries
   pending lessons and lists profiles still working through another trial.

For example, tell Claude, “From now on, put a source line right under the title of
each document summary.” If Claude saves that procedure, Codex or Gemini can use
it on the next matching summary request in the same project. The review step
uses the current session's model and tool permissions.

<details>
<summary>File-verified correction format</summary>

You can submit a correction in this format and run `skill-learning work
--project .` after the turn. The engine checks that the project file changed
during the completed turn and contains the expected line.

   ```text
   SKILL CORRECTION <skill-name>
   trigger: <words that identify the task>
   procedure: <steps to follow>
   verification: <file path relative to the project>
   expected: <line the file must contain>
   ```

</details>

### Compare a trial before keeping it

1. `skill-learning review` takes a fixed input from a manifest file and runs it
   in isolated Codex or Claude Code sessions, once with the previous version and
   once with the trial. If some runs fail, the finished results are kept and a
   resumed review runs only the missing ones.
2. `skill-learning assess` records scores from readers who do not know which
   version produced each output. From these scores the engine recommends keeping
   the trial, extending it or rolling it back. Apply the result with `keep` or
   `rollback`.
3. On Windows, `skill-learning schedule` registers the review in Task Scheduler.
   If the computer is asleep at the scheduled time, the review runs after it
   wakes.

### Install and connect a project

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and set up
the AI clients you want to use. The package requires Python 3.11 or newer, and uv
downloads one if none is installed. Open a terminal in the project you want to
connect.

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

If the terminal cannot find `skill-learning`, run `uv tool update-shell` and
open a new terminal. To install and connect the current project in one line:

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash or Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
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

Run `setup` in each project folder. Clients read hooks only from the folder a
session runs in, so a parent folder such as `D:\projects` does not cover the
projects inside it. `setup` prints a warning when the folder holds several
projects. The generated project settings contain machine-specific paths. Keep
these entries local when committing shared settings files.

#### Choose clients with `--target`

Without `--target`, `setup` connects every client it detects. Repeat
`--target` to connect only the clients you name.

| `--target` | Connects |
| --- | --- |
| `codex` | Codex CLI |
| `claude` | Claude Code |
| `antigravity` | Antigravity App and CLI, if their folders exist |
| `traycer` | Traycer Codex and Claude Code, plus ACP import if found |
| `traycer-acp` | Traycer Antigravity ACP import only, without hook files |

`traycer` covers Traycer's default and managed profiles. It does not include the
standalone Codex CLI or Claude Code, so add `--target codex` or `--target claude`
for those. For example, `--target codex --target traycer` connects Codex CLI and
Traycer's Codex and Claude Code. It also adds ACP import when Traycer Antigravity
is installed.

#### If no client is detected

If `setup` prints `No supported client found`, it found neither a client folder
in your home directory nor a client command on `PATH`. Start the client once and
run `setup` again, or name the client with `--target`:

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

`codex` and `claude` connect even before the client's first run. They use
`~/.codex/sessions` and `~/.claude/projects`, or the folders set by `CODEX_HOME`
and `CLAUDE_CONFIG_DIR`. Antigravity has no such fallback, so start it once
before running `setup`.

### After setup

`setup` prints the remaining steps in the terminal. Its JSON output lists the
same steps under `next_steps`.

1. Approve the Codex hooks. Codex runs a project hook only after you trust the
   project folder and review the hook, and `setup` cannot do this for you. It
   prints one command for each Codex profile it found, including Traycer's
   managed profiles. Run each command, trust the folder if Codex asks, then open
   `/hooks` and trust every hook from `.codex/hooks.json`. Codex asks again
   whenever a hook definition changes.
2. If Antigravity asks whether to trust the workspace hooks, allow it. Claude
   Code needs no approval.
3. Start a new chat or session. Clients read hook settings when a session
   starts, so chats that were already open do not run the hooks.
4. Run `skill-learning doctor --project .`. For each Codex profile it shows
   whether the folder is trusted and how many hooks are approved, and it prints
   the commands again for anything left.

Traycer's managed Codex profiles live under a long path, and Codex CLI fails
there with `path must be shorter than SUN_LEN`. The printed command adds
`--no-daemon` for those profiles.

### Supported connections

| Client | Project settings | Available workflow |
| --- | --- | --- |
| Codex CLI and Traycer Codex | `.codex/hooks.json` | End-of-turn learning, shared trials, native verification and replay |
| Claude Code and Traycer Claude Code | `.claude/settings.json` | End-of-turn learning, shared trials, native verification and replay |
| Antigravity App and CLI | `.agents/hooks.json` | End-of-turn learning with a correlated parent `Stop`, shared trials and native file-read evidence |
| Traycer Antigravity ACP | Transcript binding | Selected transcript import only |

Traycer's ambient connections use the default Codex and Claude homes. Managed
connections are detected from local Traycer account profiles with an existing
sessions or projects directory. If you use a custom transcript directory, bind it
explicitly with `skill-learning bind --help`. For ACP, select a transcript from the
registered project and pass its full path to the importer:

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

### Update

Run this from any folder.

```text
uv tool upgrade improve-skills-loop-system
```

To use the latest commit on `main` before it is released, install from GitHub
instead. This needs Git.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

### Move from the previous PyPI package

If you installed `portable-skill-learning`, run `skill-learning teardown` in
each connected project before changing the installation. Teardown keeps the
project's saved skills and session evidence while removing its old hook entries.

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

Run `skill-learning setup` again in each project with its previous target
options, approve the new Codex hooks if applicable, and start a new session.

### Status and removal

`skill-learning status --project .` lists the skill versions and the state of
each connection. Every command lists its options with `--help`.

Run these commands from a connected project when removing the engine:

```text
skill-learning teardown
uv tool uninstall improve-skills-loop-system
```

`teardown` removes the hook entries installed by setup in that project. It
retains existing settings, local evidence and the project registration. Run it
in every connected project before uninstalling the CLI.

### Development

```text
uv run --no-project --with pytest python -m pytest
```

### License

MIT. See [LICENSE](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/LICENSE).

## 한국어

Improve-Skills-loop-System은 코딩 에이전트가 평소 작업에서 재사용할 절차를 찾아
스킬로 만들고, 같은 프로젝트에 연결된 다른 에이전트와 공유하게 합니다. Codex,
Claude Code, Antigravity, Traycer를 지원합니다. 스킬 버전과 시험 결과는 로컬
SQLite에 보관합니다.

### 만든 배경

이 엔진은 두 프로젝트의 방식을 합쳐 만들었습니다.

Nous Research의 [Hermes Agent](https://github.com/NousResearch/hermes-agent)는
작업하면서 스킬을 직접 씁니다. 오류를 겪은 뒤 통하는 방법을 찾거나 사용자가
방식을 바로잡으면, 그 절차를 스킬로 저장하고 같은 종류의 다음 작업에서 불러옵니다.
턴이 끝난 뒤 백그라운드 검토가 스킬 변경을 제안하기도 합니다. 변경이 도움이
됐는지 작업을 다시 실행해 확인하지는 않습니다.

Microsoft의 [SkillOpt](https://github.com/microsoft/SkillOpt)는 점수를 매긴 실행으로
스킬 문서를 학습시킵니다. 현재 스킬로 과제를 실행하면 별도 모델이 결과를 보고 작은
수정안을 만들고, 수정안 작성에 쓰지 않은 과제에서 점수가 오를 때만 그 수정을
받아들입니다. SkillOpt-Sleep은 이 과정을 로컬 코딩 에이전트의 지난 세션에 밤마다
적용합니다. 채점할 수 있는 과제가 필요하고, 수정안마다 모델 호출이 더 듭니다.

이 엔진은 Hermes Agent의 작업 중 자동 학습과 SkillOpt의 채택 시험을 결합합니다.
직전판과 시험판을 같은 입력으로 실행하고, 반복 채점 사이의 차이보다 점수가 더
오르면 시험판 유지를 제안합니다.

### 동작 방식

1. 평소처럼 작업합니다. 지속적으로 적용할 교정이 들어오거나 대화가 세 턴 또는
   도구 호출이 여섯 번 쌓이면, 지금 대화 중인 모델이 턴 끝에 짧게 검토합니다.
   다시 쓸 만한 교정이나 확인된 해결 절차를 발견하면 스킬 초안을 만듭니다.
2. 엔진은 턴이 끝났는지, 초안의 근거가 도구 자체 기록에 있는지 확인합니다.
   절차와 확인 방법을 저장하고, 다른 도구에는 그 스킬을 전달합니다.
3. 같은 프로젝트에 연결된 다른 프로필도 같은 버전을 시험판으로 받습니다. 같은
   스킬의 다른 버전을 시험 중인 프로필은 유지 또는 롤백 뒤 새 시험판을 받습니다.
   롤백은 해당 프로필의 직전 선택을 복원합니다. 새로 연결한 프로필도 공유 스킬을
   자동으로 받습니다.
4. 다음 요청이 스킬의 작업 문구와 맞으면 훅이 해당 버전을 읽도록 안내합니다.
   `skill-learning status --project .`에서 검토, 활성 버전, 읽기 기록을 볼 수
   있습니다. `skill-learning work --project .`는 대기 중인 초안을 다시 확인하고,
   다른 시험판을 진행 중인 프로필을 보여 줍니다.

예를 들어 Claude에게 “앞으로 자료 요약은 제목 바로 아래 출처 한 줄을 넣어 줘”라고
말합니다. Claude가 이 절차를 스킬로 저장하면, 같은 프로젝트에서 자료 요약을 맡은
Codex나 Gemini도 다음 요청에서 그 스킬을 쓸 수 있습니다. 검토는 현재 채팅의 모델과
도구 권한으로 진행합니다.

<details>
<summary>파일로 확인하는 교정 형식</summary>

다음 형식으로 교정을 보낸 뒤 턴이 끝나면 `skill-learning work --project .`를
실행합니다. 엔진은 완료된 턴이 프로젝트 파일을 바꿨는지, 파일에 지정한 줄이
들어 있는지 확인합니다.

   ```text
   SKILL CORRECTION <skill-name>
   trigger: <작업을 알아볼 문구>
   procedure: <따를 절차>
   verification: <프로젝트 기준 파일 경로>
   expected: <파일에 있어야 할 줄>
   ```

</details>

### 시험판 유지 여부 비교

1. `skill-learning review`는 매니페스트 파일에 정한 고정 입력을 Codex나 Claude Code의
   격리된 세션에서 직전판과 시험판으로 한 번씩 실행합니다. 일부 실행이 실패하면 끝난
   결과는 보존하고, 다시 실행할 때 빠진 것만 돌립니다.
2. 어느 버전의 결과인지 모르는 독자의 점수를 `skill-learning assess`로 기록합니다.
   엔진은 이 점수로 시험판 유지, 시험 연장, 직전판 복구 중 하나를 제안합니다.
   결과는 `keep`이나 `rollback`으로 반영합니다.
3. Windows에서는 `skill-learning schedule`이 검토를 작업 스케줄러에 등록합니다.
   예약 시각에 컴퓨터가 절전 중이었다면 깨어난 뒤 실행합니다.

### 설치와 프로젝트 연결

[uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치하고 사용할 AI
도구를 준비합니다. 이 패키지는 Python 3.11 이상이 필요하며, 설치된 Python이 없으면
uv가 받아 씁니다. 연결하려는 프로젝트 폴더에서 터미널을 열고 다음 명령을 실행합니다.

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

터미널에서 `skill-learning`을 찾지 못하면 `uv tool update-shell`을 실행한 뒤
새 터미널을 엽니다. 한 줄로 설치와 프로젝트 연결을 마칠 수도 있습니다.

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash 또는 Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
```

`setup`은 설치된 도구를 감지하고 대화 기록 경로를 등록합니다. 아래 표에 나온 프로젝트
설정 파일에 엔진 훅을 추가하고 기존 설정과 훅 항목을 보존합니다. 변경 내용을
미리 확인하거나 연결할 도구를 직접 지정할 수 있습니다.

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

`setup`은 프로젝트 폴더마다 실행합니다. 도구는 세션이 실행되는 폴더의 훅만 읽기
때문에, `D:\projects` 같은 상위 폴더에 설치하면 그 안의 프로젝트에는 적용되지 않습니다.
하위에 프로젝트가 여러 개인 폴더에서 실행하면 `setup`이 경고를 출력합니다. 생성된
설정에는 컴퓨터별 경로가 들어 있으므로, 저장소에 공유 설정을 커밋할 때 이 항목은
로컬에 남겨 둡니다.

#### `--target`으로 연결할 도구 고르기

`--target` 없이 실행하면 `setup`은 감지한 도구를 모두 연결합니다. `--target`을
반복해 지정하면 지정한 도구만 연결합니다.

| `--target` | 연결 대상 |
| --- | --- |
| `codex` | Codex CLI |
| `claude` | Claude Code |
| `antigravity` | Antigravity App과 CLI. 해당 폴더가 있을 때만 연결 |
| `traycer` | Traycer의 Codex와 Claude Code. ACP는 감지되면 기록 가져오기 연결 |
| `traycer-acp` | Traycer Antigravity ACP 기록 가져오기만 연결. 훅 파일 없음 |

`traycer`는 Traycer의 공용 프로필과 관리 프로필을 모두 연결합니다. 단독 Codex CLI와
Claude Code는 포함하지 않으므로 함께 쓰려면 `--target codex`나 `--target claude`를
더합니다. 예를 들어 `--target codex --target traycer`는 Codex CLI와 Traycer의 Codex,
Claude Code를 연결합니다. Traycer Antigravity가 설치돼 있으면 ACP 기록 가져오기도 연결합니다.

#### 도구를 찾지 못할 때

`setup`이 `No supported client found`를 출력하면 홈 폴더의 도구 폴더와 `PATH`의 도구
명령을 모두 찾지 못한 것입니다. 도구를 한 번 실행한 뒤 `setup`을 다시 실행하거나,
`--target`으로 도구를 지정합니다.

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

`codex`와 `claude`는 도구를 처음 실행하기 전에도 연결됩니다. 이때 `~/.codex/sessions`와
`~/.claude/projects`를 쓰고, `CODEX_HOME`이나 `CLAUDE_CONFIG_DIR`을 설정했다면 그 폴더를
씁니다. Antigravity에는 이런 대체 경로가 없으므로 먼저 한 번 실행한 뒤 `setup`을 실행합니다.

### 설치 후 할 일

`setup`은 남은 단계를 터미널에 출력하고, JSON 출력의 `next_steps`에도 같은 내용을
담습니다.

1. Codex 훅을 승인합니다. Codex는 사용자가 프로젝트 폴더를 신뢰하고 훅을 검토한
   뒤에만 프로젝트 훅을 실행하며, 이 승인은 `setup`이 대신할 수 없습니다. `setup`은
   찾은 Codex 프로필마다 명령을 하나씩 출력하고, Traycer의 관리 프로필도 포함합니다.
   각 명령을 실행해 Codex가 폴더 신뢰를 물으면 신뢰를 고르고, `/hooks`에서
   `.codex/hooks.json`의 훅을 모두 승인합니다. 훅 정의가 바뀌면 Codex가 다시 승인을
   요청합니다.
2. Antigravity가 작업 공간 훅을 신뢰할지 물으면 허용합니다. Claude Code는 승인이
   필요 없습니다.
3. 새 채팅이나 세션을 시작합니다. 도구는 세션을 시작할 때 훅 설정을 읽으므로, 이미
   열려 있던 채팅에서는 훅이 실행되지 않습니다.
4. `skill-learning doctor --project .`를 실행합니다. Codex 프로필마다 폴더 신뢰 여부와
   승인된 훅 수를 보여 주고, 남은 단계가 있으면 명령을 다시 출력합니다.

Traycer 관리 프로필은 경로가 길어서 Codex CLI가 `path must be shorter than SUN_LEN`
오류를 냅니다. `setup`이 출력하는 명령은 이런 프로필에 `--no-daemon`을 붙입니다.

### 지원 범위

| 실행 환경 | 프로젝트 설정 | 지원 기능 |
| --- | --- | --- |
| Codex CLI와 Traycer Codex | `.codex/hooks.json` | 턴 종료 시 학습, 시험판 공유, 로컬 검증과 재실행 |
| Claude Code와 Traycer Claude Code | `.claude/settings.json` | 턴 종료 시 학습, 시험판 공유, 로컬 검증과 재실행 |
| Antigravity App과 CLI | `.agents/hooks.json` | 입력과 `Stop`을 대조한 턴의 학습, 시험판 공유, 파일 읽기 확인 |
| Traycer Antigravity ACP | 대화 기록 경로 등록 | 선택한 기록 가져오기 |

Traycer 공용 연결은 Codex와 Claude의 기본 사용자 설정 폴더를 사용합니다.
관리 프로필은 Traycer의 로컬 계정에서 `sessions` 또는 `projects` 폴더를 찾아 감지합니다.
별도 경로를 쓰는 경우 `skill-learning bind --help`를 참고해 직접 등록합니다.
ACP 기록을 가져올 때는 등록한 프로젝트의 대화 기록을 골라 전체 파일 경로를 지정합니다.

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

### 업데이트

아무 폴더에서 다음 명령을 실행합니다.

```text
uv tool upgrade improve-skills-loop-system
```

릴리스 전의 `main` 최신 커밋을 쓰려면 GitHub에서 설치합니다. 이 방법에는 Git이
필요합니다.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

### 이전 PyPI 패키지에서 전환

`portable-skill-learning`으로 설치했다면, 먼저 연결된 프로젝트마다
`skill-learning teardown`을 실행합니다. 저장한 스킬과 작업 기록은 보존되고, 이전
설치 경로를 가리키는 훅만 제거됩니다.

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

각 프로젝트에서 기존에 사용한 `--target` 옵션으로 `skill-learning setup`을 다시
실행합니다. Codex를 연결했다면 새 훅을 승인한 뒤 새 채팅을 시작합니다.

### 상태 확인과 제거

`skill-learning status --project .`는 스킬 버전과 연결별 상태를 보여 줍니다.
각 명령의 옵션은 `--help`로 확인합니다.

엔진을 제거하려면 연결된 프로젝트 폴더에서 다음 명령을 실행합니다.

```text
skill-learning teardown
uv tool uninstall improve-skills-loop-system
```

`teardown`은 해당 프로젝트에서 `setup`으로 추가한 훅을 제거합니다. 기존 설정과
로컬 검증 근거, 프로젝트 등록 정보는 보존합니다. 여러 프로젝트를 연결했다면
CLI를 제거하기 전에 각 프로젝트에서 `teardown`을 실행합니다.

### 개발

```text
uv run --no-project --with pytest python -m pytest
```

### 라이선스

MIT 라이선스입니다. 전문은 [LICENSE](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/LICENSE)에 있습니다.
