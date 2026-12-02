# Improve-Skills-loop-System

[English](#english) | [한국어](#한국어)

## English

Improve-Skills-loop-System turns the corrections you give a coding agent into
skill updates and tests each update before you keep it. It runs locally with
Codex, Claude Code, Antigravity and Traycer, and stores skill versions and test
results in a local SQLite database.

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

From Hermes Agent, this engine takes learning during work. A correction becomes a
trial version of the skill the same day, and the agent uses it on the next
matching task. From SkillOpt, it takes the acceptance test. In the evening the
previous version and the trial run on the same input, and the engine recommends
keeping the trial only when its scores improve by more than the spread between
repeated scorings.

### How it works

During the day:

1. Send a correction as a message of its own in the format below. The agent
   follows it in that turn. `verification` is a project file the task writes,
   and `expected` is a line that file must contain.

   ```text
   SKILL CORRECTION <skill-name>
   trigger: <words that identify the task>
   procedure: <steps to follow>
   verification: <file path relative to the project>
   expected: <line the file must contain>
   ```

2. After the turn, run `skill-learning work --project .`. The engine reads the
   client's own transcript and creates a new skill version only if the turn
   completed, the file changed during the turn and the file contains the
   expected line. The new version starts as a trial, and the previous version
   stays available.
3. When a later request to the same tool contains the trigger, the hook asks the
   agent to read the trial version. The engine records the read and the SHA-256
   of the file that was read.

In the evening:

4. `skill-learning review` takes a fixed input from a manifest file and runs it
   in isolated Codex or Claude Code sessions, once with the previous version and
   once with the trial. If some runs fail, the finished results are kept and a
   resumed review runs only the missing ones.
5. `skill-learning assess` records scores from readers who do not know which
   version produced each output. From these scores the engine recommends keeping
   the trial, extending it or rolling it back. Apply the result with `keep` or
   `rollback`.
6. On Windows, `skill-learning schedule` registers the review in Task Scheduler.
   If the computer is asleep at the scheduled time, the review runs after it
   wakes.

A skill version learned in one tool can be tried in another tool of the same
project with `skill-learning activate --confirm-compatible`. In testing, Codex
read a trial version created from a Claude Code correction.

### Install and connect a project

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and set up
the AI clients you want to use. The package requires Python 3.11 or newer, and uv
downloads one if none is installed. Open a terminal in the project you want to
connect.

```text
uv tool install portable-skill-learning
skill-learning setup
```

If the terminal cannot find `skill-learning`, run `uv tool update-shell` and
open a new terminal. To install and connect the current project in one line:

**PowerShell**

```powershell
uv tool install portable-skill-learning; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash or Zsh**

```sh
uv tool install portable-skill-learning && "$(uv tool dir --bin)/skill-learning" setup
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

### Update

Run this from any folder. Connected projects keep their hooks, so you do not
need to run `setup` again.

```text
uv tool upgrade portable-skill-learning
```

To use the latest commit on `main` before it is released, install from GitHub
instead. This needs Git.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

### Status and removal

`skill-learning status --project .` lists the skill versions and the state of
each connection. Every command lists its options with `--help`.

Run these commands from a connected project when removing the engine:

```text
skill-learning teardown
uv tool uninstall portable-skill-learning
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

Improve-Skills-loop-System은 코딩 에이전트에게 준 교정을 스킬 수정으로 바꾸고,
수정한 스킬을 시험한 뒤 유지할지 제안합니다. Codex, Claude Code, Antigravity,
Traycer와 함께 로컬에서 동작하며, 스킬 버전과 시험 결과는 로컬 SQLite 저장소에
보관합니다.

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

이 엔진은 Hermes Agent에서 작업 중 학습을 가져왔습니다. 교정은 그날 스킬
시험판이 되고, 에이전트는 조건이 맞는 다음 작업에서 시험판을 씁니다. SkillOpt에서는
채택 시험을 가져왔습니다. 저녁에 직전판과 시험판을 같은 입력으로 실행하고, 반복
채점 사이의 차이보다 점수가 더 오른 경우에만 시험판 유지를 제안합니다.

### 동작 방식

낮에는 다음 순서로 학습합니다.

1. 아래 형식의 교정을 다른 내용 없이 한 메시지로 보냅니다. 에이전트는 그 턴에서
   교정을 따릅니다. `verification`에는 작업이 쓰는 프로젝트 파일을, `expected`에는
   그 파일에 들어 있어야 할 줄을 적습니다.

   ```text
   SKILL CORRECTION <skill-name>
   trigger: <작업을 알아볼 문구>
   procedure: <따를 절차>
   verification: <프로젝트 기준 파일 경로>
   expected: <파일에 있어야 할 줄>
   ```

2. 턴이 끝나면 `skill-learning work --project .`를 실행합니다. 엔진은 도구의 원래
   대화 기록을 읽고, 턴이 완료됐고 그 턴 동안 파일이 바뀌었으며 파일에 `expected`
   줄이 있을 때만 새 스킬 버전을 만듭니다. 새 버전은 시험판으로 시작하고 직전판은
   그대로 남습니다.
3. 같은 도구에 보낸 다음 요청에 `trigger` 문구가 있으면 훅이 에이전트에게 시험판을
   읽으라고 안내합니다. 엔진은 읽은 기록과 읽은 파일의 SHA-256을 남깁니다.

저녁에는 다음 순서로 비교합니다.

4. `skill-learning review`는 매니페스트 파일에 정한 고정 입력을 Codex나 Claude Code의
   격리된 세션에서 직전판과 시험판으로 한 번씩 실행합니다. 일부 실행이 실패하면 끝난
   결과는 보존하고, 다시 실행할 때 빠진 것만 돌립니다.
5. 어느 버전의 결과인지 모르는 독자의 점수를 `skill-learning assess`로 기록합니다.
   엔진은 이 점수로 시험판 유지, 시험 연장, 직전판 복구 중 하나를 제안합니다.
   결과는 `keep`이나 `rollback`으로 반영합니다.
6. Windows에서는 `skill-learning schedule`이 검토를 작업 스케줄러에 등록합니다.
   예약 시각에 컴퓨터가 절전 중이었다면 깨어난 뒤 실행합니다.

한 도구에서 배운 스킬 버전은 `skill-learning activate --confirm-compatible`로 같은
프로젝트의 다른 도구에서도 시험할 수 있습니다. 검증 때 Claude Code 교정으로 만든
시험판을 Codex가 읽는 것을 확인했습니다.

### 설치와 프로젝트 연결

[uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치하고 사용할 AI
도구를 준비합니다. 이 패키지는 Python 3.11 이상이 필요하며, 설치된 Python이 없으면
uv가 받아 씁니다. 연결하려는 프로젝트 폴더에서 터미널을 열고 다음 명령을 실행합니다.

```text
uv tool install portable-skill-learning
skill-learning setup
```

터미널에서 `skill-learning`을 찾지 못하면 `uv tool update-shell`을 실행한 뒤
새 터미널을 엽니다. 한 줄로 설치와 프로젝트 연결을 마칠 수도 있습니다.

**PowerShell**

```powershell
uv tool install portable-skill-learning; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash 또는 Zsh**

```sh
uv tool install portable-skill-learning && "$(uv tool dir --bin)/skill-learning" setup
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
| Codex CLI와 Traycer Codex | `.codex/hooks.json` | 이벤트 자동 수집, 시험판 안내, 로컬 검증과 재실행 |
| Claude Code와 Traycer Claude Code | `.claude/settings.json` | 이벤트 자동 수집, 시험판 안내, 로컬 검증과 재실행 |
| Antigravity App과 CLI | `.agents/hooks.json` | 입력 관찰, 사용자가 활성화한 시험판 안내, 도구 자체의 파일 읽기 확인 |
| Traycer Antigravity ACP | 대화 기록 경로 등록 | 지정한 기록 가져오기. 자동 시험판 적용과 재실행은 미지원입니다. |

Traycer 공용 연결은 Codex와 Claude의 기본 사용자 설정 폴더를 사용합니다.
관리 프로필은 Traycer의 로컬 계정에서 `sessions` 또는 `projects` 폴더를 찾아 감지합니다.
별도 경로를 쓰는 경우 `skill-learning bind --help`를 참고해 직접 등록합니다.
ACP 기록을 가져올 때는 등록한 프로젝트의 대화 기록을 골라 전체 파일 경로를 지정합니다.

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

### 업데이트

아무 폴더에서 다음 명령을 실행합니다. 연결된 프로젝트의 훅은 그대로 유지되므로
`setup`을 다시 실행할 필요가 없습니다.

```text
uv tool upgrade portable-skill-learning
```

릴리스 전의 `main` 최신 커밋을 쓰려면 GitHub에서 설치합니다. 이 방법에는 Git이
필요합니다.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

### 상태 확인과 제거

`skill-learning status --project .`는 스킬 버전과 연결별 상태를 보여 줍니다.
각 명령의 옵션은 `--help`로 확인합니다.

엔진을 제거하려면 연결된 프로젝트 폴더에서 다음 명령을 실행합니다.

```text
skill-learning teardown
uv tool uninstall portable-skill-learning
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
