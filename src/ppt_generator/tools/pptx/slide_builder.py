"""python-pptx 슬라이드 객체를 생성/조작하는 빌더 모듈.

도형 생성은 shape_builders 모듈, 텍스트 서식은 text_formatter 모듈로 분리.
"""

from __future__ import annotations

import logging
from io import BytesIO
from struct import unpack

from lxml.etree import SubElement
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches

from ppt_generator.interfaces.constants import (
    EXPORT_PX_TO_INCHES_X,
    EXPORT_PX_TO_INCHES_Y,
    PX_TO_EMU,
)
from ppt_generator.interfaces.schemas import (
    PptxImage,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
)
from ppt_generator.interfaces.text_measurement import (
    calculate_shrink_font_scale,
    scaled_line_spacing_pt,
    uses_inherited_tab_stops,
)
from ppt_generator.interfaces.animation import safe_animation
from ppt_generator.tools.pptx.animation_builder import (
    AnimatedShape,
    apply_slide_motion,
    shape_id,
)
from ppt_generator.tools.pptx.shape_builders import (
    add_auto_shape_from_spec,
    add_connector_from_spec,
    add_freeform_from_svg,
)
from ppt_generator.tools.pptx.text_formatter import (
    apply_default_line_spacing,
    apply_line_spacing,
    apply_vertical_alignment,
    format_paragraphs,
    parse_color,
)

logger = logging.getLogger(__name__)


