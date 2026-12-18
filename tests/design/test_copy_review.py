"""화면 문구 rubric 평가 prepare/ingest와 생성 루프 연동 (ADR design/0020)."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest

from ppt_generator.interfaces.constants import (
    COPY_REVIEW_SYSTEM_PROMPT,
    COPY_REVISION_FEEDBACK_MAX_CHARS,
)
from ppt_generator.interfaces.llm_output_models import CopyReviewOutput
from ppt_generator.interfaces.schemas import (
    DesignSpec,
    PptxParagraph,
    PptxSlideSpec,
    PptxTextBox,
    PptxTextRun,
    ProjectMetadata,
    SlideOutline,
)
from ppt_generator.tools.design.handlers.copy_review import (
    COPY_REVIEW_FILE,
    handle_ingest_copy_review,
    handle_prepare_copy_review,
)
from ppt_generator.tools.design.handlers.deps import DesignDeps
from ppt_generator.tools.design.handlers.generation import (
    handle_finalize_design_spec,
    handle_ingest_design_slide,
    handle_prepare_design_slide,
)
from ppt_generator.tools.design.handlers.modification import (
    handle_ingest_slide_edit,
    handle_prepare_slide_edit,
)
from ppt_generator.tools.design.service import DesignService
from ppt_generator.tools.project.service import ProjectService

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _slide(text: str, slide_type: str = "content") -> PptxSlideSpec:
    return PptxSlideSpec(
        slide_type=slide_type,
        textboxes=[
            PptxTextBox(
                left_px=64,
                top_px=200,
                width_px=1000,
                height_px=120,
                paragraphs=[PptxParagraph(runs=[PptxTextRun(text=text)])],
            )
        ],
    )


def _outline(title: str, slide_type: str) -> SlideOutline:
    return SlideOutline(
        title=title,
        content_summary=f"{title}: 빌드 12분→3분",
        slide_type=slide_type,
        component_hint="custom",
        layout_plan="전후 비교",
    )


def _content_payload(text: str = "빌드 12분 → 3분") -> dict:
    return {
        "grid_layout": {
            "regions": ["content"],
            "content_columns": 1,
            "content_rows": 1,
        },
        "cell_assignment": {
            "cells": [{"id": "c1", "region": "content", "row": 1, "col": 1}]
        },
        "design_doc": {
            "topic": "CI",
            "layout_summary": "한 문장",
            "layout": [
                {"id": "body", "kind": "section", "cell_id": "c1"},
                {
                    "id": "body.claim",
                    "parent_id": "body",
                    "kind": "component",
                    "cell_id": "c1",
                },
            ],
        },
        "textboxes": [
            {
                "left_px": 64,
                "top_px": 200,
                "width_px": 1000,
                "height_px": 120,
                "component_id": "body.claim",
                "grid_cell": "c1",
                "paragraphs": [{"runs": [{"text": text, "font_size_pt": 24}]}],
            }
        ],
    }


@pytest.fixture
def deck(tmp_path: Path, monkeypatch) -> tuple[DesignDeps, str, Path]:
    """title · content · content · closing 4장 덱."""
    monkeypatch.setattr(
        "ppt_generator.tools.project.service.PPT_GENERATOR_HOME", tmp_path
    )
    projects = ProjectService()
    project_id, directory = projects.resolve_project_dir("copy-review")
    projects.save_metadata(directory, ProjectMetadata(topic="CI", num_slides=4))
    types = ["title", "content", "content", "closing"]
    outlines = [_outline(f"슬라이드 {i + 1}", t) for i, t in enumerate(types)]
    projects.save_outline(
        directory,
        json.dumps({"slides": [asdict(o) for o in outlines]}, ensure_ascii=False),
    )
    projects.save_design_spec(
        directory,
        DesignSpec([_slide(f"{o.title} 본문", o.slide_type) for o in outlines]),
    )
    return DesignDeps(projects, DesignService()), project_id, directory


def _review(index: int, **overrides) -> dict:
    review = {
        "slide_index": index,
        "information_value": 5,
        "visualization_fit": 5,
        "fact_preservation": "pass",
    }
    review.update(overrides)
    return review


def _prepare(deps, project_id, slide_indices: str = "") -> dict:
    return json.loads(
        handle_prepare_copy_review(
            deps, project_id=project_id, slide_indices=slide_indices
        )
    )


def _ingest(deps, project_id, prepared: dict, slides: list[dict]) -> dict:
    return json.loads(
        handle_ingest_copy_review(
            deps,
            project_id=project_id,
            review_json=json.dumps({"slides": slides}, ensure_ascii=False),
            review_context=prepared["review_context"],
        )
    )


# --- 축 1이 수신 결과와 덱 요약에 포함된다 ---


def test_design_slide_ingest_and_finalize_report_cognitive_load(deck) -> None:
    deps, project_id, _ = deck
    prepared = json.loads(
        handle_prepare_design_slide(
            deps,
            project_id=project_id,
            slide_index=2,
            outline_json="",
            total_slides=4,
            color_theme="dark",
        )
    )
    result = json.loads(
        handle_ingest_design_slide(
            deps,
            project_id=project_id,
            slide_index=2,
            spec_json=json.dumps(_content_payload(), ensure_ascii=False),
            generation_context=prepared["generation_context"],
            color_theme="dark",
        )
    )
    load = result["cognitive_load"]
    assert load["score"] == 1
    assert load["revision_threshold"] == 4
    assert set(load["contributions"]) == {"text", "images", "nodes", "connectors"}

    final = json.loads(
        handle_finalize_design_spec(deps, project_id=project_id, overflow_json="")
    )
    summary = final["cognitive_load_summary"]
    assert [row["slide_index"] for row in summary["slides"]] == [1, 2, 3, 4]
    assert summary["max_score"] >= 1


def test_slide_edit_ingest_reports_cognitive_load(deck) -> None:
    deps, project_id, _ = deck
    prepared = json.loads(
        handle_prepare_slide_edit(
            deps,
            project_id=project_id,
            action="add",
            slide_index=-1,
            title="추가",
            content_summary="빌드 12분→3분",
            component_hint="custom",
            slide_type="content",
            speaker_notes="",
            color_theme="dark",
        )
    )
    result = json.loads(
        handle_ingest_slide_edit(
            deps,
            project_id=project_id,
            action="add",
            slide_index=-1,
            spec_json=json.dumps(_content_payload(), ensure_ascii=False),
            edit_context=prepared["edit_context"],
            color_theme="dark",
        )
    )
    assert result["cognitive_load"]["score"] == 1


# --- 평가 준비 ---


def test_prepare_defaults_to_content_slides_with_rubric_and_schema(deck) -> None:
    deps, project_id, _ = deck
    prepared = _prepare(deps, project_id)
    assert prepared["slide_indices"] == [2, 3]
    assert prepared["system_prompt"] == COPY_REVIEW_SYSTEM_PROMPT
    assert prepared["response_schema"] == CopyReviewOutput.model_json_schema()
    slides = json.loads(
        prepared["user_prompt"].split("<slides>")[1].split("</slides>")[0]
    )["slides"]
    assert [s["slide_index"] for s in slides] == [2, 3]
    for slide in slides:
        assert slide["cognitive_load"]["score"] == 1
        assert slide["outline"]["content_summary"].endswith("빌드 12분→3분")
        assert slide["visible_text"][0]["element"] == "textbox[0]"
    assert prepared["previous_reviews"]["slides"] == []


@pytest.mark.parametrize("indices", ["1", "4", "9", "2,2", "x"])
def test_prepare_rejects_title_closing_invalid_or_duplicate_indices(
    deck, indices: str
) -> None:
    deps, project_id, _ = deck
    with pytest.raises(ValueError):
        _prepare(deps, project_id, indices)


# --- 평가 수신 검증 ---


@pytest.mark.parametrize(
    "bad",
    [
        _review(2, information_value=0),
        _review(2, visualization_fit=6),
        _review(2, information_value=3),  # 근거 없는 3점 이하
        _review(2, visualization_fit=2),
        _review(2, fact_preservation="fail"),  # 빠진 사실 없는 실패
    ],
)
def test_ingest_rejects_invalid_scores_and_missing_evidence(deck, bad: dict) -> None:
    deps, project_id, _ = deck
    prepared = _prepare(deps, project_id)
    with pytest.raises(ValueError):
        _ingest(deps, project_id, prepared, [bad])


def test_ingest_rejects_slides_that_were_not_prepared(deck) -> None:
    deps, project_id, _ = deck
    prepared = _prepare(deps, project_id, "2")
    with pytest.raises(ValueError, match="not prepared"):
        _ingest(deps, project_id, prepared, [_review(3)])


def test_ingest_rejects_slide_changed_after_prepare_but_not_notes(deck) -> None:
    deps, project_id, directory = deck
    projects = deps.project_service
    prepared = _prepare(deps, project_id)
    current = projects.load_design_spec_slide(directory, 1)
    projects.save_design_spec_slide(
        directory, 1, replace(current, speaker_notes="노트만 바뀜")
    )
    _ingest(deps, project_id, prepared, [_review(2)])

    prepared = _prepare(deps, project_id)
    projects.save_design_spec_slide(directory, 1, _slide("화면이 바뀐 슬라이드"))
    with pytest.raises(ValueError, match="Stale"):
        _ingest(deps, project_id, prepared, [_review(2)])


# --- 재생성 판정·피드백·저장 ---


def test_ingest_marks_revision_with_feedback_and_saves_latest(deck) -> None:
    deps, project_id, directory = deck
    prepared = _prepare(deps, project_id)
    finding = {
        "target": "몇 분에서 며칠",
        "issue": "아무것도 구분하지 못하는 범위",
        "suggestion": "측정값으로 바꾼다",
    }
    result = _ingest(
        deps,
        project_id,
        prepared,
        [
            _review(2, information_value=3, information_findings=[finding]),
            _review(
                3,
                fact_preservation="fail",
                missing_facts=["단, 계정당 1,000개 제한"],
            ),
        ],
    )
    by_index = {row["slide_index"]: row for row in result["slides"]}
    assert by_index[2]["revision_reasons"] == ["information_value"]
    assert "몇 분에서 며칠" in by_index[2]["revision_feedback"]
    assert by_index[3]["revision_reasons"] == ["fact_preservation"]
    assert "1,000개" in by_index[3]["revision_feedback"]
    assert result["needs_revision"] == [2, 3]
    assert result["max_revisions_per_slide"] == 2

    saved = json.loads((directory / COPY_REVIEW_FILE).read_text(encoding="utf-8"))
    assert set(saved["slides"]) == {"2", "3"}

    passed = _ingest(deps, project_id, _prepare(deps, project_id, "2"), [_review(2)])
    row = passed["slides"][0]
    assert row["needs_revision"] is False
    assert "revision_feedback" not in row
    assert passed["deck"]["needs_revision"] == [3]


def test_heavy_slide_needs_revision_from_cognitive_load_alone(deck) -> None:
    deps, project_id, directory = deck
    deps.project_service.save_design_spec_slide(directory, 1, _slide("가" * 200))
    result = _ingest(deps, project_id, _prepare(deps, project_id, "2"), [_review(2)])
    assert result["slides"][0]["revision_reasons"] == ["cognitive_load"]
    assert "regenerate at score >= 4" in result["slides"][0]["revision_feedback"]


def test_saved_review_becomes_stale_when_slide_changes(deck) -> None:
    deps, project_id, directory = deck
    _ingest(deps, project_id, _prepare(deps, project_id), [_review(2), _review(3)])
    deps.project_service.save_design_spec_slide(directory, 2, _slide("바뀐 화면"))
    previous = _prepare(deps, project_id)["previous_reviews"]
    stale = {row["slide_index"]: row["stale"] for row in previous["slides"]}
    assert stale == {2: False, 3: True}
    assert previous["stale"] == [3]


# --- 재생성 피드백 입력 ---


def test_prepare_design_slide_includes_revision_feedback(deck) -> None:
    deps, project_id, _ = deck
    task = json.loads(
        handle_prepare_design_slide(
            deps,
            project_id=project_id,
            slide_index=2,
            outline_json="",
            total_slides=4,
            color_theme="dark",
            revision_feedback="- information_value: 3/5 FEEDBACK_MARKER",
        )
    )
    assert "<revision_feedback>" in task["user_prompt"]
    assert "FEEDBACK_MARKER" in task["user_prompt"]
    plain = json.loads(
        handle_prepare_design_slide(
            deps,
            project_id=project_id,
            slide_index=2,
            outline_json="",
            total_slides=4,
            color_theme="dark",
        )
    )
    assert "<revision_feedback>" not in plain["user_prompt"]


def test_prepare_slide_edit_includes_revision_feedback_and_limits_size(deck) -> None:
    deps, project_id, _ = deck
    kwargs: dict[str, Any] = dict(
        project_id=project_id,
        action="add",
        slide_index=-1,
        title="추가",
        content_summary="빌드 12분→3분",
        component_hint="custom",
        slide_type="content",
        speaker_notes="",
        color_theme="dark",
    )
    task = json.loads(
        handle_prepare_slide_edit(deps, revision_feedback="EDIT_MARKER", **kwargs)
    )
    assert "EDIT_MARKER" in task["user_prompt"]
    with pytest.raises(ValueError, match="revision_feedback"):
        handle_prepare_slide_edit(
            deps,
            revision_feedback="x" * (COPY_REVISION_FEEDBACK_MAX_CHARS + 1),
            **kwargs,
        )


# --- 스킬 계약 ---


def test_copy_review_skill_drives_bounded_regeneration_and_reporting() -> None:
    skill = (_REPO_ROOT / "skills" / "ppt-copy-review" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    design = (_REPO_ROOT / "skills" / "ppt-design" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    modify = (_REPO_ROOT / "skills" / "ppt-modify" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "revision_feedback" in skill
    assert "max_revisions_per_slide" in skill
    assert "내용 축소, 슬라이드 분할, 현재 상태 유지" in skill
    assert "보고 전용" in skill
    assert "기존·임포트 덱의 단독 평가는 재생성하지 않고" in skill
    assert "ppt-copy-review" in design
    assert "최대 2회" in design
    assert "ppt-copy-review" in modify
