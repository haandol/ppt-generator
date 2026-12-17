"""HTML 렌더러·PPTX 빌더가 공유하는 텍스트 블록/선 스타일 헬퍼 테스트."""

from __future__ import annotations

from lxml.etree import Element
from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches

from ppt_generator.interfaces.constants import PX_TO_EMU
from ppt_generator.interfaces.schemas import PptxParagraph, PptxShape, PptxTextRun
from ppt_generator.tools.pptx.line_style import append_dash_and_arrows
from ppt_generator.tools.pptx.text_formatter import set_text_frame_margins
from ppt_generator.tools.slides import text_renderer
from ppt_generator.tools.slides.html_safety import absolute_box_css
from ppt_generator.tools.slides.shape_renderer import shape_to_html


def _para(text: str = "hello") -> PptxParagraph:
    return PptxParagraph(runs=[PptxTextRun(text=text, font_size_pt=14)])


class TestTextBlockHelpers:
    def test_vertical_alignment_css(self):
        assert "justify-content:center" in text_renderer.vertical_alignment_css(
            "middle"
        )
        assert "justify-content:flex-end" in text_renderer.vertical_alignment_css(
            "bottom"
        )
        assert text_renderer.vertical_alignment_css("top") == ""
        assert text_renderer.vertical_alignment_css(None) == ""

    def test_measurement_failure_does_not_shrink(self, monkeypatch):
        def boom(*_args, **_kwargs):
            raise ValueError("bad metrics")

        monkeypatch.setattr(text_renderer, "calculate_shrink_font_scale", boom)
        scale = text_renderer.shrink_font_scale_or_default(
            [_para()], 100, 20, line_spacing_pt=0, padding=(0, 0, 0, 0)
        )
        assert scale == 1.0

    def test_nowrap_falls_back_to_force_when_measurement_fails(self, monkeypatch):
        def boom(*_args, **_kwargs):
            raise OverflowError

        monkeypatch.setattr(text_renderer, "should_apply_nowrap_to_paragraph", boom)
        assert text_renderer.paragraph_nowrap(_para(), 100, force=True) is True
        assert text_renderer.paragraph_nowrap(_para(), 100) is False

    def test_line_height_requires_line_spacing(self):
        assert text_renderer.scaled_line_height_pt(0, 0.5) is None
        assert text_renderer.scaled_line_height_pt(20, 1.0) == 20

    def test_absolute_box_css_sanitizes_numbers(self):
        css = absolute_box_css(1, float("nan"), 3.5, 4, height_prop="min-height")
        assert css == ("position:absolute;left:1px;top:0px;width:3.5px;min-height:4px;")


class TestConnectorHtml:
    def test_straight_and_elbow_share_dash_and_arrow_markup(self):
        common = dict(
            shape_type="line",
            left_px=10,
            top_px=10,
            width_px=100,
            height_px=50,
            border_color="#ff0000",
            border_width_pt=2,
            dash_style="dot",
            start_arrow=True,
            end_arrow=True,
        )
        straight = shape_to_html(PptxShape(**common))
        elbow = shape_to_html(
            PptxShape(**common, elbow_points=[[0, 0], [0.5, 0], [0.5, 1], [1, 1]])
        )
        for html in (straight, elbow):
            assert 'stroke-dasharray="2,4"' in html
            assert 'marker-start="url(#ah-start)"' in html
            assert 'marker-end="url(#ah-end)"' in html
            assert "left:2px;top:2px;width:116px;height:66px;" in html
        assert "<line " in straight
        assert '<polyline points="8,8 58,8 58,58 108,58" fill="none"' in elbow


class TestPptxLineAndMargins:
    def test_dash_and_arrows_follow_ooxml_child_order(self):
        ln = Element(qn("a:ln"))
        append_dash_and_arrows(
            ln,
            PptxShape(
                left_px=0,
                top_px=0,
                width_px=10,
                height_px=0,
                dash_style="DASH",
                start_arrow=True,
                end_arrow=True,
            ),
        )
        assert [child.tag for child in ln] == [
            qn("a:prstDash"),
            qn("a:headEnd"),
            qn("a:tailEnd"),
        ]
        assert ln[0].get("val") == "dash"

    def test_no_dash_or_arrows_adds_nothing(self):
        ln = Element(qn("a:ln"))
        append_dash_and_arrows(
            ln, PptxShape(left_px=0, top_px=0, width_px=10, height_px=0)
        )
        assert len(ln) == 0

    def test_text_frame_margins_use_px_or_default_emu(self):
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        tf = slide.shapes.add_textbox(0, 0, Inches(1), Inches(1)).text_frame
        set_text_frame_margins(
            tf, left_px=2, top_px=None, default_lr_emu=111, default_tb_emu=222
        )
        assert tf.margin_left == Emu(2 * PX_TO_EMU)
        assert tf.margin_right == Emu(111)
        assert tf.margin_top == Emu(222)
        assert tf.margin_bottom == Emu(222)
