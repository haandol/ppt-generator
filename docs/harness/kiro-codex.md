# Kiro · Codex 에서 스킬로 쓰기

`ppt-generator` 는 Claude Code 플러그인으로 배포되지만, 워크플로우의 실체는
**MCP 서버 + `prepare_*`/`ingest_*` 핸드셰이크**다. 이 핸드셰이크는 JSON 을 생성할 수
있는 MCP 클라이언트라면 무엇이든 구동할 수 있으므로, **Kiro** 와 **Codex** 에서도
동일한 워크플로우를 쓸 수 있다.

Claude Code 는 `skills/ppt-*/SKILL.md` 를 자동으로 로드하지만 Kiro·Codex 는 그렇지 않으므로,
MCP 서버를 등록하고 각 하니스가 자동으로 읽는 진입점이 스킬을 가리키게 한다. 진입점은
스킬을 참조만 하고 절차를 복제하지 않는다. 프롬프트·스키마·후처리는 서버에 있으므로 계약과
산출물 포맷은 하니스와 무관하게 같다.

---

## 공통 — MCP 서버 등록

두 하니스 모두 로컬 클론을 stdio MCP 로 실행한다. 자격 증명은 필요 없다
(서버가 LLM 을 호출하지 않는다).

```bash
git clone https://github.com/haandol/ppt-generator.git
cd ppt-generator
uv sync
# 서버 Playwright 캡처를 쓸 거면
uv sync --group visual-qa
uv run --group visual-qa playwright install chromium
```

등록에 쓸 커맨드는 아래와 같다. `/path/to/ppt-generator` 를 실제 클론 경로로 바꾼다.

```json
{
  "command": "uv",
  "args": ["--directory", "/path/to/ppt-generator", "run", "ppt-generator"],
  "env": { "PPT_LOG_DIR": "/tmp/ppt-generator" }
}
```

`env` 블록은 선택 사항이다(로깅용). 환경변수 전체는
[environment.md](environment.md) 참조.

---

## Kiro

Kiro 는 `.kiro/steering/*.md`(steering)와 `.kiro/settings/mcp.json`(MCP)를 자동으로
읽는다. 이 리포에는 두 파일이 이미 들어 있다:

- `.kiro/steering/ppt-generator.md` — 어느 스킬을 언제 열지 안내하는 steering
  (`inclusion: always` 로 세션마다 자동 로드).
- `.kiro/settings/mcp.json.example` — MCP 등록 예시. 실제 등록은 아래처럼 한다.

### 1. MCP 등록

`.kiro/settings/mcp.json`(워크스페이스) 또는 `~/.kiro/settings/mcp.json`(전역)에
서버를 추가한다:

```json
{
  "mcpServers": {
    "ppt-generator": {
      "command": "uv",
      "args": ["--directory", "/path/to/ppt-generator", "run", "ppt-generator"],
      "env": { "PPT_LOG_DIR": "/tmp/ppt-generator" },
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

리포에 있는 `.kiro/settings/mcp.json.example` 을 복사해 `mcp.json` 으로 두고 경로만
고치면 된다. `autoApprove` 에 자주 쓰는 도구(예: `export_html`, `export_pptx`)를 넣으면 매번 승인
프롬프트가 뜨지 않는다.

### 2. 사용

자연어로 요청하면 된다:

```
context.md 를 읽고 ppt-generator 로 발표자료를 만들어줘.
```


---

## Codex

Codex 는 리포 루트의 [`AGENTS.md`](../../AGENTS.md) 를 자동으로 읽고, MCP 서버는
`~/.codex/config.toml` 의 `[mcp_servers.*]` 로 등록한다.

### 1. MCP 등록

`~/.codex/config.toml` 에 추가한다:

```toml
[mcp_servers.ppt-generator]
command = "uv"
args = ["--directory", "/path/to/ppt-generator", "run", "ppt-generator"]
env = { PPT_LOG_DIR = "/tmp/ppt-generator" }
```

또는 CLI 로:

```bash
codex mcp add ppt-generator -- uv --directory /path/to/ppt-generator run ppt-generator
```

### 2. 워크플로우 컨텍스트

리포 안에서는 `AGENTS.md` 의 prepare/ingest 계약을 자동으로 참고한다. 리포 밖에서
발표자료만 만들 때는 아래 프롬프트를 커스텀 프롬프트(`~/.codex/prompts/ppt.md`)로 저장해두고
`/ppt` 로 불러 쓰면 스킬과 같은 안내를 준다:

```markdown
ppt-generator MCP 서버로 발표자료를 만든다. 서버는 LLM 을 호출하지 않는다 —
각 생성 단계는 prepare_*(프롬프트+response_schema 반환) / ingest_*(검증·저장) 쌍이다.
네가 response_schema 를 정확히 따르는 JSON 을 생성해 ingest 로 되돌린다.

단계별 절차는 서버가 노출하는 MCP instructions 를 따른다 (도구 목록·호출 순서가
거기에 있다). 클론 경로에 접근할 수 있으면 skills/ppt-*/SKILL.md 를 열어 그대로
따르는 편이 정확하다 — 그것이 워크플로우의 소스다.

지켜야 할 것:
- response_schema 를 정확히 따른다. ingest 검증 실패 시 오류에 맞게 고쳐 재시도.
- 슬라이드 생성은 병렬로 (서버측 stateless).
- 아웃라인은 4~20장, Title → Agenda → 최소 1개 Body → Closing 구조다.
- 완성 요청은 별도 아웃라인 승인 없이 deck review와 Visual QA까지 진행한다.
- 디자인 이후 발표 대본 작성·수정은 skills/ppt-speaker-script/SKILL.md를 따른다.
- 슬라이드 생성 뒤 화면 문구 rubric 평가와 미달 슬라이드 재생성은 skills/ppt-copy-review/SKILL.md를 따른다.
- 여러 편집 후 안정 체크포인트에서 export_html + export_pptx를 호출한다.
- 최종 HTML은 사용 가능한 브라우저로 연다.
- 시각 patch는 자동 적용하고 텍스트·데이터·요소 수·슬라이드 수 변경만 확인한다.
```

### 3. 사용

```
context.md 를 읽고 ppt-generator 로 발표자료를 만들어줘.
```

---

## 하니스별 진입점 요약

| 하니스        | 스킬 로딩            | MCP 등록 위치                       | 리포에 포함된 진입점                     |
| ------------- | -------------------- | ----------------------------------- | ---------------------------------------- |
| Claude Code   | `skills/` 자동 로드  | 플러그인 매니페스트                 | `.claude-plugin/plugin.json`, `skills/`  |
| Kiro          | steering 로 안내     | `.kiro/settings/mcp.json`           | `.kiro/steering/ppt-generator.md`, `.kiro/settings/mcp.json.example` |
| Codex         | `AGENTS.md` 로 안내  | `~/.codex/config.toml`              | `AGENTS.md`, 위 커스텀 프롬프트 템플릿   |
