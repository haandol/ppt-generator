---
name: ppt-copy-review
description: Score how much each slide spends the audience's attention — deterministic cognitive load plus an information-value, visualization-fit and fact-preservation rubric — report a scoreboard, and drive bounded regeneration of failing slides.
---

# ppt-copy-review

[공통 핸드셰이크](../_shared/handshake.md)를 적용한다. 서버가 인지부하 점수 계산, rubric,
응답 schema, 검증·저장과 재생성 판정을 소유하고, 클라이언트는 rubric 판단과 재생성 순서를
맡는다. rubric 기준은 반환된 system_prompt가 정본이며 이 문서에 복제하지 않는다.

## 평가

1. `mcp__ppt-generator__prepare_copy_review(project_id, slide_indices)`.
   `slide_indices`는 1-based comma 문자열이고 비우면 모든 content 슬라이드다.
   title·closing은 인지부하만 받으므로 지정하지 않는다. `previous_reviews`로 저장된
   점수와 `stale`(평가 뒤 화면이 바뀐 슬라이드)을 확인한다.
2. 반환된 system_prompt·user_prompt·response_schema로 슬라이드마다 판단한다.
   `cognitive_load`는 서버 계산값이므로 다시 매기지 않는다.
3. `mcp__ppt-generator__ingest_copy_review(project_id, review_json, review_context)`.
   같은 prepare의 `review_context`를 그대로 되돌린다. stale 오류면 새로 준비한다.

## 점수표 보고

ingest 결과의 슬라이드별 `cognitive_load.score`(1 = 가벼움 … 5 = 과부하),
`information_value`·`visualization_fit`(5 = 좋음), `fact_preservation`과 `revision_reasons`를
표로 보여주고 `deck` 요약(평가 수, stale, 재생성 대상)을 덧붙인다. 낮은 점수에는 근거
문구와 개선 방향을 함께 적는다. 단독 평가는 보고 전용이며 슬라이드를 고치지 않는다.

## 생성 루프 재생성

`ppt-design`의 생성 루프와 `ppt-modify`의 슬라이드 추가에서만 자동으로 다시 생성한다.

- 서버가 `needs_revision`으로 표시한 슬라이드만 대상이다.
- 해당 슬라이드의 `revision_feedback`을 그대로 `mcp__ppt-generator__prepare_design_slide(project_id, slide_index, revision_feedback)`
  (추가한 슬라이드는 `mcp__ppt-generator__prepare_slide_edit(project_id, action, slide_index, title, content_summary, revision_feedback)`)에
  전달해 다시 생성·수신한 뒤 그 슬라이드만 다시 평가한다. 기준을 넘은 슬라이드는 다시 평가하지 않는다.
- 슬라이드당 재생성은 결과의 `max_revisions_per_slide`(2회)까지다.
- 그 뒤에도 대상이거나, 기준을 맞추려면 아웃라인의 사실·주장을 빼거나 슬라이드를 나눠야 하면
  자동으로 고치지 않는다. 남은 점수와 선택지(내용 축소, 슬라이드 분할, 현재 상태 유지)를
  사용자에게 묻는다.
- 기존·임포트 덱의 단독 평가는 재생성하지 않고 보고만 한다.
