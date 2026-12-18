"""화면 문구 rubric 평가 핸들러 (prepare/ingest, ADR design/0020).

평가는 보고 전용이다. 슬라이드를 고치지 않고, 점수·재생성 여부·재생성 피드백을
반환하며 최신 평가를 프로젝트 산출물(copy_review.json)로 저장한다.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from ppt_generator.interfaces.constants import COPY_REVIEW_MAX_REVISIONS
from ppt_generator.interfaces.schemas import DesignSpec, PptxSlideSpec, SlideOutline
from ppt_generator.interfaces.spec_utils.cognitive_load import compute_cognitive_load
from ppt_generator.interfaces.spec_utils.serializer import slide_spec_fingerprint
from ppt_generator.interfaces.utils import parse_outline_json
from ppt_generator.tools.design import copy_review
from ppt_generator.tools.design.edit_context import (
    decode_signed_context,
    encode_signed_context,
    project_edit_lock,
)

if TYPE_CHECKING:
    from ppt_generator.tools.design.handlers.deps import DesignDeps
    from ppt_generator.tools.project.service import ProjectService

logger = logging.getLogger(__name__)

COPY_REVIEW_FILE = "copy_review.json"
_CONTEXT_KIND = "copy_review"
_CONTEXT_VERSION = 1


def handle_prepare_copy_review(
    deps: DesignDeps,
    *,
    project_id: str,
    slide_indices: str,
) -> str:
    """대상 슬라이드의 판단 입력·축 1 결과·rubric·응답 스키마를 반환한다."""
    project_service = deps.project_service
    _, project_dir = project_service.resolve_existing_project_dir(project_id)
    design_spec = project_service.load_design_spec(project_dir)
    targets = _target_indices(design_spec, _parse_indices(slide_indices))
    outlines = _slide_outlines(project_service, project_dir, len(design_spec.slides))

    inputs = [
        copy_review.build_slide_input(
            index, design_spec.slides[index - 1], outlines.get(index)
        )
        for index in targets
    ]
    task = copy_review.prepare(inputs)
    task["project_id"] = project_id
    task["slide_indices"] = targets
    task["previous_reviews"] = saved_reviews(project_dir, design_spec)
    task["review_context"] = encode_signed_context(
        {
            "kind": _CONTEXT_KIND,
            "version": _CONTEXT_VERSION,
            "project_id": project_id,
            "fingerprints": {
                str(index): review_fingerprint(design_spec.slides[index - 1])
                for index in targets
            },
        },
        project_dir,
    )
    return json.dumps(task, ensure_ascii=False)


def handle_ingest_copy_review(
    deps: DesignDeps,
    *,
    project_id: str,
    review_json: str,
    review_context: str,
) -> str:
    """평가를 검증·저장하고 슬라이드별 점수와 재생성 여부·피드백을 반환한다."""
    project_service = deps.project_service
    _, project_dir = project_service.resolve_existing_project_dir(project_id)
    context = decode_signed_context(review_context, project_dir)
    if (
        context.get("kind") != _CONTEXT_KIND
        or context.get("version") != _CONTEXT_VERSION
        or context.get("project_id") != project_id
        or not isinstance(context.get("fingerprints"), dict)
    ):
        raise ValueError("review_context does not match copy review request")
    prepared: dict[str, str] = context["fingerprints"]

    output = copy_review.ingest(review_json)
    unprepared = sorted(
        s.slide_index for s in output.slides if str(s.slide_index) not in prepared
    )
    if unprepared:
        raise ValueError(f"copy review includes slides not prepared: {unprepared}")

    with project_edit_lock(project_dir):
        design_spec = project_service.load_design_spec(project_dir)
        slides = design_spec.slides
        stale = sorted(
            s.slide_index
            for s in output.slides
            if s.slide_index > len(slides)
            or review_fingerprint(slides[s.slide_index - 1])
            != prepared[str(s.slide_index)]
        )
        if stale:
            raise ValueError(
                f"Stale review_context: slides changed after prepare: {stale}"
            )

        store = _load_store(project_dir)
        results = []
        for review in output.slides:
            spec = slides[review.slide_index - 1]
            load = compute_cognitive_load(spec)
            reasons = copy_review.revision_reasons(review, load)
            entry = {
                "slide_index": review.slide_index,
                "slide_type": spec.slide_type or "content",
                "cognitive_load": load.to_dict(),
                "information_value": review.information_value,
                "visualization_fit": review.visualization_fit,
                "fact_preservation": review.fact_preservation,
                "needs_revision": bool(reasons),
                "revision_reasons": reasons,
            }
            store["slides"][str(review.slide_index)] = {
                **entry,
                "review": review.model_dump(),
                "spec_fingerprint": prepared[str(review.slide_index)],
            }
            if reasons:
                entry["revision_feedback"] = copy_review.format_revision_feedback(
                    review, load
                )
            results.append(entry)
        _write_store(project_dir, store)
        deck = saved_reviews(project_dir, design_spec)

    logger.info(
        "copy review ingested: %d slide(s), %d need revision",
        len(results),
        sum(1 for r in results if r["needs_revision"]),
    )
    return json.dumps(
        {
            "project_id": project_id,
            "slides": results,
            "needs_revision": [
                r["slide_index"] for r in results if r["needs_revision"]
            ],
            "max_revisions_per_slide": COPY_REVIEW_MAX_REVISIONS,
            "deck": deck,
        },
        ensure_ascii=False,
    )


def review_fingerprint(spec: PptxSlideSpec) -> str:
    """평가 대상(화면 상태)만 결속한다. 발표자 노트 변경은 평가를 낡게 만들지 않는다."""
    return slide_spec_fingerprint(replace(spec, speaker_notes=""))


def saved_reviews(project_dir: Path, design_spec: DesignSpec) -> dict:
    """저장된 최신 평가를 덱 요약으로 반환한다. 스펙이 바뀐 슬라이드는 stale."""
    store = _load_store(project_dir)
    slides = design_spec.slides
    rows = []
    for key in sorted(store["slides"], key=int):
        saved = store["slides"][key]
        index = int(key)
        current = (
            review_fingerprint(slides[index - 1]) if index <= len(slides) else None
        )
        rows.append(
            {
                "slide_index": index,
                "cognitive_load_score": saved["cognitive_load"]["score"],
                "information_value": saved["information_value"],
                "visualization_fit": saved["visualization_fit"],
                "fact_preservation": saved["fact_preservation"],
                "needs_revision": saved["needs_revision"],
                "stale": current != saved["spec_fingerprint"],
            }
        )
    fresh = [row for row in rows if not row["stale"]]
    return {
        "slides": rows,
        "reviewed": len(fresh),
        "stale": [row["slide_index"] for row in rows if row["stale"]],
        "needs_revision": [
            row["slide_index"] for row in fresh if row["needs_revision"]
        ],
    }


def _parse_indices(raw: str) -> list[int]:
    """1-based comma 문자열을 정수 목록으로 읽는다. 빈 문자열은 전체 content 슬라이드."""
    try:
        return [int(part) for part in raw.split(",") if part.strip()]
    except ValueError as exc:
        raise ValueError(
            f"slide_indices must be comma-separated integers: {raw!r}"
        ) from exc


def _target_indices(
    design_spec: DesignSpec, slide_indices: list[int] | None
) -> list[int]:
    slides = design_spec.slides
    if not slide_indices:
        targets = [
            index
            for index, spec in enumerate(slides, start=1)
            if copy_review.is_reviewable(spec)
        ]
        if not targets:
            raise ValueError("No content slides to review")
        return targets
    if len(set(slide_indices)) != len(slide_indices):
        raise ValueError("slide_indices must be unique")
    for index in slide_indices:
        if index < 1 or index > len(slides):
            raise ValueError(
                f"Invalid slide_index: {index} (valid range: 1-{len(slides)})"
            )
        if not copy_review.is_reviewable(slides[index - 1]):
            raise ValueError(
                f"Slide {index} is a title/closing slide; only cognitive load applies"
            )
    return sorted(slide_indices)


def _slide_outlines(
    project_service: ProjectService, project_dir: Path, slide_count: int
) -> dict[int, SlideOutline]:
    """아웃라인이 덱과 같은 길이일 때만 슬라이드별로 대응시킨다 (임포트 덱은 없음)."""
    try:
        outline = parse_outline_json(project_service.load_outline(project_dir))
    except (FileNotFoundError, ValueError):
        return {}
    if len(outline.slides) != slide_count:
        return {}
    return {index: slide for index, slide in enumerate(outline.slides, start=1)}


def _load_store(project_dir: Path) -> dict:
    path = project_dir / COPY_REVIEW_FILE
    if not path.exists():
        return {"version": 1, "slides": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("slides"), dict):
        raise ValueError(f"Invalid {COPY_REVIEW_FILE}")
    return data


def _write_store(project_dir: Path, store: dict) -> None:
    path = project_dir / COPY_REVIEW_FILE
    fd, tmp = tempfile.mkstemp(dir=project_dir, prefix=".copy_review.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(store, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
