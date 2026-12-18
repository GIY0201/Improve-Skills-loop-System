# 정식 릴리스와 자동 업데이트

배포 단위는 `improve-skills-loop-system` Python 패키지입니다. `main`에 코드를 병합하거나 태그만 만들어도 설치본이 바뀌지는 않습니다. [GitHub Releases](https://github.com/GIY0201/Improve-Skills-loop-System/releases)에서 정식 릴리스를 발행하면 [release.yml](../.github/workflows/release.yml)이 실행됩니다.

## 최초 설정

1. GitHub 저장소에 `pypi` 배포 환경을 준비합니다. 필요하면 배포 승인자와 허용 태그를 지정합니다.
2. PyPI 프로젝트의 [Trusted Publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)에 다음 값을 등록합니다. 이 워크플로는 장기 API 토큰을 사용하지 않습니다.

| 항목 | 값 |
| --- | --- |
| Owner | `GIY0201` |
| Repository | `Improve-Skills-loop-System` |
| Workflow | `release.yml` |
| Environment | `pypi` |

## 배포할 때

1. `pyproject.toml`의 버전을 올리고 변경 사항과 워크플로를 기본 브랜치에 반영합니다. 로컬에서 `uv run --no-project --with pytest python -m pytest`로 검사합니다.
2. 검증한 커밋을 가리키는 태그로 GitHub 정식 릴리스를 발행합니다. 예를 들어 버전 `0.1.8`의 태그는 `v0.1.8`입니다. 최신 릴리스로 지정합니다. 초안과 사전 릴리스는 건너뜁니다. 배포 파일은 워크플로가 첨부하므로 직접 추가하지 않습니다.
3. Actions에서 Python 3.11~3.14 테스트, 패키지 빌드와 설치 검사, GitHub 첨부, PyPI 게시가 차례로 성공했는지 확인합니다. GitHub는 릴리스 발행 후 파일 첨부를 허용해야 합니다.
4. GitHub와 [PyPI](https://pypi.org/project/improve-skills-loop-system/)에서 같은 버전의 wheel과 SHA-256을 확인합니다. 직전 정식판을 설치한 별도 환경에서 `skill-learning update --check`, `skill-learning update --now`, `skill-learning update --status`로 확인합니다.

GitHub 첨부 후 PyPI 단계만 실패하면 게시자 설정을 먼저 확인하고 실패한 작업만 다시 실행합니다. 같은 버전을 새 파일로 덮어쓰지 않습니다. 이미 게시한 릴리스에 문제가 있다면 더 높은 패치 버전으로 수정합니다. 새 버전의 자동 설치에는 이전 버전의 복구 파일도 필요하므로 이전 릴리스와 첨부 파일을 보존합니다.

## 설치자에게 알릴 내용

자동 확인 기능은 0.1.8부터 제공됩니다. 기존 표준 설치자는 첫 회에 `uv tool upgrade improve-skills-loop-system`을 실행하고 `skill-learning update --enable`로 동의합니다. Git 또는 버전 고정 설치의 전환은 [설치 안내](../README.md#업데이트와-제거)를 따릅니다.

활성화한 설치본은 연결된 프로젝트의 입력 훅 또는 실제 `daily-review` 실행을 계기로 하루 한 번 [GitHub 최신 정식판](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)을 확인합니다. 설치 가능한 새 버전이면 PyPI에서 현재판과 새 버전의 범용 wheel을 내려받아 각각의 해시를 확인합니다. 설치 과정은 로컬 파일로 오프라인에서 진행합니다. 사용자 대화와 프로젝트 기록은 전송하지 않습니다.

실패 내역은 `skill-learning update --status`로 확인합니다. 실행 검사에 실패하면 이전 버전을 다시 설치합니다. 복구까지 실패한 경우에는 `uv tool install --force --reinstall improve-skills-loop-system==X.Y.Z`로 정상 버전을 지정해 복구합니다. 이렇게 고정한 버전은 자동 업데이트에서 제외됩니다.
