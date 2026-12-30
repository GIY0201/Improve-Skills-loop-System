# 정식 릴리스와 자동 업데이트

`main`의 검증한 커밋에 **새 정식 태그 `vX.Y.Z` 하나를 푸시**하면 [release.yml](../.github/workflows/release.yml)이 GitHub 릴리스를 만들고 같은 파일을 PyPI에 게시합니다. 기존처럼 GitHub에서 정식 릴리스를 직접 발행해도 같은 검사를 거칩니다. 일반 커밋과 초안, 사전 릴리스 발행은 배포를 시작하지 않습니다. 사전 검토용 태그에는 `vX.Y.Z-rc1`처럼 접미사를 붙이세요. 정식 태그를 먼저 푸시하는 순간 배포 요청이 됩니다.

## 최초 설정

1. GitHub 저장소에 `pypi` 배포 환경을 준비합니다. 필요하면 배포 승인자와 허용 태그를 지정합니다.
2. PyPI 프로젝트의 [Trusted Publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)에 다음 값을 등록합니다. 이 워크플로는 장기 API 토큰을 사용하지 않습니다.

| 항목 | 값 |
| --- | --- |
| Owner | `GIY0201` |
| Repository | `Improve-Skills-loop-System` |
| Workflow | `release.yml` |
| Environment | `pypi` |

## 정식판 발행

1. 변경 사항과 버전을 `main`에 반영합니다. `pyproject.toml`의 버전은 PyPI 최신판보다 높아야 합니다. 아래 명령은 로컬 커밋이 원격 `main`과 일치할 때 새 태그 하나만 올립니다. 기존 태그를 옮기거나 재사용하지 마세요.

   ```sh
   git fetch origin main &&
   test "$(git rev-parse HEAD)" = "$(git rev-parse FETCH_HEAD)" &&
   test -z "$(git status --porcelain)" &&
   tag=$(uv run --no-project --python 3.14 python -I scripts/release.py check) &&
   git tag -a "$tag" -m "$tag" &&
   git push origin "refs/tags/$tag"
   ```

2. [Actions](https://github.com/GIY0201/Improve-Skills-loop-System/actions/workflows/release.yml)에서 Python 3.11~3.14 시험과 빌드, 격리 설치 점검을 확인합니다. 태그, 원격 `main`, 검증한 커밋을 게시 직전에 다시 대조합니다. GitHub에 wheel과 소스 배포본을 첨부하고 원래 빌드와 SHA-256을 대조한 후 `pypi` 환경에서 Trusted Publishing을 사용합니다.
3. 마지막 `verify` 단계가 양쪽 파일 이름과 SHA-256, PyPI 게시 취소 여부를 확인합니다. 같은 버전이 두 곳에서 이미 일치하면 게시를 생략합니다. 이전 정식판의 복구 파일은 그대로 유지합니다.

## 공개 파일을 변경하지 않고 확인

- 게시된 버전이 `main`에 있을 때 Actions의 **Run workflow**에서 `main`을 선택하면 시험과 빌드, 설치 점검, 공개 파일 대조만 실행합니다. 이 경로에서는 GitHub 릴리스 쓰기와 PyPI 인증 작업이 실행되지 않습니다.
- 로컬에서는 깨끗한 저장소 루트에서 `uv run --no-project --python 3.14 python -I scripts/release.py local`로 새 복제본에 같은 시험과 빌드, 설치 검사를 실행합니다. `local` 대신 `verify`를 지정하면 현재 버전의 공개 파일 두 쌍을 대조합니다.

## 중단 시 처리

- 실행기가 배정되지 않으면 Actions에서 해당 태그의 대기 작업을 확인합니다. 실행기를 쓸 수 없을 때만 대기 작업을 취소하고, 두 곳 모두 파일이 없는지 확인한 뒤 신뢰할 수 있는 환경에서 아래 예비 명령을 사용합니다. 빌드 도구와 GitHub CLI 인증이 필요합니다. 해당 프로젝트로 한정된 일회용 PyPI 토큰을 실행할 프로세스의 `UV_PUBLISH_TOKEN`으로만 전달하고 사용 후 폐기합니다. 토큰을 명령줄이나 저장소에 넣지 마세요.
- `vX.Y.Z`를 이미 푸시한 태그로 바꾸세요. `--publish`를 명시하면 시험부터 두 채널 게시와 해시 대조까지 수행합니다. 로컬 경로는 GitHub Actions의 빌드 출처 증명을 제공하지 않습니다.

  ```sh
  uv run --no-project --python 3.14 python -I scripts/release.py local --tag vX.Y.Z --publish
  ```

- GitHub 첨부 후 PyPI 단계만 실패했다면 원래 빌드의 실패한 작업만 재실행합니다. 파일이 일부 누락됐거나 해시가 다르면 자동 덮어쓰기를 중단합니다. 재빌드한 파일로 기존 버전을 대체하지 말고 원본 산출물을 확인하세요. 수정이 필요하면 더 높은 패치 버전으로 발행합니다.

## 설치자에게 알릴 내용

자동 확인 기능은 0.1.8부터 제공됩니다. 기존 표준 설치자는 첫 회에 `uv tool upgrade improve-skills-loop-system`을 실행하고 `skill-learning update --enable`로 동의합니다. Git 또는 버전 고정 설치의 전환은 [설치 안내](../README.md#업데이트와-제거)를 따릅니다.

활성화한 설치본은 연결된 프로젝트의 입력 훅 또는 실제 `daily-review` 실행을 계기로 하루 한 번 [GitHub 최신 정식판](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)을 확인합니다. 설치 가능한 새 버전이면 PyPI에서 현재판과 새 버전의 범용 wheel을 내려받아 각각의 해시를 확인합니다. 설치 과정은 로컬 파일로 오프라인에서 진행합니다. 사용자 대화와 프로젝트 기록은 전송하지 않습니다.

실패 내역은 `skill-learning update --status`로 확인합니다. 실행 검사에 실패하면 이전 버전을 다시 설치합니다. 복구까지 실패한 경우에는 `uv tool install --force --reinstall improve-skills-loop-system==X.Y.Z`로 정상 버전을 지정해 복구합니다. 이렇게 고정한 버전은 자동 업데이트에서 제외됩니다.
