"""Characterization tests for spec parser/serializer symmetry and flat layout conversion."""

from __future__ import annotations

import json

from ppt_generator.interfaces.output_models.layout import (
    LayoutNodeOutput,
    _convert_flat_layout,
)
from ppt_generator.interfaces.schemas import (
    DesignSpec,
    LayoutNode,
    PptxImage,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
)
from ppt_generator.interfaces.spec_utils import (
    design_spec_to_json,
    parse_design_spec_json,
    parse_slide_spec,
    parse_slide_spec_json,
    slide_spec_to_json,
)

_RUN = {
    "text": "Hello",
    "font_size_pt": 18,
    "color": "#112233",
    "bold": True,
    "italic": True,
    "font_family": "monospace",
    "href": "https://example.com",
    "font_name": "Amazon Ember",
}
_PARAGRAPH = {
    "runs": [_RUN],
    "bullet_level": 0,
    "alignment": "center",
    "space_before_pt": 4.0,
    "space_after_pt": 6.0,
    "margin_left_px": 12.0,
    "indent_px": -6.0,
    "default_tab_size_px": 48.0,
}
_ANIMATION = {
    "effect": "fly_in",
    "step": 2,
    "direction": "left",
    "duration_ms": 600,
    "delay_ms": 100,
}

FULL_SLIDE = {
    "background_color": "#000000",
    "background_image_src": "images/bg.png",
    "textboxes": [
        {
            "left_px": 10,
            "top_px": 20,
            "width_px": 300,
            "height_px": 80,
            "paragraphs": [_PARAGRAPH],
            "line_spacing_pt": 24.0,
            "line_spacing_is_default": True,
            "vertical_alignment": "middle",
            "padding_left_px": 1.0,
            "padding_right_px": 2.0,
            "padding_top_px": 3.0,
            "padding_bottom_px": 4.0,
            "autofit": "none",
            "autofit_font_scale": 0.8,
            "z_index": 3,
            "grid_cell": "c1",
            "component_id": "sec.title",
            "animation": _ANIMATION,
        }
    ],
    "shapes": [
        {
            "left_px": 5,
            "top_px": 6,
            "width_px": 70,
            "height_px": 80,
            "shape_type": "rounded_rectangle",
            "fill_color": "#FFFFFF",
            "fill_gradient": {
                "stops": [
                    {"position": 0.0, "color": "#000000"},
                    {"position": 1.0, "color": "#FFFFFF"},
                ],
                "angle_deg": 90.0,
            },
            "border_color": "#AAAAAA",
            "border_width_pt": 1.5,
            "corner_radius_px": 8.0,
            "text": "Label",
            "text_color": "#123456",
            "text_size_pt": 14,
            "text_bold": True,
            "paragraphs": [_PARAGRAPH],
            "line_spacing_pt": 20.0,
            "line_spacing_is_default": True,
            "padding_left_px": 1.0,
            "padding_right_px": 2.0,
            "padding_top_px": 3.0,
            "padding_bottom_px": 4.0,
            "vertical_alignment": "bottom",
            "end_arrow": True,
            "start_arrow": True,
            "dash_style": "dash",
            "svg_path": "M0 0 L1 1",
            "elbow_points": [[0.0, 0.0], [0.5, 1.0]],
            "autofit_mode": "shrink_text",
            "z_index": 1,
            "grid_cell": "c2",
            "component_id": "sec.card",
            "rotation": 90.0,
            "animation": {"effect": "fade", "step": 1},
        }
    ],
    "images": [
        {
            "left_px": 1,
            "top_px": 2,
            "width_px": 3,
            "height_px": 4,
            "src": "images/a.png",
            "image_path": "/abs/a.png",
            "corner_radius_px": 5.0,
            "z_index": 0,
            "grid_cell": "c3",
            "animation": {"effect": "zoom", "step": 3},
        }
    ],
    "speaker_notes": "notes",
    "slide_type": "content",
    "grid_plan": {
        "regions": ["header", "content"],
        "content_columns": 2,
        "content_rows": 1,
        "cells": [
            {
                "id": "c1",
                "region": "content",
                "row": 1,
                "col": 2,
                "row_span": 1,
                "col_span": 1,
                "role": "r",
            }
        ],
    },
    "design_doc": {
        "topic": "t",
        "layout_summary": "s",
        "layout": [
            {
                "id": "sec",
                "kind": "section",
                "role": "",
                "description": "",
                "cell_id": "c1",
                "left_px": 0.0,
                "top_px": 0.0,
                "width_px": 10.0,
                "height_px": 10.0,
                "children": [{"id": "sec.title", "kind": "component"}],
            }
        ],
    },
    "transition": {"effect": "push", "direction": "right", "duration_ms": 500},
}