class SlideBuilder:
    """python-pptx 슬라이드에 요소를 배치하는 빌더."""

    @staticmethod
    def has_explicit_z_index(spec: PptxSlideSpec) -> bool:
        """요소 중 하나라도 명시적 렌더 순서를 갖는지 반환한다."""
        return any(
            getattr(element, "z_index", None) is not None
            for elements in (spec.shapes, spec.images, spec.textboxes)
            for element in elements
        )

    @staticmethod
    def remove_placeholders(slide) -> None:
        """슬라이드에서 모든 placeholder shape을 제거한다."""
        sp_tree = slide.shapes._spTree
        for ph in list(slide.placeholders):
            sp_tree.remove(ph._element)

    @staticmethod
    def ensure_textboxes_on_top(slide) -> None:
        """spTree XML을 재정렬하여 텍스트박스가 항상 도형 위(z-order 최상위)에 오도록 보장.

        z-order: shapes(최하단) → connectors → pictures(중간) → textboxes(최상단)
        """
        sp_tree = slide.shapes._spTree
        shape_elements = []
        connector_elements = []
        picture_elements = []
        textbox_elements = []

        shape_map = {}
        for shape in slide.shapes:
            shape_map[id(shape._element)] = shape

        sp_tag = qn("p:sp")
        pic_tag = qn("p:pic")
        cxn_tag = qn("p:cxnSp")
        for child in list(sp_tree):
            if child.tag == pic_tag:
                picture_elements.append(child)
                continue
            if child.tag == cxn_tag:
                connector_elements.append(child)
                continue
            if child.tag != sp_tag:
                continue
            shape_obj = shape_map.get(id(child))
            if shape_obj is None:
                continue
            try:
                is_textbox = shape_obj.shape_type == MSO_SHAPE_TYPE.TEXT_BOX
            except Exception:
                logger.debug("shape_type 확인 실패 (id=%s)", id(child), exc_info=True)
                is_textbox = False

            if is_textbox:
                textbox_elements.append(child)
            else:
                shape_elements.append(child)

        all_sorted = (
            shape_elements + connector_elements + picture_elements + textbox_elements
        )
        for el in all_sorted:
            sp_tree.remove(el)
        for el in all_sorted:
            sp_tree.append(el)

    @staticmethod
    def set_slide_background_image(slide, image_bytes: bytes) -> None:
        """슬라이드 배경(p:bg)에 이미지를 설정한다.

        shape이 아닌 슬라이드 배경 속성(a:blipFill)으로 설정하므로
        z-order 조작이 불필요하고 shapes 컬렉션에 포함되지 않는다.
        """
        image_stream = BytesIO(image_bytes)
        image_part, rId = slide.part.get_or_add_image_part(image_stream)

        # bgPr 접근 (fill 호출 시 자동 생성)
        bg = slide.background
        _ = bg.fill

        cSld = slide._element.find(qn("p:cSld"))
        bgEl = cSld.find(qn("p:bg"))
        bgPr = bgEl.find(qn("p:bgPr"))

        # blipFill로 전환 (기존 solidFill 등 제거)
        blipFill = bgPr.get_or_change_to_blipFill()

        # blip 요소: 이미지 파트 참조
        blip = SubElement(blipFill, qn("a:blip"))
        blip.set(qn("r:embed"), rId)

        # stretch + fillRect: 전체 배경에 이미지 채움
        stretch = SubElement(blipFill, qn("a:stretch"))
        SubElement(stretch, qn("a:fillRect"))

    @staticmethod
    def set_slide_background(slide, color: str) -> None:
        """슬라이드 배경색을 설정한다."""
        rgb = parse_color(color)
        if rgb is None:
            return
        background = slide.background
        fill = background.fill
        fill.solid()
        fill.fore_color.rgb = rgb

    @staticmethod
    def set_speaker_notes(slide, notes: str) -> None:
        """슬라이드에 발표자 노트를 설정한다."""
        if not notes:
            return
        notes_slide = slide.notes_slide
        tf = notes_slide.notes_text_frame
        tf.text = notes

    def build_slide_from_spec(self, slide, spec: PptxSlideSpec) -> None:
        """PptxSlideSpec을 python-pptx 슬라이드 요소로 배치."""
        has_z_index = self.has_explicit_z_index(spec)
        items: list[tuple[int, str, object]] = []
        for s in spec.shapes:
            items.append((s.z_index or 0, "shape", s))
        for img in spec.images:
            items.append((img.z_index or 0, "image", img))
        for tb in spec.textboxes:
            items.append((tb.z_index or 0, "textbox", tb))
        if has_z_index:
            items.sort(key=lambda x: x[0])

        sp_tree = slide.shapes._spTree
        animated: list[AnimatedShape] = []
        for _, kind, obj in items:
            before = {shape_id(child) for child in sp_tree}
            if kind == "shape":
                self._add_shape_from_spec(slide, obj)
            elif kind == "image":
                self._add_image_from_spec(slide, obj)
            else:
                self._add_textbox_from_spec(slide, obj)
            animation = safe_animation(getattr(obj, "animation", None))
            if animation is None:
                continue
            for child in sp_tree:
                spid = shape_id(child)
                if spid is None or spid in before:
                    continue
                animated.append(
                    AnimatedShape(
                        spid=spid,
                        animation=animation,
                        is_sp=child.tag == qn("p:sp"),
                        is_textbox=kind == "textbox",
                    )
                )
        apply_slide_motion(slide, animated, spec.transition)

    def _add_image_from_spec(self, slide, image_spec: PptxImage) -> None:
        """PptxImage spec으로 이미지를 슬라이드에 삽입 (contain 방식, 비율 보존)."""
        if not image_spec.image_bytes:
            return
        img_w, img_h = _get_image_size(image_spec.image_bytes)
        box_w = image_spec.width_px * EXPORT_PX_TO_INCHES_X
        box_h = image_spec.height_px * EXPORT_PX_TO_INCHES_Y
        if img_w > 0 and img_h > 0:
            img_ratio = img_w / img_h
            box_ratio = box_w / box_h
            if img_ratio > box_ratio:
                fit_w = box_w
                fit_h = box_w / img_ratio
            else:
                fit_h = box_h
                fit_w = box_h * img_ratio
            offset_x = (box_w - fit_w) / 2
            offset_y = (box_h - fit_h) / 2
        else:
            fit_w, fit_h = box_w, box_h
            offset_x = offset_y = 0
        left = image_spec.left_px * EXPORT_PX_TO_INCHES_X + offset_x
        top = image_spec.top_px * EXPORT_PX_TO_INCHES_Y + offset_y
        image_stream = BytesIO(image_spec.image_bytes)
        slide.shapes.add_picture(
            image_stream,
            Inches(left),
            Inches(top),
            Inches(fit_w),
            Inches(fit_h),
        )

    def _add_textbox_from_spec(self, slide, tb: PptxTextBox) -> None:
        """PptxTextBox spec으로 텍스트박스를 생성."""
        left = tb.left_px * EXPORT_PX_TO_INCHES_X
        top = tb.top_px * EXPORT_PX_TO_INCHES_Y
        width = tb.width_px * EXPORT_PX_TO_INCHES_X
        height = tb.height_px * EXPORT_PX_TO_INCHES_Y

        txbox = slide.shapes.add_textbox(
            Inches(left), Inches(top), Inches(width), Inches(height)
        )
        tf = txbox.text_frame
        tf.word_wrap = True
        tf.auto_size = (
            MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT
            if getattr(tb, "autofit", "shrink") == "resize"
            else MSO_AUTO_SIZE.NONE
        )

        if tb.padding_left_px is not None:
            tf.margin_left = Emu(int(tb.padding_left_px * PX_TO_EMU))
        else:
            tf.margin_left = Emu(0)
        if tb.padding_right_px is not None:
            tf.margin_right = Emu(int(tb.padding_right_px * PX_TO_EMU))
        else:
            tf.margin_right = Emu(0)
        if tb.padding_top_px is not None:
            tf.margin_top = Emu(int(tb.padding_top_px * PX_TO_EMU))
        else:
            tf.margin_top = Emu(0)
        if tb.padding_bottom_px is not None:
            tf.margin_bottom = Emu(int(tb.padding_bottom_px * PX_TO_EMU))
        else:
            tf.margin_bottom = Emu(0)

        # shrink_text autofit: 텍스트가 박스 높이를 넘으면 폰트를 비례 축소한다
        # (HTML 렌더러 textbox_to_html 과 동일). 헤더/푸터가 넘쳐 잘리는 것을 막는다.
        # autofit_font_scale(normAutofit 저장 스케일) 우선, 다음으로 none/resize 는
        # 원본 크기 유지 (HTML 렌더러와 동일 정책).
        explicit_scale = getattr(tb, "autofit_font_scale", None)
        if explicit_scale is not None:
            font_scale = explicit_scale
        elif getattr(tb, "autofit", "shrink") != "shrink":
            font_scale = 1.0
        else:
            font_scale = calculate_shrink_font_scale(
                tb.paragraphs,
                tb.width_px,
                tb.height_px,
                line_spacing_pt=tb.line_spacing_pt,
                padding_left_px=tb.padding_left_px or 0,
                padding_right_px=tb.padding_right_px or 0,
                padding_top_px=tb.padding_top_px or 0,
                padding_bottom_px=tb.padding_bottom_px or 0,
            )

        format_paragraphs(tf, tb.paragraphs, font_scale=font_scale)

        # shrink 로 폰트를 축소했으면 line_spacing 도 같은 비율로 축소해야
        # 소비 높이가 실제로 줄어 오버플로가 해소된다 (HTML 렌더러와 공유 헬퍼).
        effective_line_spacing = scaled_line_spacing_pt(tb.line_spacing_pt, font_scale)
        if getattr(tb, "line_spacing_is_default", False):
            if not uses_inherited_tab_stops(tb.paragraphs):
                apply_default_line_spacing(tf, tb.paragraphs, font_scale=font_scale)
        elif effective_line_spacing:
            apply_line_spacing(
                tf, effective_line_spacing, tb.paragraphs, font_scale=font_scale
            )

        if tb.vertical_alignment:
            apply_vertical_alignment(tf, tb.vertical_alignment)

    def _add_shape_from_spec(self, slide, shape_spec: PptxShape) -> None:
        """PptxShape spec으로 도형을 생성."""
        if shape_spec.shape_type == "line":
            add_connector_from_spec(slide, shape_spec)
        elif shape_spec.shape_type == "custom" and shape_spec.svg_path:
            add_freeform_from_svg(slide, shape_spec)
        else:
            add_auto_shape_from_spec(slide, shape_spec)


def _get_image_size(data: bytes) -> tuple[int, int]:
    """이미지 바이트에서 (width, height)를 빠르게 추출한다. PNG/JPEG 지원."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = unpack(">II", data[16:24])
        return int(w), int(h)
    if data[:2] in (b"\xff\xd8",):
        i = 2
        while i < len(data) - 1:
            if data[i] != 0xFF:
                break
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = unpack(">HH", data[i + 5 : i + 9])
                return int(w), int(h)
            length = unpack(">H", data[i + 2 : i + 4])[0]
            i += 2 + length
    return 0, 0
