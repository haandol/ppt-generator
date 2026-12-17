# Environment & Configuration

## Prerequisites

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) 패키지 매니저

모델 자격 증명은 필요 없습니다. 생성은 MCP 클라이언트의 모델이 수행합니다 ([offload/0001](../adr/offload/0001-client-llm-offload-plugin.md)).

## 환경변수

`interfaces/constants.py` / `server.py` 가 읽는 변수입니다.

| 환경변수                   | 값                    | 설명                                                                                                     |
| -------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------- |
| `VISUAL_QA_PARALLEL`       | 정수 (기본: 8)        | Visual QA 스크린샷 캡처 병렬 워커 수 (Playwright, 서버측). 분석·수정 생성은 클라이언트 담당              |
| `VISUAL_QA_MAX_ITERATIONS` | 정수 (기본: 2)        | Visual QA 최대 수정 반복 횟수 (클라이언트가 오케스트레이션하는 루프의 상한 힌트)                          |
| `SCREENSHOT_TIMEOUT`       | 정수(초) (기본: 60)   | 슬라이드 스크린샷 캡처 타임아웃 (초)                                                                     |
| `PPT_LOG_DIR`              | 디렉토리 경로 문자열  | 세션별 로그 파일 디렉토리 (권장, 예: `/tmp/ppt-generator`). 서버 전역 로그(`_server.log`) 포함, 10MB 회전·백업 2개 |
| `PPT_LOG_FILE`             | 파일 경로 문자열      | 단일 로그 파일 경로 (레거시, `PPT_LOG_DIR` 우선). 10MB 회전·백업 2개                                     |

> `PPT_LOG_DIR` 이 설정되면 프로젝트별 동적 로그 핸들러가 붙고, 서버 전역 로그(`_server.log`)에 MCP stdio 통신 에러 등을 기록합니다. `PPT_LOG_DIR` 과 `PPT_LOG_FILE` 이 모두 설정되면 `PPT_LOG_DIR` 이 우선합니다.

## MCP Client Configuration

서버는 자격 증명 없이 `uv --directory ... run ppt-generator` 형태로 stdio MCP 로 실행합니다.

```json
{
  "mcpServers": {
    "ppt-generator": {
      "command": "uv",
      "args": ["--directory", "/path/to/ppt-generator", "run", "ppt-generator"],
      "env": {
        "PPT_LOG_DIR": "/tmp/ppt-generator"
      }
    }
  }
}
```

`env` 블록은 선택 사항입니다. 로깅이 필요 없으면 통째로 생략할 수 있습니다.

## Claude Code 플러그인

이 저장소는 Claude Code 플러그인(`.claude-plugin/plugin.json`)으로도 배포됩니다. 플러그인 매니페스트는 위와 동일하게 서버를 stdio 로 실행하되, 경로를 `${CLAUDE_PLUGIN_ROOT}` 로 지정합니다:

```json
{
  "mcpServers": {
    "ppt-generator": {
      "command": "uv",
      "args": ["--directory", "${CLAUDE_PLUGIN_ROOT}", "run", "ppt-generator"]
    }
  }
}
```

플러그인은 `skills/` 의 워크플로우 스킬을 함께 배포합니다.

## Kiro / Codex

[kiro-codex.md](kiro-codex.md) 를 참조하세요.

## Visual QA 브라우저 캡처

서버 캡처를 사용하려면 Playwright 브라우저 바이너리가 필요합니다:

```bash
uv sync --group visual-qa
uv run --group visual-qa playwright install chromium
```

Playwright가 없으면 클라이언트 브라우저로 PNG를 캡처해
`prepare_visual_qa_analysis`의 `screenshot_path`로 전달할 수 있습니다.
