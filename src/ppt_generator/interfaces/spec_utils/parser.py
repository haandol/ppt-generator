"""PptxSlideSpec 파싱 유틸리티.

JSON dict/문자열 → PptxSlideSpec/DesignSpec 변환을 담당한다.
"""

from __future__ import annotations

import json

from ppt_generator.interfaces.animation import parse_animation, parse_transition
from ppt_generator.interfaces.schemas import (
    DesignDoc,
    DesignSpec,
    GridCell,
    GridPlan,
    LayoutNode,
    PptxGradientStop,
    PptxImage,
    PptxLinearGradient,
    PptxParagraph,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
    PptxTextRun,
)


def _parse_linear_gradient(data: dict | None) -> PptxLinearGradient | None:
    if not data:
        return None
    stops = [
        PptxGradientStop(
            position=stop.get("position", 0.0),
            color=stop.get("color", ""),
        )
        for stop in data.get("stops", [])
    ]
    return PptxLinearGradient(
        stops=stops,
        angle_deg=data.get("angle_deg", 0.0),
    )


def _parse_grid_plan(data: dict | None) -> GridPlan | None:
    if not data:
        return None
    cells = [
        GridCell(
            id=c.get("id", ""),
            region=c.get("region", "content"),
            row=c.get("row", 1),
            col=c.get("col", 1),
            row_span=c.get("row_span", 1),
            col_span=c.get("col_span", 1),
            role=c.get("role", ""),
        )
        for c in data.get("cells", [])
    ]
    return GridPlan(
        regions=list(data.get("regions", [])),
        content_columns=data.get("content_columns", 1),
        content_rows=data.get("content_rows", 1),
        cells=cells,
    )


def _parse_layout_node(data: dict) -> LayoutNode:
    return LayoutNode(
        id=data.get("id", ""),
        kind=data.get("kind", "component"),
        role=data.get("role", ""),
        description=data.get("description", ""),
        cell_id=data.get("cell_id", ""),
        left_px=data.get("left_px"),
        top_px=data.get("top_px"),
        width_px=data.get("width_px"),
        height_px=data.get("height_px"),
        children=[_parse_layout_node(c) for c in data.get("children", [])],
    )


def _parse_design_doc(data: dict | None) -> DesignDoc | None:
    if not data:
        return None
    return DesignDoc(
        topic=data.get("topic", ""),
        layout_summary=data.get("layout_summary", ""),
        layout=[_parse_layout_node(n) for n in data.get("layout", [])],
    )


