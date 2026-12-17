"""python-pptx 텍스트 포매팅 공통 유틸리티.

textbox와 shape에서 공통으로 사용하는 run/paragraph 포매팅 로직을 제공한다.
"""

from __future__ import annotations

import re

from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from ppt_generator.interfaces.constants import (
    PPTX_BULLET_CHAR_L0,
    PPTX_BULLET_INDENT_EMU_L0,
    PPTX_BULLET_INDENT_EMU_L1,
    PPTX_BULLET_MARGIN_EMU_L0,
    PPTX_BULLET_MARGIN_EMU_L1,
    PPTX_FONT_NAME,
    PPTX_MONOSPACE_FONT_NAME,
    PX_TO_EMU,
)
from ppt_generator.interfaces.schemas import PptxParagraph, PptxTextRun
from ppt_generator.interfaces.text_measurement import (
    scaled_line_spacing_pt,
    uses_inherited_tab_stops,
)

_ALIGN_MAP = {
    "center": PP_ALIGN.CENTER,
    "right": PP_ALIGN.RIGHT,
    "left": PP_ALIGN.LEFT,
}

_ANCHOR_MAP = {"top": "t", "middle": "ctr", "bottom": "b"}


def parse_color(color_str: str) -> RGBColor | None:
    """CSS 색상 문자열을 python-pptx RGBColor로 변환."""
    if not color_str:
        return None
    # #RRGGBB or #RGB
    hex_match = re.match(r"#([0-9a-fA-F]{6})", color_str)
    if hex_match:
        hex_val = hex_match.group(1)
        return RGBColor(
            int(hex_val[0:2], 16), int(hex_val[2:4], 16), int(hex_val[4:6], 16)
        )
    short_hex = re.match(r"#([0-9a-fA-F]{3})(?:\s|;|$)", color_str)
    if short_hex:
        h = short_hex.group(1)
        return RGBColor(int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
    # rgb(r, g, b)
    rgb_match = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", color_str)
    if rgb_match:
        return RGBColor(
            int(rgb_match.group(1)), int(rgb_match.group(2)), int(rgb_match.group(3))
        )
    return None


def format_run(run_obj, run_spec: PptxTextRun, font_scale: float = 1.0) -> None:
    """run에 폰트/색상/볼드/이탤릭을 적용한다.

    font_scale 이 1.0 미만이면 shrink_text autofit 으로 폰트를 비례 축소한다
    (HTML 렌더러의 paragraph_to_html(font_scale=...) 과 동일한 동작).
    """
    run_obj.text = run_spec.text
    if run_spec.font_family == "monospace":
        run_obj.font.name = PPTX_MONOSPACE_FONT_NAME
    elif run_spec.font_name:
        # import 로 보존한 원본 폰트명을 그대로 사용 (PPTX 라운드트립 충실도).
        run_obj.font.name = run_spec.font_name
    else:
        run_obj.font.name = PPTX_FONT_NAME
    if run_spec.font_size_pt:
        run_obj.font.size = Pt(run_spec.font_size_pt * font_scale)
    run_obj.font.bold = run_spec.bold
    run_obj.font.italic = run_spec.italic
    if run_spec.color:
        rgb = parse_color(run_spec.color)
        if rgb:
            run_obj.font.color.rgb = rgb
    if run_spec.href:
        run_obj.hyperlink.address = run_spec.href


def apply_bullet(paragraph, paragraph_spec: PptxParagraph) -> None:
    """paragraph에 불릿 마커와 들여쓰기를 XML로 설정."""
    pPr = paragraph._p.get_or_add_pPr()
    level = paragraph_spec.bullet_level

    if level == 0:
        margin = PPTX_BULLET_MARGIN_EMU_L0
        indent = PPTX_BULLET_INDENT_EMU_L0
    else:
        margin = PPTX_BULLET_MARGIN_EMU_L1
        indent = PPTX_BULLET_INDENT_EMU_L1
    if paragraph_spec.margin_left_px is not None:
        margin = int(paragraph_spec.margin_left_px * PX_TO_EMU)
    if paragraph_spec.indent_px is not None:
        indent = int(paragraph_spec.indent_px * PX_TO_EMU)

    pPr.set("marL", str(margin))
    pPr.set("indent", str(indent))

    buNone = pPr.find(qn("a:buNone"))
    if buNone is not None:
        pPr.remove(buNone)

    buChar = pPr.find(qn("a:buChar"))
    if buChar is None:
        buChar = pPr.makeelement(qn("a:buChar"), {})
        pPr.append(buChar)
    buChar.set("char", PPTX_BULLET_CHAR_L0)


def format_paragraphs(
    text_frame,
    paragraphs: list[PptxParagraph],
    font_scale: float = 1.0,
) -> None:
    """paragraph 반복 + run 포매팅 + 불릿/정렬 적용.

    font_scale 이 1.0 미만이면 모든 run 의 폰트를 비례 축소한다 (shrink_text autofit).
    """
    for p_idx, para_spec in enumerate(paragraphs):
        if p_idx == 0:
            para = text_frame.paragraphs[0]
        else:
            para = text_frame.add_paragraph()

        for run_spec in para_spec.runs:
            if not run_spec.text:
                continue
            run = para.add_run()
            format_run(run, run_spec, font_scale=font_scale)

        if para_spec.bullet_level >= 0:
            apply_bullet(para, para_spec)

        if para_spec.alignment and para_spec.alignment in _ALIGN_MAP:
            para.alignment = _ALIGN_MAP[para_spec.alignment]
        if para_spec.space_before_pt is not None:
            para.space_before = Pt(para_spec.space_before_pt)
        if para_spec.space_after_pt is not None:
            para.space_after = Pt(para_spec.space_after_pt)
        if para_spec.default_tab_size_px is not None:
            p_pr = para._p.get_or_add_pPr()
            p_pr.set(
                "defTabSz",
                str(int(para_spec.default_tab_size_px * PX_TO_EMU)),
            )


def apply_line_spacing(
    text_frame,
    line_spacing_pt: float,
    paragraphs: list[PptxParagraph] | None = None,
    font_scale: float = 1.0,
) -> None:
    """줄간격을 적용한다.

    paragraph 스펙이 제공되면, 해당 paragraph 내 최대 font_size_pt보다
    line_spacing_pt가 작은 경우 해당 paragraph에는 줄간격을 적용하지 않는다.
    (PPTX line_spacing은 절대값이므로 폰트보다 작으면 텍스트가 겹침)

    font_scale 이 1.0 미만이면 shrink_text autofit 이 폰트를 축소한 상태이므로,
    겹침 가드도 축소된 폰트(font × font_scale) 기준으로 비교한다. line_spacing_pt
    인자는 이미 축소된 값을 받는다.
    """
    tf_paras = list(text_frame.paragraphs)
    for i, para in enumerate(tf_paras):
        if paragraphs and i < len(paragraphs):
            max_font = max(
                (r.font_size_pt for r in paragraphs[i].runs if r.font_size_pt),
                default=0,
            )
            if max_font and line_spacing_pt < max_font * font_scale * 1.2:
                continue
        para.line_spacing = Pt(line_spacing_pt)


def apply_default_line_spacing(
    text_frame,
    paragraphs: list[PptxParagraph],
    font_scale: float = 1.0,
) -> None:
    """PowerPoint 기본 단일 행간을 문단별 실제 폰트 크기(1.0배)로 고정한다."""
    for para, para_spec in zip(
        text_frame.paragraphs,
        paragraphs,
        strict=False,
    ):
        max_font = max(
            (run.font_size_pt for run in para_spec.runs if run.font_size_pt),
            default=0,
        )
        if max_font:
            para.line_spacing = Pt(max_font * font_scale)


def apply_spec_line_spacing(
    text_frame,
    paragraphs: list[PptxParagraph],
    line_spacing_pt: float | None,
    *,
    line_spacing_is_default: bool,
    font_scale: float = 1.0,
) -> None:
    """spec 줄간격 정책을 텍스트 프레임에 적용한다 (textbox·shape 공통).

    기본 단일 행간은 상속 탭 stop 을 쓰지 않을 때만 문단별 폰트 크기로 고정한다.
    명시 줄간격은 shrink 로 폰트를 축소한 비율만큼 함께 축소해야 소비 높이가 실제로
    줄어 오버플로가 해소된다 (HTML 렌더러와 공유 헬퍼).
    """
    if line_spacing_is_default:
        if not uses_inherited_tab_stops(paragraphs):
            apply_default_line_spacing(text_frame, paragraphs, font_scale=font_scale)
        return
    effective_line_spacing = scaled_line_spacing_pt(line_spacing_pt, font_scale)
    if effective_line_spacing:
        apply_line_spacing(
            text_frame, effective_line_spacing, paragraphs, font_scale=font_scale
        )


def set_text_frame_margins(
    text_frame,
    *,
    left_px: float | None = None,
    right_px: float | None = None,
    top_px: float | None = None,
    bottom_px: float | None = None,
    default_lr_emu: int = 0,
    default_tb_emu: int = 0,
) -> None:
    """텍스트 프레임 내부 여백을 px 값(없으면 EMU 기본값)으로 설정한다."""

    def margin(value_px: float | None, default_emu: int) -> Emu:
        if value_px is None:
            return Emu(default_emu)
        return Emu(int(value_px * PX_TO_EMU))

    text_frame.margin_left = margin(left_px, default_lr_emu)
    text_frame.margin_right = margin(right_px, default_lr_emu)
    text_frame.margin_top = margin(top_px, default_tb_emu)
    text_frame.margin_bottom = margin(bottom_px, default_tb_emu)


def apply_vertical_alignment(text_frame, alignment: str) -> None:
    """수직 정렬을 적용한다."""
    if alignment not in _ANCHOR_MAP:
        return
    bodyPr = text_frame._txBody.find(qn("a:bodyPr"))
    if bodyPr is not None:
        bodyPr.set("anchor", _ANCHOR_MAP[alignment])
