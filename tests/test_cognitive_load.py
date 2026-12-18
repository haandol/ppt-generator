"""화면 인지부하 점수(ADR design/0020 축 1) 계산 계약."""

from __future__ import annotations

from dataclasses import replace

import pytest

from ppt_generator.interfaces.schemas import (
    PptxImage,
    PptxParagraph,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
    PptxTextRun,
)
from ppt_generator.interfaces.spec_utils.cognitive_load import (
    compute_cognitive_load,
    reading_units,
    revision_threshold_for,
    score_for_index,
    summarize_deck_load,
)


def _textbox(text: str) -> PptxTextBox:
    return PptxTextBox(
        left_px=64,
        top_px=64,
        width_px=600,
        height_px=80,
        paragraphs=[PptxParagraph(runs=[PptxTextRun(text=text)])],
    )


def _node(text: str = "", component_id: str | None = None) -> PptxShape:
    return PptxShape(
        left_px=100,
        top_px=200,
        width_px=200,
        height_px=100,
        fill_color="#223344",
        text=text or None,
        component_id=component_id,
    )


def _line(**kwargs) -> PptxShape:
    return PptxShape(
        left_px=300, top_px=250, width_px=80, height_px=0, shape_type="line", **kwargs
    )


def _spec(**kwargs) -> PptxSlideSpec:
    return PptxSlideSpec(**kwargs)


def test_same_spec_always_gives_same_result() -> None:
    spec = _spec(textboxes=[_textbox("빌드 12분 → 3분")], shapes=[_node("빌드")])
    assert compute_cognitive_load(spec) == compute_cognitive_load(spec)
    assert (
        compute_cognitive_load(spec).to_dict() == compute_cognitive_load(spec).to_dict()
    )


@pytest.mark.parametrize(
    ("text", "units"),
    [("가나다", 3), ("AB12", 2), ("漢字", 2), ("a b\nc", 1.5), ("빌드 12분", 4)],
)
def test_reading_units(text: str, units: float) -> None:
    assert reading_units(text) == units


def test_text_term_grows_convexly() -> None:
    single = compute_cognitive_load(_spec(textboxes=[_textbox("가" * 30)]))
    double = compute_cognitive_load(_spec(textboxes=[_textbox("가" * 60)]))
    assert single.text == 1.0
    assert double.text == round(2**1.5, 2)
    assert double.reading_units == 2 * single.reading_units


def test_images_nodes_and_connectors_add_fixed_weights() -> None:
    base = compute_cognitive_load(_spec()).index
    image = PptxImage(left_px=0, top_px=0, width_px=100, height_px=100)
    with_image = compute_cognitive_load(_spec(images=[image]))
    with_node = compute_cognitive_load(_spec(shapes=[_node(component_id="a.node")]))
    with_arrow = compute_cognitive_load(_spec(shapes=[_line(end_arrow=True)]))
    with_linked_line = compute_cognitive_load(_spec(shapes=[_line(component_id="a.l")]))
    assert with_image.index - base == 1.0
    assert with_node.index - base == 0.25
    assert with_arrow.index - base == 0.1
    assert with_linked_line.connector_count == 1


def test_decoration_lines_and_notes_do_not_add_load() -> None:
    plain = _spec(textboxes=[_textbox("핵심 메시지")])
    decorated = replace(
        plain,
        shapes=[
            _node(),  # 텍스트·링크 없는 배경
            replace(_node(component_id="deco"), height_px=6),  # 얇은 장식 도형
            _line(),  # 화살촉·링크 없는 구분선
        ],
        speaker_notes="발표자 노트는 화면에 보이지 않는다 " * 20,
    )
    assert compute_cognitive_load(decorated) == compute_cognitive_load(plain)


def test_text_inside_nodes_counts_as_text_and_node() -> None:
    load = compute_cognitive_load(_spec(shapes=[_node("가" * 30)]))
    assert load.text == 1.0
    assert load.node_count == 1
    assert load.index == 1.25


@pytest.mark.parametrize(
    ("index", "score"),
    [
        (0.0, 1),
        (3.0, 1),
        (3.01, 2),
        (6.0, 2),
        (6.01, 3),
        (10.0, 3),
        (10.01, 4),
        (16.0, 4),
        (16.01, 5),
    ],
)
def test_score_bounds_are_inclusive(index: float, score: int) -> None:
    assert score_for_index(index) == score


def test_revision_threshold_depends_on_slide_type() -> None:
    assert revision_threshold_for("content") == 4
    assert revision_threshold_for(None) == 4
    assert revision_threshold_for("title") == 3
    assert revision_threshold_for("closing") == 3
    heavy_title = _spec(slide_type="title", textboxes=[_textbox("가" * 100)])
    load = compute_cognitive_load(heavy_title)
    assert load.score == 3
    assert load.exceeds_threshold
    assert not compute_cognitive_load(
        replace(heavy_title, slide_type="content")
    ).exceeds_threshold


def test_deck_summary_reports_each_slide_and_max() -> None:
    light = _spec(textboxes=[_textbox("짧은 메시지")])
    heavy = _spec(textboxes=[_textbox("가" * 200)])
    summary = summarize_deck_load([light, heavy])
    assert [row["slide_index"] for row in summary["slides"]] == [1, 2]
    assert summary["max_score"] == 5
    assert summary["over_threshold"] == [2]