def test_full_slide_round_trip_is_stable() -> None:
    first = slide_spec_to_json(parse_slide_spec(FULL_SLIDE))
    second = slide_spec_to_json(parse_slide_spec_json(first))
    assert first == second
    data = json.loads(first)
    assert data["textboxes"][0]["paragraphs"][0]["runs"][0] == _RUN
    assert data["shapes"][0]["paragraphs"][0]["runs"][0] == _RUN
    assert data["textboxes"][0]["paragraphs"][0] == {**_PARAGRAPH, "runs": [_RUN]}
    assert data["shapes"][0]["fill_gradient"]["angle_deg"] == 90.0
    assert data["images"][0]["corner_radius_px"] == 5.0
    assert "background_image_bytes" not in data
    assert "image_bytes" not in data["images"][0]


def test_parse_defaults_for_missing_keys() -> None:
    spec = parse_slide_spec(
        {
            "textboxes": [{"paragraphs": [{"runs": [{}]}], "autofit": ""}],
            "shapes": [{"paragraphs": [{}], "vertical_alignment": None}],
            "images": [{}],
        }
    )
    assert spec.textboxes[0] == PptxTextBox(
        left_px=0,
        top_px=0,
        width_px=100,
        height_px=50,
        paragraphs=spec.textboxes[0].paragraphs,
    )
    assert spec.textboxes[0].paragraphs[0].runs[0].text == ""
    assert spec.textboxes[0].paragraphs[0].bullet_level == -1
    shape = spec.shapes[0]
    # 저장 JSON 에 autofit_mode 가 없으면 레거시 값 expand_height 로 읽는다.
    assert shape.autofit_mode == "expand_height"
    assert shape.vertical_alignment == "top"
    assert shape.shape_type == "rectangle"
    assert shape.paragraphs[0].runs == []
    assert spec.images[0] == PptxImage(left_px=0, top_px=0, width_px=0, height_px=0)
    assert spec.grid_plan is None
    assert spec.design_doc is None
    assert spec.transition is None


def test_serializer_strips_empty_optional_keys() -> None:
    spec = PptxSlideSpec(
        textboxes=[PptxTextBox(left_px=0, top_px=0, width_px=1, height_px=1)],
        shapes=[PptxShape(left_px=0, top_px=0, width_px=1, height_px=1)],
        images=[PptxImage(left_px=0, top_px=0, width_px=1, height_px=1)],
    )
    data = json.loads(slide_spec_to_json(spec))
    for key in ("textboxes", "shapes", "images"):
        for optional in ("z_index", "grid_cell", "animation"):
            assert optional not in data[key][0]
    assert set(data["images"][0]) == {
        "left_px",
        "top_px",
        "width_px",
        "height_px",
        "src",
    }
    for optional in ("transition", "grid_plan", "background_image_src"):
        assert optional not in data
    # design_doc=None 은 기존처럼 유지한다.
    assert data["design_doc"] is None


def test_design_spec_json_matches_per_slide_serialization() -> None:
    slide = parse_slide_spec(FULL_SLIDE)
    empty = PptxSlideSpec()
    text = design_spec_to_json(DesignSpec(slides=[slide, empty]))
    data = json.loads(text)
    assert data["slides"] == [
        json.loads(slide_spec_to_json(slide)),
        json.loads(slide_spec_to_json(empty)),
    ]
    assert parse_design_spec_json(text) == DesignSpec(
        slides=[parse_slide_spec(s) for s in data["slides"]]
    )


def _node(node_id: str, parent: str | None = "", kind: str = "component"):
    return LayoutNodeOutput(id=node_id, parent_id=parent, kind=kind)


def test_convert_flat_layout_builds_nested_tree_in_input_order() -> None:
    roots = _convert_flat_layout(
        [
            _node("a", kind="section"),
            _node("b", kind="section", parent=None),
            _node("a.g", parent="a", kind="group"),
            _node("a.g.x", parent="a.g"),
            _node("a.y", parent="a"),
            _node("a.g.z", parent="a.g"),
            _node("b.q", parent="b"),
        ]
    )
    assert [r.id for r in roots] == ["a", "b"]
    assert [c.id for c in roots[0].children] == ["a.g", "a.y"]
    assert [c.id for c in roots[0].children[0].children] == ["a.g.x", "a.g.z"]
    assert roots[0].children[0].children[0] == LayoutNode(id="a.g.x", kind="component")
    assert [c.id for c in roots[1].children] == ["b.q"]


def test_convert_flat_layout_tolerates_duplicates_orphans_and_cycles() -> None:
    roots = _convert_flat_layout(
        [
            LayoutNodeOutput(id="s", kind="section", role=None, cell_id="c1"),
            LayoutNodeOutput(id="s", kind="section", role="dup"),
            _node("orphan", parent="missing"),
            _node("s.x", parent="s"),
            _node("loop1", parent="loop2"),
            _node("loop2", parent="loop1"),
        ]
    )
    assert [r.id for r in roots] == ["s", "orphan"]
    assert roots[0].role == ""
    assert roots[0].cell_id == "c1"
    assert [c.id for c in roots[0].children] == ["s.x"]