def parse_slide_spec(data: dict) -> PptxSlideSpec:
    """JSON dict를 PptxSlideSpec dataclass로 변환."""
    textboxes: list[PptxTextBox] = []
    for tb in data.get("textboxes", []):
        paragraphs: list[PptxParagraph] = []
        for p in tb.get("paragraphs", []):
            runs: list[PptxTextRun] = []
            for r in p.get("runs", []):
                runs.append(
                    PptxTextRun(
                        text=r.get("text", ""),
                        font_size_pt=r.get("font_size_pt"),
                        color=r.get("color"),
                        bold=r.get("bold", False),
                        italic=r.get("italic", False),
                        font_family=r.get("font_family"),
                        href=r.get("href"),
                        font_name=r.get("font_name"),
                    )
                )
            paragraphs.append(
                PptxParagraph(
                    runs=runs,
                    bullet_level=p.get("bullet_level", -1),
                    alignment=p.get("alignment"),
                    space_before_pt=p.get("space_before_pt"),
                    space_after_pt=p.get("space_after_pt"),
                    margin_left_px=p.get("margin_left_px"),
                    indent_px=p.get("indent_px"),
                    default_tab_size_px=p.get("default_tab_size_px"),
                )
            )
        textboxes.append(
            PptxTextBox(
                left_px=tb.get("left_px", 0),
                top_px=tb.get("top_px", 0),
                width_px=tb.get("width_px", 100),
                height_px=tb.get("height_px", 50),
                paragraphs=paragraphs,
                line_spacing_pt=tb.get("line_spacing_pt"),
                line_spacing_is_default=tb.get("line_spacing_is_default", False),
                vertical_alignment=tb.get("vertical_alignment") or "top",
                autofit=tb.get("autofit") or "shrink",
                autofit_font_scale=tb.get("autofit_font_scale"),
                padding_left_px=tb.get("padding_left_px"),
                padding_right_px=tb.get("padding_right_px"),
                padding_top_px=tb.get("padding_top_px"),
                padding_bottom_px=tb.get("padding_bottom_px"),
                z_index=tb.get("z_index"),
                grid_cell=tb.get("grid_cell"),
                component_id=tb.get("component_id"),
                animation=parse_animation(tb.get("animation")),
            )
        )

    shapes: list[PptxShape] = []
    for s in data.get("shapes", []):
        shape_paragraphs: list[PptxParagraph] = []
        for p in s.get("paragraphs", []):
            s_runs: list[PptxTextRun] = []
            for r in p.get("runs", []):
                s_runs.append(
                    PptxTextRun(
                        text=r.get("text", ""),
                        font_size_pt=r.get("font_size_pt"),
                        color=r.get("color"),
                        bold=r.get("bold", False),
                        italic=r.get("italic", False),
                        font_family=r.get("font_family"),
                        href=r.get("href"),
                        font_name=r.get("font_name"),
                    )
                )
            shape_paragraphs.append(
                PptxParagraph(
                    runs=s_runs,
                    bullet_level=p.get("bullet_level", -1),
                    alignment=p.get("alignment"),
                    space_before_pt=p.get("space_before_pt"),
                    space_after_pt=p.get("space_after_pt"),
                    margin_left_px=p.get("margin_left_px"),
                    indent_px=p.get("indent_px"),
                    default_tab_size_px=p.get("default_tab_size_px"),
                )
            )
        shapes.append(
            PptxShape(
                left_px=s.get("left_px", 0),
                top_px=s.get("top_px", 0),
                width_px=s.get("width_px", 100),
                height_px=s.get("height_px", 50),
                shape_type=s.get("shape_type", "rectangle"),
                fill_color=s.get("fill_color"),
                fill_gradient=_parse_linear_gradient(s.get("fill_gradient")),
                border_color=s.get("border_color"),
                border_width_pt=s.get("border_width_pt"),
                corner_radius_px=s.get("corner_radius_px"),
                text=s.get("text"),
                text_color=s.get("text_color"),
                text_size_pt=s.get("text_size_pt"),
                text_bold=s.get("text_bold", False),
                paragraphs=shape_paragraphs,
                line_spacing_pt=s.get("line_spacing_pt"),
                line_spacing_is_default=s.get("line_spacing_is_default", False),
                padding_left_px=s.get("padding_left_px"),
                padding_right_px=s.get("padding_right_px"),
                padding_top_px=s.get("padding_top_px"),
                padding_bottom_px=s.get("padding_bottom_px"),
                vertical_alignment=s.get("vertical_alignment") or "top",
                end_arrow=s.get("end_arrow", False),
                start_arrow=s.get("start_arrow", False),
                dash_style=s.get("dash_style"),
                svg_path=s.get("svg_path"),
                elbow_points=s.get("elbow_points"),
                autofit_mode=s.get("autofit_mode", "expand_height"),
                z_index=s.get("z_index"),
                grid_cell=s.get("grid_cell"),
                component_id=s.get("component_id"),
                rotation=s.get("rotation", 0.0),
                animation=parse_animation(s.get("animation")),
            )
        )

    images: list[PptxImage] = [
        PptxImage(
            left_px=img.get("left_px", 0),
            top_px=img.get("top_px", 0),
            width_px=img.get("width_px", 0),
            height_px=img.get("height_px", 0),
            src=img.get("src", ""),
            image_path=img.get("image_path", ""),
            corner_radius_px=img.get("corner_radius_px"),
            z_index=img.get("z_index"),
            grid_cell=img.get("grid_cell"),
            animation=parse_animation(img.get("animation")),
        )
        for img in data.get("images", [])
    ]

    return PptxSlideSpec(
        background_color=data.get("background_color"),
        background_image_src=data.get("background_image_src", ""),
        textboxes=textboxes,
        shapes=shapes,
        images=images,
        speaker_notes=data.get("speaker_notes", ""),
        slide_type=data.get("slide_type", "content"),
        grid_plan=_parse_grid_plan(data.get("grid_plan")),
        design_doc=_parse_design_doc(data.get("design_doc")),
        transition=parse_transition(data.get("transition")),
    )


def parse_slide_spec_json(json_str: str) -> PptxSlideSpec:
    """JSON 문자열을 단일 PptxSlideSpec으로 역직렬화."""
    data = json.loads(json_str)
    return parse_slide_spec(data)


def parse_design_spec_json(json_str: str) -> DesignSpec:
    """JSON 문자열을 DesignSpec으로 역직렬화."""
    data = json.loads(json_str)
    slides: list[PptxSlideSpec] = []
    for slide_data in data.get("slides", []):
        slides.append(parse_slide_spec(slide_data))
    return DesignSpec(slides=slides)
