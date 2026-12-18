"""화면 문구 rubric 평가 서비스 (ADR design/0020).

축 1(인지부하)은 서버가 결정적으로 계산하고, 축 2·3과 사실 보존 게이트는 클라이언트
모델이 판단한다. 이 서비스는 판단 입력·태스크를 조립하고(prepare), 응답을 검증하며
(ingest), 재생성 여부와 재생성 피드백을 만든다. 상태가 없어 eval 에서도 그대로 쓴다.
"""

from __future__ import annotations

import json

from ppt_generator.interfaces.constants import (
    COPY_REVIEW_REVISION_MAX_SCORE,
    COPY_REVIEW_SYSTEM_PROMPT,
    COPY_REVISION_FEEDBACK_MAX_CHARS,
    COPY_REVISION_FEEDBACK_TEMPLATE,
)
from ppt_generator.interfaces.handoff import build_llm_task, validate_llm_output
from ppt_generator.interfaces.output_models.review import (
    CopyReviewFinding,
    CopyReviewOutput,
    CopyReviewSlide,
)
from ppt_generator.interfaces.schemas import PptxSlideSpec, SlideOutline
from ppt_generator.interfaces.spec_utils.cognitive_load import (
    CognitiveLoad,
    compute_cognitive_load,
    visible_texts,
)

REVIEWABLE_EXCLUDED_TYPES = ("title", "closing")


def is_reviewable(spec: PptxSlideSpec) -> bool:
    """축 2·3은 content 슬라이드만 판단한다. title·closing 은 축 1만 계산한다."""
    return (spec.slide_type or "content") not in REVIEWABLE_EXCLUDED_TYPES


def build_slide_input(
    slide_index: int,
    spec: PptxSlideSpec,
    outline: SlideOutline | None,
) -> dict:
    """한 슬라이드의 판단 입력 — 아웃라인, 보이는 텍스트, 요소 요약, 축 1 결과."""
    elements: list[dict] = []
    for index, textbox in enumerate(spec.textboxes):
        elements.append({"element": f"textbox[{index}]", **_box(textbox)})
    for index, shape in enumerate(spec.shapes):
        item: dict[str, object] = {
            "element": f"shape[{index}]",
            "shape_type": shape.shape_type,
        }
        item.update(_box(shape))
        if shape.start_arrow or shape.end_arrow:
            item["arrow"] = True
        if shape.component_id:
            item["component_id"] = shape.component_id
        elements.append(item)
    for index, image in enumerate(spec.images):
        elements.append({"element": f"image[{index}]", **_box(image)})
    data: dict = {
        "slide_index": slide_index,
        "slide_type": spec.slide_type or "content",
        "visible_text": [
            {"element": item.element, "text": item.text} for item in visible_texts(spec)
        ],
        "elements": elements,
        "cognitive_load": compute_cognitive_load(spec).to_dict(),
    }
    if outline is not None:
        data["outline"] = {
            "title": outline.title,
            "content_summary": outline.content_summary,
            "source_refs": outline.source_refs,
            "assumptions": outline.assumptions,
        }
    return data


def prepare(slide_inputs: list[dict]) -> dict:
    """판단 입력 목록으로 평가 태스크를 조립한다."""
    if not slide_inputs:
        raise ValueError("copy review needs at least one content slide")
    payload = json.dumps({"slides": slide_inputs}, ensure_ascii=False, indent=2)
    return build_llm_task(
        system_prompt=COPY_REVIEW_SYSTEM_PROMPT,
        user_prompt=(
            f"Evaluate each slide with the rubric.\n\n<slides>\n{payload}\n</slides>"
        ),
        response_schema=CopyReviewOutput.model_json_schema(),
    )


def ingest(output_json: str | dict) -> CopyReviewOutput:
    """클라이언트가 생성한 평가 JSON 을 응답 모델로 검증한다."""
    return validate_llm_output(CopyReviewOutput, output_json)


def revision_reasons(review: CopyReviewSlide | None, load: CognitiveLoad) -> list[str]:
    """생성 루프 재생성 조건 중 해당하는 것을 반환한다 (빈 목록이면 통과)."""
    reasons: list[str] = []
    if load.exceeds_threshold:
        reasons.append("cognitive_load")
    if review is not None:
        if review.information_value <= COPY_REVIEW_REVISION_MAX_SCORE:
            reasons.append("information_value")
        if review.visualization_fit <= COPY_REVIEW_REVISION_MAX_SCORE:
            reasons.append("visualization_fit")
        if review.fact_preservation == "fail":
            reasons.append("fact_preservation")
    return reasons


def format_revision_feedback(
    review: CopyReviewSlide | None, load: CognitiveLoad
) -> str:
    """평가 결과를 다음 생성 준비에 넘길 피드백 문자열로 만든다."""
    lines = [
        f"- cognitive_load: score {load.score} (L={load.index}, "
        f"reading units {load.reading_units}; text {load.text}, images {load.images}, "
        f"nodes {load.nodes}, connectors {load.connectors}); "
        f"regenerate at score >= {load.revision_threshold}."
    ]
    if load.exceeds_threshold:
        lines.append(
            "  Reduce visible text first; show quantities, order and structure "
            "visually with short labels."
        )
    if review is not None:
        lines.append(f"- information_value: {review.information_value}/5")
        lines += _finding_lines(review.information_findings)
        lines.append(f"- visualization_fit: {review.visualization_fit}/5")
        lines += _finding_lines(review.visualization_findings)
        if review.fact_preservation == "fail":
            lines.append("- fact_preservation: fail — restore these facts:")
            lines += [f"  - {fact}" for fact in review.missing_facts]
    return "\n".join(lines)


def wrap_revision_feedback(feedback: str) -> str:
    """디자인 준비 단계 입력을 서버 템플릿으로 감싸 생성 프롬프트에 넣는다."""
    feedback = feedback.strip()
    if not feedback:
        return ""
    if len(feedback) > COPY_REVISION_FEEDBACK_MAX_CHARS:
        raise ValueError(
            f"revision_feedback exceeds {COPY_REVISION_FEEDBACK_MAX_CHARS} characters"
        )
    return COPY_REVISION_FEEDBACK_TEMPLATE.format(feedback=feedback)


def _finding_lines(findings: list[CopyReviewFinding]) -> list[str]:
    return [
        f"  - {finding.target}: {finding.issue} → {finding.suggestion}"
        for finding in findings
    ]


def _box(element: object) -> dict:
    return {
        "box": [
            round(getattr(element, name), 1)
            for name in ("left_px", "top_px", "width_px", "height_px")
        ]
    }
