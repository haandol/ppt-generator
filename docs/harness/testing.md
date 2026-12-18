# 테스트 가이드

작성 의무와 완료 기준은 [AGENTS.md](../../AGENTS.md#workflow)를 따른다. 이 문서는 프로젝트 고유 규칙만 담는다.

## 검증 명령

로컬과 CI의 전체 검증은 `python3 scripts/verify.py`를 사용한다. 잠금 파일을 바꾸지
않고 의존성을 준비한 뒤 포맷·린트·전체 테스트·빌드·실제 wheel 검증을 실행한다.
기본은 직렬이며 `--workers 2`로 병렬 실행할 수 있다. 단계별 로그와 종료 코드는
새 `output/verification-*`에 남는다. 상세 절차는 [검증과 릴리스](release.md)를 따른다.

검증 명령은 환경 변수의 `PYTEST_ADDOPTS`나 추가 플러그인이 전체 검사를 부분 실행으로
바꾸지 않게 한다. 특정 테스트 디버깅에는 아래의 직접 pytest 명령을 사용한다.

pytest 설정(`--strict-markers`, `--strict-config`)은 `pyproject.toml`에 있다.

## 테스트 구조

```
tests/
├── conftest.py               # 공통 fixture
├── test_<모듈명>.py          # 모듈별 단위 테스트
```

- 파일명: `test_<대상_모듈명>.py` (예: `test_shape_builders.py`, `test_contrast_utils.py`)
- 클래스명: `Test<기능영역>` (예: `TestTextPathPadding`, `TestHexToRelativeLuminance`)
- 메서드명: `test_<시나리오>` (예: `test_default_padding_when_none`, `test_custom_padding`)

## 작성 패턴

### HTML/PPTX 렌더 패리티

렌더러·렌더 스키마·공용 텍스트/레이아웃 계산 변경은 [AGENTS.md](../../AGENTS.md#htmlpptx-render-parity)의
규칙을 따른다. 새 필드가 패리티 분류표에 없으면 테스트가 실패해야 하고, `shared` 동작은
하나의 `DesignSpec`을 두 출력으로 변환하는 교차 렌더 테스트로 검증한다.

### 외부 의존성 처리

- 서버는 모델을 호출하지 않는다. 클라이언트 생성은 서비스의 `ingest_*` 경계에서 고정 JSON으로 대신한다.
- 파일시스템은 `tmp_path`, python-pptx 객체는 mock 대신 `Presentation()`으로 실제 생성한다.
  공통 fixture는 `tests/conftest.py`에 둔다.

### 디자인 의도와 AI Slop 회귀

프롬프트 문구 존재 여부와 결과의 품질은 구분한다. 준비 응답을 만드는 실제 서비스를
사용해 계획·출처·가정·발표 조건이 전달되는지 검사하고, 실제 편집 수신 후 저장된 값을
다시 읽어 보존 여부를 확인한다.

- 같은 힌트·문구에 서로 다른 실제 배치를 넣어 리뷰 입력이 구분되는지 확인한다.
- 공백 방지 원칙, 범위를 벗어난 페이지 번호, 틀린 제목과 중복 요청을 거부하는지 확인한다.
- 이동한 요청의 제목 보정과 중복 제목의 미적용을 함께 검사한다.
- 배경 정책 두 값, 생략한 기존 응답, 명시 단색·이미지를 같은 명세로 두 출력에서 검사한다.
- 디자인 의도를 분석과 수정에 전달하고, 의도가 바뀐 뒤 오래된 결과를 거부하는지 검사한다.
- 동일 구성 반복과 근거 없는 주장 탐지의 정확도는 클라이언트 모델 평가로 별도 측정한다.
  서버 테스트나 하나의 완성 덱만으로 통계적인 Slop 감소율을 주장하지 않는다.
- 프롬프트 지침의 효과는 `evals/` 아래 클라이언트 모델 eval로 측정한다. 같은 케이스를
  변경 전 커밋과 현재 소스의 준비 프롬프트로 생성해 결정적 지표, 화면 문구 rubric 점수와
  렌더 스크린샷 블라인드 비교로 대조한다. rubric 생성 루프의 효과는 같은 eval 의 루프
  조건으로 잰다. 모델 호출이 필요하므로 전체 검증에는 포함하지 않으며 결과는 `output/`에 남긴다.

대표 덱 검증에서는 목차 행·좌우 비교·흐름도·비대칭 수치 강조·여백 있는 마무리를 함께
사용한다. 정상적인 여백과 강조를 오탐으로 평준화하지 않았는지 스크린샷과 의도를 비교한다.
중간 준비·수신 응답, 수정 전후 화면과 최종 HTML/PPTX는 생성 산출물로 보관하고,
작동 조건은 코드·테스트·이 문서에 남긴다.

## 실행

```bash
uv run pytest                                    # 전체 테스트
uv run pytest tests/test_xxx.py -v               # 특정 파일
uv run pytest tests/test_xxx.py::test_func -v    # 특정 함수
```
