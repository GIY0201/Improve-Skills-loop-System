# Improve Skills Loop System

<a name="english"></a><a name="한국어"></a>
[English](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/README.en.md) · **한국어** · [日本語](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/README.ja.md) · [简体中文](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/README.zh-CN.md)

**한 에이전트에게 알려 준 규칙을 같은 프로젝트의 다른 에이전트도 쓸 수 있습니다.** 예를 들어 Claude Code에 “요약할 때 제목 아래에 출처를 적어 줘”라고 알려 주면, 다음에 Codex가 요약할 때도 그 규칙을 불러올 수 있습니다.

![Claude Code에 알려 준 출처 표기 규칙을 확인하고 시험판으로 공유하면 같은 프로젝트의 Codex가 다음 요약에 쓸 수 있습니다.](https://raw.githubusercontent.com/GIY0201/Improve-Skills-loop-System/main/docs/images/loop.ko.svg)

Codex, Claude Code, Antigravity, Traycer를 지원합니다. 같은 프로젝트에 연결된 도구는 **작업 절차와 확인 방법**을 공유합니다. 원래 대화는 해당 도구에 남고, 스킬 버전과 시험 결과는 로컬 SQLite에 저장됩니다.

## 빠른 시작

[uv](https://docs.astral.sh/uv/getting-started/installation/)와 사용할 AI 도구를 준비합니다. Python 3.11 이상이 필요하며 설치되어 있지 않으면 uv가 내려받습니다. **연결할 프로젝트 폴더**에서 실행하세요.

```text
uv tool install improve-skills-loop-system
skill-learning setup
```

`setup`은 감지한 도구의 대화 기록 경로를 등록하고 기존 설정과 훅을 보존하면서 학습 훅을 추가합니다. 변경 사항만 먼저 보려면 두 번째 명령 대신 `skill-learning setup --dry-run`을 실행하세요. 추가 프로젝트에서는 `setup`만 다시 실행하면 됩니다.

첫 대화형 `setup`에서 **모든 연결 프로젝트에 공통으로 쓸 매일 검토 시간**을 묻습니다. 현지 시각을 `07:30`처럼 입력하면 예약합니다. 모델 사용료가 발생할 수 있습니다. Enter를 누르면 예약을 건너뛰고 다음 프로젝트에서는 다시 묻지 않습니다. 기존 예약은 유지합니다. 비대화형 실행에서는 `--daily-at 07:30`으로 신청하거나 `--skip-daily`로 건너뜁니다. 옵션이 없거나 `--dry-run`이면 예약하지 않습니다.

1. **훅을 확인합니다.** Codex는 사용할 프로필마다 `/hooks`에서 새 훅을 확인하고 승인합니다. Antigravity에서 작업 공간 훅을 신뢰할지 물으면 내용을 검토하세요. Claude Code에는 별도 승인 단계가 없습니다.
2. **새 채팅을 엽니다.** 도구는 세션 시작 시 훅을 읽습니다. 설치 전에 열어 둔 채팅에는 적용되지 않습니다.
3. **연결을 확인합니다.** 아래 두 명령으로 연결 상태와 남은 설정을 확인하고, 첫 작업 후에는 활성 스킬과 읽기 기록을 살펴보세요.

```text
skill-learning doctor --project .
skill-learning status --project .
```

<details>
<summary>명령을 찾지 못할 때와 한 줄 설치 방법</summary>

`skill-learning`을 찾지 못하면 `uv tool update-shell`을 실행하고 터미널을 다시 엽니다. 처음부터 설치와 현재 프로젝트 연결을 한 줄로 마칠 수도 있습니다.

**PowerShell**

```powershell
uv tool install improve-skills-loop-system; if ($LASTEXITCODE -eq 0) { & (Join-Path (uv tool dir --bin) "skill-learning.exe") setup }
```

**Bash / Zsh**

```sh
uv tool install improve-skills-loop-system && "$(uv tool dir --bin)/skill-learning" setup
```

</details>

## 규칙이 다음 작업에 쓰이기까지

1. **검토합니다.** “앞으로”와 같은 지속적인 요청 표현을 감지하거나 대화 3턴 또는 도구 호출 6회가 쌓이면 현재 모델이 턴 끝에 짧게 검토할 수 있습니다. 재사용할 수 있는 사용자 교정이나 실제 검사에 성공한 해결 방법이 있어야 초안을 만듭니다.
2. **근거를 확인합니다.** 엔진은 턴이 끝났는지, 인용한 근거가 그 도구의 실제 기록과 일치하는지 확인한 뒤 절차와 확인 방법을 저장합니다. 검토에는 현재 세션의 모델과 도구 권한을 사용합니다.
3. **시험판을 공유합니다.** 같은 프로젝트에 새로 연결한 프로필도 시험판을 받습니다. 같은 스킬의 다른 버전을 시험 중이면 그 버전을 유지하거나 복구한 다음 새 시험판을 받습니다.
4. **필요할 때 불러옵니다.** 다음 요청이 등록된 작업 문구와 일치하면 훅이 해당 버전을 읽도록 안내합니다. `status`의 `active`에서 버전을, `usage`에서 실제 읽기 기록을 확인하세요.

`skill-learning work --project .`은 대기 중인 초안을 다시 확인하고 다른 시험판을 사용 중인 프로필을 보여 줍니다.

긴 대화의 읽기 기록은 `work`와 실제 `daily-review`에서 다시 확인합니다. 셸 알림이 섞인 Codex 턴에서는 발급한 스킬의 읽기 영수증과 본문이 모두 맞아야 읽기로 기록하며 새 규칙은 학습하지 않습니다. `reads_recorded`는 이번 일일 검토에서 새로 확인한 읽기 수입니다. 답변에 절차가 반영됐는지는 별도로 확인하세요.

<details>
<summary>예시 파일로 규칙 등록을 확인하는 방법</summary>

연습용 프로젝트에서 다음 다섯 줄을 한 번에 보냅니다. 에이전트가 해당 턴에 `summary.md`를 수정한 뒤 `skill-learning work --project .`을 실행합니다. `verification`은 프로젝트 기준 경로입니다. 검사는 `expected` 값과 완전히 일치하는 줄의 존재를 확인합니다. 제목 바로 아래에 놓였는지는 결과를 열어 확인하세요.

```text
SKILL CORRECTION summary-source
trigger: 문서 요약
procedure: summary.md에 요약을 쓰고 제목 바로 아래에 출처를 한 줄로 적습니다.
verification: summary.md
expected: 출처 · notes.md
```

</details>

## 도구별 연결과 지원 범위

`setup`은 기본적으로 감지한 모든 도구를 연결합니다. 원하는 대상만 연결하려면 `--target`을 한 번 이상 지정하세요. 예를 들어 `--target codex --target traycer`는 단독 Codex CLI와 Traycer를 함께 연결합니다.

| `--target` | 연결 대상과 훅 위치 | 지원 기능 |
|---|---|---|
| `codex` | Codex CLI · `$CODEX_HOME/hooks.json` | 턴 종료 시 학습, 시험판 공유, 기록 검증과 비교 실행 |
| `claude` | Claude Code · `.claude/settings.json` | 턴 종료 시 학습, 시험판 공유, 기록 검증과 비교 실행 |
| `antigravity` | Antigravity App / CLI · `.agents/hooks.json` | 입력과 `Stop`을 연결한 학습, 시험판 공유, 파일 읽기 확인 |
| `traycer` | Traycer의 기본·관리형 Codex와 Claude Code 프로필 | 각 도구의 기능과 감지된 ACP 기록 가져오기 |
| `traycer-acp` | Traycer Antigravity ACP · 대화 기록 경로 | 선택한 기록만 가져오기. 훅 없음 |

<details>
<summary>연결 예시와 Codex 훅 승인</summary>

```text
skill-learning setup --dry-run
skill-learning setup --project <project-folder> --target codex --target traycer
skill-learning doctor --project .
```

Codex의 사용자 훅은 기본적으로 `~/.codex/hooks.json`에 설치됩니다. 연결을 승인한 프로젝트와 선택한 프로필에서만 학습합니다. 훅 정의가 바뀌면 다시 승인하세요. 사용자 설정을 쓸 수 없다면 `skill-learning setup --target codex --codex-scope project`로 `.codex/hooks.json`에 설치할 수 있습니다. 이 경우 프로젝트 폴더의 신뢰 여부도 물을 수 있습니다. 컴퓨터별 경로가 포함된 설정은 로컬에 두세요.

`setup`은 프로필별 실행 명령을 터미널과 JSON의 `next_steps`에 표시합니다. Traycer 관리 프로필의 경로가 길면 `path must be shorter than SUN_LEN` 오류를 피하도록 `--no-daemon`을 붙입니다. `doctor`에서 폴더 신뢰 여부와 승인된 훅 수를 확인할 수 있습니다.

</details>

<details>
<summary>새 폴더를 열 때 연결 여부 묻기</summary>

```text
skill-learning onboarding-install --dry-run
skill-learning onboarding-install
```

감지된 Codex와 Claude Code 프로필에 시작 확인을 추가합니다. Traycer 프로필도 포함합니다. Codex는 `/hooks`에서 승인하고 새 세션을 엽니다. 미연결 폴더에서 첫 작업 전에 연결을 선택하면 설정을 진행합니다. 건너뛰면 이번 세션만, 제외하면 다음 세션부터도 묻지 않습니다.

질문을 다시 표시하려면 `skill-learning onboarding-exclude --project <folder> --include`를, 시작 확인 자체를 제거하려면 `skill-learning onboarding-install --remove`를 실행합니다.

</details>

<details>
<summary>도구가 감지되지 않거나 Traycer에서 별도 프로필을 쓸 때</summary>

`No supported client found`는 홈 폴더와 `PATH`에서 도구를 찾지 못했다는 뜻입니다. 도구를 한 번 열고 다시 시도하거나 아래에서 필요한 명령을 골라 실행하세요.

```text
skill-learning setup --target codex
skill-learning setup --target claude
```

Codex와 Claude는 첫 실행 전에도 `~/.codex/sessions`와 `~/.claude/projects` 또는 `CODEX_HOME`과 `CLAUDE_CONFIG_DIR` 아래 경로를 사용합니다. Antigravity는 먼저 실행해 폴더를 만들어야 합니다.

`--target traycer`는 단독 CLI를 포함하지 않습니다. 필요하면 `--target codex`나 `--target claude`를 추가하세요. 기본 프로필은 도구의 기본 설정 폴더를, 관리 프로필은 Traycer 계정의 `sessions` 또는 `projects`를 찾습니다. 사용자 지정 경로는 `skill-learning bind --help`를 참고하세요. ACP는 등록한 프로젝트의 대화 기록을 선택해 전체 경로를 전달합니다.

```text
skill-learning import-antigravity --project . --profile traycer-acp --transcript <transcript_full.jsonl>
```

</details>

## SkillOpt 방식으로 자동 평가하고 개선하기

활성 시험판이 있으면 `optimize`가 과제 생성, 비교, 채점, 개선안 검증과 적용을 수행합니다. **기본값은 꺼짐**입니다. 아래 `MODEL_ID`를 로그인한 계정에서 사용할 정확한 모델 ID로 바꾸세요. 기본값은 Codex, `standalone`, `medium`입니다. Traycer에서는 `--profile traycer-ambient`, Claude Code에서는 `--tool claude`를 추가하세요.

```text
skill-learning optimize --project . --model MODEL_ID --dry-run
skill-learning optimize --project . --model MODEL_ID --enable
skill-learning daily-review --dry-run
```

`--enable`은 이 프로젝트의 설정만 저장합니다. OS 예약을 새로 만들지 않습니다. 아래 평가 예약 절차로 등록한 `daily-review`가 실행될 때마다 프로젝트별로 한 스킬을 처리합니다. 수동 평가 파일이 있는 스킬은 자동 대상에서 제외합니다. 저장된 설정으로 지금 실행하려면 `skill-learning optimize --project .`, 예약 최적화를 끄려면 `skill-learning optimize --project . --disable`을 사용하세요. 설정 없이 한 번만 실행할 때는 `--model MODEL_ID`를 지정하고 `--enable`을 생략하세요.

1. **과제 생성** · 선택한 모델이 스킬 본문을 보고 가상의 자료와 문항이 있는 텍스트 과제 4개를 만듭니다. 두 주제에 각 2개입니다. 학습 요청과 일치하는 입력 및 중복 과제를 거릅니다.
2. **비교와 채점** · 프로필의 직전판(첫 시험은 스킬 없음)과 시험판에 같은 과제를 줍니다. 같은 모델의 별도 세션 두 개가 버전 정보를 가린 답변을 순서를 바꿔 채점합니다. 아래 기준에 따라 해당 프로필에서 유지 또는 복구를 자동 적용합니다.
3. **개선과 재검증** · 두 번 모두 시험판이 모든 문항을 통과하면 수정 없이 유지합니다. 판정이 불분명하고 놓친 항목이 있으면 문항별 점수를 바탕으로 절차와 확인 방법을 한 번 수정합니다. 새 과제 4개에서 시험판과 직전판을 상대로 각각 유지 기준을 통과해야 개선판을 채택합니다. 더 최근에 공유한 버전이 없으면 개선판도 프로젝트에서 공유합니다. 실패하거나 차이가 불분명하면 기존 시험판을 유지합니다.

한 번에 최대 **33회**의 추가 모델 호출이 발생합니다. 첫 비교에서 결정하면 11회입니다. `--budget 5`처럼 한 번에 1~33회로 제한할 수 있습니다. 예산이 소진되면 `partial`로 남기고 다음 실행에서 이어갑니다. `error`는 자동 재시도를 멈춥니다. 원인을 해결한 뒤 같은 설정으로 직접 실행하세요. `extend`는 같은 회차에서 반복하지 않습니다. 재평가하려면 새 `--round` 값을 지정합니다.

`skill-learning status --project .`에서 `optimization_config`와 최근 `optimizations`의 호출 수, 단계, 두 차례의 점수와 결정을 확인합니다. 스킬 본문, 합성 과제와 답변이 선택한 모델에 전달되며 평가 기록은 로컬 SQLite에 저장됩니다. 이 평가는 도구 없이 답할 수 있는 과제를 다룹니다. 실제 명령 실행이나 파일 변경의 성공을 보증하지 않습니다.

## 직접 비교하고 시험판 유지 여부 결정하기

![같은 과제로 직전판과 시험판을 비교합니다. 어떤 버전의 결과인지 가리고 두 번 채점하면 엔진이 다음 조치를 제안합니다.](https://raw.githubusercontent.com/GIY0201/Improve-Skills-loop-System/main/docs/images/review.ko.svg)

시험판 공유와 비교 평가는 별개입니다. `skill-learning review`를 직접 실행하거나 예약하면 Codex 또는 Claude Code가 격리된 세션에서 같은 과제를 직전판과 시험판으로 한 번씩 수행합니다. 첫 버전은 해당 스킬 없이 실행한 결과와 비교합니다. 평가에는 추가 모델 호출이 발생합니다.

**한 사례로 실행을 확인할 수 있습니다.** 유지 또는 복구 권고를 받으려면 서로 다른 고정 자료를 사용하는 두 주제에 각각 두 사례가 필요합니다. 평가자는 버전을 모르는 상태에서 같은 문항을 두 번 채점하고 원자료 보존 여부를 기록합니다. `skill-learning assess`로 결과를 제출합니다.

| 권고 | 판단 기준 |
|---|---|
| `keep` 유지 | 네 사례 모두 원자료를 보존하고 점수 상승 폭이 반복 채점의 차이보다 큽니다. |
| `extend` 시험 연장 | 근거가 부족하거나 차이가 작거나 결과가 엇갈립니다. |
| `rollback` 복구 | 평가 자료 요건을 충족한 상태에서 시험판이 원자료를 훼손했거나, 두 사례 이상에서 채점 변동보다 크게 점수가 하락했습니다. |

<details>
<summary>직접 비교하고 채점한 뒤 결과 적용하기</summary>

프로젝트에서 `skill-learning status --project .`을 실행합니다. `active`에서 사용할 프로필의 `profile`과 `skill`을 명령에 넣고 `current`를 아래 `trial`에 붙여 넣습니다. 로그인한 계정에서 쓸 수 있는 `model`과 `effort`를 지정합니다. 시험판을 만들 때 쓰지 않은 과제 1~4개를 `review.json`에 저장하세요.

```json
{
  "trial": "replace-with-current-version",
  "model": "replace-with-model-id",
  "effort": "medium",
  "cases": [
    {
      "id": "case-1",
      "prompt": "다음 메모를 요약해 주세요. 출처는 launch.md입니다. 금요일에 시범 운영을 시작합니다.",
      "rubric": "금요일 시작을 명시하고 제목 바로 아래에 launch.md를 출처로 적었는가?",
      "materials": {}
    }
  ]
}
```

위 예시는 실행 확인용입니다. 정식 평가에는 사례마다 고유한 `id`, 주제별 `topic`, `materials`에 UTF-8 파일의 상대 경로와 SHA-256 해시를 넣습니다. 경로 기준은 `review.json`이 있는 폴더입니다.

```text
skill-learning review --project . --profile standalone --skill summary-source --round round-1 --manifest review.json
```

기본 도구는 Codex입니다. Claude Code라면 `--tool claude`를 추가하세요. 같은 회차는 빠진 실행만 이어서 수행합니다. 도구, 프로필, 시험판 또는 평가 파일이 바뀌면 새 `--round` 값을 사용하세요.

평가가 끝나면 아래 형식으로 `scores.json`을 작성합니다. `case`는 과제 ID이고, 두 `runtime_id`는 `completed`에서 각 결과의 `evidence.runtime_id`를 가져옵니다. 예시의 불리언 값은 실제 독립 채점 결과로 바꾸세요. 각 배열은 같은 순서로 답한 문항별 통과 여부입니다.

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

`REVIEW_ID`는 비교 결과의 `id`입니다. 권고만으로 버전이 바뀌지는 않습니다. 유지하려면 `VERSION_ID`에 `current` 값을 넣습니다. 복구하면 해당 프로필의 이전 선택으로 돌아갑니다. Claude Code는 `--tool claude`를 추가하세요. 아래 명령 중 결정한 **한 가지만** 사용하세요. 연장할 때는 둘 다 실행하지 않습니다.

```text
skill-learning keep --project . --profile standalone --skill summary-source --version VERSION_ID
```

```text
skill-learning rollback --project . --profile standalone --skill summary-source
```

</details>

## 평가 예약

예약 작업은 준비된 수동 과제를 우선 비교하고, 자동 모드를 켠 프로젝트에서는 과제 생성과 채점도 수행합니다. `daily-review`의 `complete`는 프로젝트 확인이 끝났다는 뜻입니다. 실제 비교 시도 수는 `attempted_reviews`, 대기 중인 프로젝트 수는 `waiting_projects`에 표시됩니다.

`skill-learning daily-review --dry-run`으로 모델을 호출하지 않고 각 프로젝트를 확인하세요.

- `no-active-trial`이면 `skill-learning status --project .`의 `active`와 `reflections`를 확인하세요. 새로 폐기된 초안은 `reason`에 원인을 남깁니다. `evidence-not-verified`는 인용문을 사용자 교정이나 성공한 검사 기록에서 확인하지 못했다는 뜻입니다.
- `no-manifest`이면 `trial_targets`에서 사용할 도구와 프로필을 고릅니다. 해당 `trial`을 평가용 JSON에 넣고 `manifest` 경로에 저장하세요. 스킬을 만들 때 근거로 쓴 이전 턴의 요청도 평가 과제에서 제외하세요.
- `invalid-manifest`이면 파일명과 JSON 형식을 확인하세요. `ready`는 비교 대상을 찾았다는 뜻입니다. 실제 실행에서 자료 해시와 도구 인증 등을 확인합니다.

<details>
<summary>여러 프로젝트를 매일 확인하기</summary>

처음에 건너뛰었다면 `skill-learning daily-install --at 07:30`으로 나중에 등록할 수 있습니다. macOS는 launchd, Windows는 작업 스케줄러, Linux는 사용자 systemd 타이머를 사용합니다. 기존 예약을 변경하거나 제거할 때는 OS에서 등록된 작업을 확인하세요. 아래는 Windows에서 계정을 지정하는 예입니다.

```powershell
skill-learning daily-review --dry-run
skill-learning daily-install --account "$env:USERDOMAIN\$env:USERNAME" --at 05:00
```

기본 경로는 `~/.portable-skill-learning/daily-reviews/<project-id>/review-queue/<skill>.json`입니다. 미리보기에 표시된 프로젝트 폴더에 평가용 파일과 자료를 두고, 파일명은 스킬 이름에 맞추세요. 매번 연결된 프로젝트를 검색해 준비된 비교를 프로젝트당 최대 한 건 시작하거나 이어 갑니다. 결과는 상태 폴더의 `daily-reviews/last-run.json`에 남습니다.

기본 도구는 Codex입니다. Claude Code는 JSON에 `"tool": "claude"`를 추가합니다. `profile`을 생략하면 `traycer-ambient`를 우선하고 사용 가능한 다른 프로필도 확인합니다. 기존 큐를 계속 쓰려면 미리보기와 `daily-install`에 프로젝트별로 `--queue PROJECT DIRECTORY`를 추가하세요.

</details>

<details>
<summary>Windows에서 특정 평가를 한 번만 예약하기</summary>

프로젝트 폴더에서 PowerShell을 열고 프로필, 스킬, 날짜와 시간을 바꿔 실행합니다. `--due`는 UTC 오프셋을 포함합니다. 예시는 한국 시간 오전 5시입니다.

```powershell
skill-learning schedule `
  --project . --profile 'standalone' --skill 'example-skill' `
  --round 'round-1' --manifest '.\review.json' `
  --account (whoami) --due '2027-01-15T05:00:00+09:00'
```

출력된 작업 이름으로 작업 스케줄러에서 다음 실행을 확인합니다. 지정한 계정이 로그인되어 있어야 하며 절전 중 놓친 작업은 복귀 후 실행될 수 있습니다.

</details>

<details>
<summary>Windows, Linux, macOS에서 고정된 평가 회차를 매일 실행하기</summary>

매일 현지 시각 오전 5시에 특정 `review.json`으로 실행하는 예입니다. 같은 회차의 완료된 결과는 재사용됩니다. 프로젝트별로 작업 이름과 절대 경로를 구분하고, 연결한 계정의 `PATH`에서 `codex`를 찾을 수 있어야 합니다. 사용자 지정 상태 폴더는 `review` 또는 `schedule` 앞에 `--state <absolute-path>`를 지정합니다.

**Windows** · [작업 스케줄러](https://learn.microsoft.com/en-us/windows/win32/taskschd/starting-an-executable-daily)에서 매일 실행하는 트리거와 프로그램 시작 동작을 추가합니다. 프로그램에는 `(Get-Command skill-learning).Source`의 출력 경로를, 인수에는 아래 예시를 수정해 넣습니다.

```text
review --project "C:\path\to\project" --profile standalone --skill example-skill --round round-1 --manifest "C:\path\to\review.json"
```

**Linux / macOS** · 아래 내용을 `run-skill-review.sh`로 저장합니다. `command -v skill-learning`과 `command -v codex`로 실제 경로를 확인하고 예시의 경로, 프로필, 스킬을 바꾸세요.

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

두 파일을 저장한 뒤 타이머를 활성화하고 다음 실행 시각을 확인합니다.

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

로그인한 계정에서 파일을 검사하고 등록한 뒤 결과를 확인합니다.

```sh
plutil -lint "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.example.skill-review.plist"
launchctl print "gui/$(id -u)/com.example.skill-review"
```

</details>

## 업데이트와 제거

**GitHub 정식 릴리스 자동 업데이트는 선택 사항입니다.** 0.1.8 이상을 설치한 뒤 한 번 켜면, 연결한 프로젝트에 요청을 보내거나 `daily-review`를 실행할 때 백그라운드에서 24시간에 한 번 확인합니다. 프로그램을 사용하지 않는 동안에는 실행되지 않습니다. 0.1.7 이하를 일반 `uv tool install`로 설치했다면 먼저 아래 첫 줄로 한 번 업그레이드하세요.

```text
uv tool upgrade improve-skills-loop-system
skill-learning update --enable
```

`skill-learning update --status`로 설정과 마지막 결과를 보고, `--check`로 최신 버전만 조회하고, `--now`로 한 번만 설치합니다. `--disable`로 끌 수 있습니다. 제거할 때도 먼저 꺼 주세요. 설정은 사용자별 `~/.portable-skill-learning/updates`에 저장하며 `--state`와 독립적입니다.

버전을 고정하지 않은 기본 uv 설치만 지원합니다. Git·로컬·버전 고정 설치를 정식판으로 전환하려면 0.1.8 공개 후 `uv tool install --force --reinstall improve-skills-loop-system`을 한 번 실행한 뒤 자동 업데이트를 켭니다. 고정을 유지하려면 이 명령을 실행하지 마세요.

GitHub 최신 정식판의 태그가 더 높고 GitHub와 PyPI의 설치 파일 및 SHA-256이 일치할 때만 설치합니다. 이전 버전 파일도 먼저 검증합니다. 조회나 검증에 실패하면 현재 버전을 유지하고, 설치 또는 실행 검사에 실패하면 이전 버전 복구를 시도합니다. 프로젝트 자료·학습한 스킬·훅은 업데이트 대상에서 제외합니다. [배포 담당자 안내](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/docs/releasing.md)

기존 프로젝트에서 사용자 훅으로 전환하려면 같은 `--target` 옵션으로 `skill-learning setup`을 다시 실행합니다. 사용자 훅을 승인할 때까지 프로젝트 훅을 쓸 수 있습니다. 두 훅이 같은 Codex 이벤트를 받아도 한 번만 처리합니다. 학습 근거와 평가 예약은 그대로 유지됩니다.

<details>
<summary>GitHub 최신판 설치 또는 이전 PyPI 패키지에서 이전</summary>

릴리스 전 `main` 최신 커밋을 설치할 때는 Git이 필요합니다.

```text
uv tool install "git+https://github.com/GIY0201/Improve-Skills-loop-System.git"
```

이전 패키지 `portable-skill-learning`에서 전환한다면 먼저 연결된 프로젝트마다 `skill-learning teardown`을 실행해 기존 훅을 해제합니다. 저장된 스킬과 기록은 유지됩니다.

```text
uv tool uninstall portable-skill-learning
uv tool install improve-skills-loop-system
```

각 프로젝트에서 기존 옵션으로 `skill-learning setup`을 다시 실행하고 Codex를 쓴다면 새 훅을 승인한 뒤 새 채팅을 엽니다.

</details>

<details>
<summary>프로젝트 연결 해제와 패키지 제거</summary>

연결한 프로젝트마다 `skill-learning teardown`을 실행합니다. 사용자 훅과의 연결과 도구가 추가한 프로젝트 훅을 제거하고 기존 설정과 학습 근거는 보존합니다. 모든 프로젝트의 연결을 해제한 뒤 공용 Codex 학습 훅을 제거합니다.

```text
skill-learning codex-user-uninstall
```

시작 확인을 설치했다면 `skill-learning onboarding-install --remove`를 실행합니다. 마지막으로 `uv tool uninstall improve-skills-loop-system`을 실행합니다.

</details>

## 설계 배경과 개발

Nous Research의 [Hermes Agent](https://github.com/NousResearch/hermes-agent)에서 작업 중 유용한 교정과 검증된 해결책을 스킬로 남기는 방식을, Microsoft의 [SkillOpt](https://github.com/microsoft/SkillOpt)에서 별도 과제로 변경 효과를 평가하는 방식을 참고했습니다. 덕분에 다음 작업에서 규칙을 시험해 보고, 계속 유지할지는 비교 결과를 보고 결정할 수 있습니다.

[저장소](https://github.com/GIY0201/Improve-Skills-loop-System) 루트에서 테스트를 실행합니다. 명령별 옵션은 `skill-learning <command> --help`로 확인하세요.

```text
uv run --no-project --with pytest python -m pytest
```

[MIT 라이선스](https://github.com/GIY0201/Improve-Skills-loop-System/blob/main/LICENSE)
