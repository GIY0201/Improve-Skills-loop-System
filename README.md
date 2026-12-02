# Improve-Skills-loop-System

[English](#english) | [한국어](#한국어)

## English

A local skill-learning engine for Codex, Claude Code, Antigravity and Traycer.
It registers the project you choose, connects supported clients through project
hooks, and keeps trial versions and verification evidence in a local SQLite store.

### Install and connect a project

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

Run the install command again from any folder. uv fetches the latest `main` and
replaces the installed package.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

`uv tool upgrade portable-skill-learning` does the same. Connected projects keep
their hooks, so you do not need to run `setup` again.

### Use and remove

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

### Development

```text
uv run --no-project --with pytest python -m pytest
```

## 한국어

Codex, Claude Code, Antigravity, Traycer에서 사용할 수 있는 로컬 스킬 학습 엔진입니다.
선택한 프로젝트를 등록하고 프로젝트 훅으로 지원 도구를 연결합니다. 스킬 시험판과
검증 근거는 로컬 SQLite 저장소에 보관합니다.

### 설치와 프로젝트 연결

Git과 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 설치하고
사용할 AI 도구를 준비합니다. 이 패키지는 Python 3.11 이상이 필요합니다.
연결하려는 프로젝트 폴더에서 터미널을 열고 다음 명령을 실행합니다.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
skill-learning setup
```

터미널에서 `skill-learning`을 찾지 못하면 `uv tool update-shell`을 실행한 뒤
새 터미널을 엽니다. 한 줄로 설치와 프로젝트 연결을 마칠 수도 있습니다.

**PowerShell**

```powershell
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash 또는 Zsh**

```sh
uv tool install 'git+https://github.com/GIY0201/Improve-Skills-loop-System.git' && "$(uv tool dir --bin)/skill-learning" setup
```

`setup`은 설치된 도구를 감지하고 대화 기록 경로를 등록합니다. 아래 표에 나온 프로젝트
설정 파일에 엔진 훅을 추가하고 기존 설정과 훅 항목을 보존합니다. 변경 내용을
미리 확인하거나 연결할 도구를 직접 지정할 수 있습니다.

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

설정이 끝나면 프로젝트를 다시 열거나 새 세션을 시작합니다. 훅을 실행하기 전에
각 도구의 공식 신뢰 절차를 따릅니다. Codex에서는 `/hooks`로 등록된 정의를 확인합니다.
훅 승인, 로그인, 예약 작업 등록은 필요할 때 각각 진행합니다. 생성된 설정에는 컴퓨터별
경로가 들어 있으므로, 저장소에 공유 설정을 커밋할 때 이 항목은 로컬에 남겨 둡니다.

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

설치 명령을 다시 실행합니다. 아무 폴더에서 실행해도 되며, `uv`가 `main`의 최신 버전을
받아 기존 설치를 교체합니다.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

`uv tool upgrade portable-skill-learning`으로도 같은 결과를 얻습니다. 연결된 프로젝트의
훅은 그대로 유지되므로 `setup`을 다시 실행할 필요가 없습니다.

### 사용과 제거

지원 도구에서 한 턴이 끝나면 `skill-learning work --project .`로 원래 대화 기록을
대조합니다. 결과가 검증된 교정을 바탕으로 스킬 시험판을 만들 수 있습니다.
`skill-learning status --project .`로 버전을 확인하고
`skill-learning activate --help`를 참고해 사용할 시험판을 고릅니다.
Codex와 Claude의 비교 재실행은 `skill-learning review --help`, 직전판 복구는
`skill-learning rollback --help`에서 확인합니다.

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
