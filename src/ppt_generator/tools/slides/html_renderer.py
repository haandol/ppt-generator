"""PptxSlideSpec -> HTML 변환 렌더러.

PptxSlideSpec 요소를 position:absolute HTML div로 결정론적 변환한다.
텍스트 렌더링은 text_renderer, 도형 렌더링은 shape_renderer 모듈에서 처리한다.
"""

from __future__ import annotations

from ppt_generator.interfaces.animation import (
    animation_steps,
    safe_animation,
    safe_transition,
)
from ppt_generator.interfaces.schemas import (
    PptxImage,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
)
from ppt_generator.interfaces.text_measurement import (
    estimate_text_width_px,
    resolve_html_line_spacing_pt,
)
from ppt_generator.tools.slides.html_safety import (
    absolute_box_css,
    css_number,
    css_url,
    escape_attr,
    safe_base64_data,
    safe_color,
    safe_image_src,
    safe_number,
)
from ppt_generator.tools.slides.shape_renderer import shape_to_html
from ppt_generator.tools.slides.text_renderer import (
    escape_html,
    paragraph_nowrap,
    paragraph_to_html,
    run_to_html,
    scaled_line_height_pt,
    shrink_font_scale_or_default,
    vertical_alignment_css,
    with_resolved_spacing,
)

__all__ = [
    "escape_html",
    "run_to_html",
    "paragraph_to_html",
    "textbox_to_html",
    "image_to_html",
    "shape_to_html",
    "spec_to_html_section",
    "slide_build_attrs",
]


_BULLET_LIST_OPEN = '<ul style="list-style:disc;padding-left:0;margin:0">'


def _textbox_font_scale(
    tb: PptxTextBox,
    width: float,
    height: float,
    *,
    line_spacing: float,
    padding: tuple[float, float, float, float],
) -> float:
    """텍스트박스 autofit 정책에 따른 폰트 배율 (PPTX 빌더와 동일 정책).

    autofit_font_scale(normAutofit 의 저장된 스케일)이 있으면 그대로 적용한다.
    autofit="none"(noAutofit) / "resize"(spAutoFit) 는 축소 없이 원본 크기 유지.
    shrink 는 텍스트가 박스 높이를 넘을 때 폰트를 비례 축소해 헤더/푸터가 넘쳐
    이웃과 겹치거나 잘리는 것을 막는다. 박스에 들어가면 1.0.
    """
    if tb.autofit_font_scale is not None:
        return tb.autofit_font_scale
    if tb.autofit != "shrink":
        return 1.0
    return shrink_font_scale_or_default(
        tb.paragraphs,
        width,
        height,
        line_spacing_pt=line_spacing,
        padding=padding,
    )


def _force_single_line(tb: PptxTextBox, usable_w: float, font_scale: float) -> bool:
    """autofit="none" 단일 문단이 박스 폭을 근소하게(≤1.25배) 넘으면 한 줄로 강제한다.

    원본이 한 줄로 넘치도록 의도한 케이스(예: 타이틀 "AWS HealthImaging")를 PPT 처럼
    한 줄로 렌더하기 위함이다. 폭을 크게 초과하는 텍스트(원본도 여러 줄로 wrap)는
    nowrap 하지 않는다.
    주의: spAutoFit(autofit="resize")은 "박스 높이가 텍스트에 맞춰 늘어남"을 뜻할 뿐
    "한 줄 강제"가 아니다(wrap="square"면 정상 줄바꿈). resize 를 nowrap 으로 처리하면
    본문·제목이 한 줄로 밀려 넘친다 → 여기서 제외한다.
    """
    if (
        tb.autofit != "none"
        or len(tb.paragraphs) != 1
        or any("\n" in r.text for r in tb.paragraphs[0].runs)
    ):
        return False
    try:
        est_w = sum(
            estimate_text_width_px(
                r.text,
                (r.font_size_pt or 16) * font_scale,
                r.font_family == "monospace",
            )
            for r in tb.paragraphs[0].runs
            if r.text
        )
        return est_w <= usable_w * 1.25
    except (TypeError, ValueError, OverflowError):
        return False


def textbox_to_html(tb: PptxTextBox) -> str:
    """PptxTextBox -> position:absolute <div> 변환."""
    width = safe_number(tb.width_px)
    height = safe_number(tb.height_px)
    padding = (
        safe_number(tb.padding_left_px),
        safe_number(tb.padding_right_px),
        safe_number(tb.padding_top_px),
        safe_number(tb.padding_bottom_px),
    )
    pl, pr, pt_, pb = padding
    style = (
        absolute_box_css(safe_number(tb.left_px), safe_number(tb.top_px), width, height)
        + f"padding:{css_number(pt_)}px {css_number(pr)}px "
        f"{css_number(pb)}px {css_number(pl)}px;box-sizing:border-box;"
        f"overflow:visible;"
    )
    line_spacing = safe_number(
        resolve_html_line_spacing_pt(
            tb.line_spacing_pt,
            line_spacing_is_default=tb.line_spacing_is_default,
            paragraphs=tb.paragraphs,
        )
    )
    usable_w = width - pl - pr
    font_scale = _textbox_font_scale(
        tb, width, height, line_spacing=line_spacing, padding=padding
    )

    # line-height 는 컨테이너 div 뿐 아니라 각 <p>/<li> 에도 직접 적용해야 한다.
    # 전역 CSS 의 `p{line-height:1.5}` 가 컨테이너 상속을 덮어써서, div 에만 걸면
    # 실제 문단은 1.5 로 렌더돼 줄이 벌어지고 박스를 넘친다 (import/0003).
    para_line_height_pt = scaled_line_height_pt(line_spacing, font_scale)
    if para_line_height_pt is not None:
        style += f"line-height:{css_number(para_line_height_pt)}pt;"
    style += vertical_alignment_css(tb.vertical_alignment)

    inner_parts: list[str] = []
    render_paragraphs = with_resolved_spacing(tb.paragraphs)
    if any(p.bullet_level >= 0 for p in tb.paragraphs):
        # 연속된 불릿 문단을 하나의 <ul> 로 묶는다.
        bullet_items: list[str] = []
        for para in render_paragraphs:
            html = paragraph_to_html(
                para,
                font_scale=font_scale,
                line_height_pt=para_line_height_pt,
            )
            if para.bullet_level >= 0:
                bullet_items.append(html)
                continue
            if bullet_items:
                inner_parts.append(f"{_BULLET_LIST_OPEN}{''.join(bullet_items)}</ul>")
                bullet_items = []
            inner_parts.append(html)
        if bullet_items:
            inner_parts.append(f"{_BULLET_LIST_OPEN}{''.join(bullet_items)}</ul>")
    else:
        force_nowrap = _force_single_line(tb, usable_w, font_scale)
        for para in render_paragraphs:
            inner_parts.append(
                paragraph_to_html(
                    para,
                    nowrap=paragraph_nowrap(para, usable_w, force=force_nowrap),
                    font_scale=font_scale,
                    line_height_pt=para_line_height_pt,
                )
            )

    return f'<div style="{style}">{"".join(inner_parts)}</div>'


# SVG 이미지 아이콘 (산/태양 형태)
_IMAGE_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 24 24" '
    'fill="none" stroke="rgba(128,128,128,0.6)" stroke-width="1.5" stroke-linecap="round" '
    'stroke-linejoin="round">'
    '<rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>'
    '<circle cx="8.5" cy="8.5" r="1.5"/>'
    '<polyline points="21 15 16 10 5 21"/>'
    "</svg>"
)


def image_to_html(image: PptxImage, *, image_src: str | None = None) -> str:
    """PptxImage -> position:absolute <div> 변환."""
    radius = safe_number(image.corner_radius_px)
    radius_css = f"border-radius:{css_number(radius)}px;" if radius > 0 else ""
    pos_style = (
        absolute_box_css(
            safe_number(image.left_px),
            safe_number(image.top_px),
            safe_number(image.width_px),
            safe_number(image.height_px),
        )
        + radius_css
    )
    safe_src = safe_image_src(image_src) if image_src else None
    if safe_src:
        style = pos_style + "overflow:hidden;"
        # 원형/둥근 클리핑(radius>0)은 프레임을 채워야 크롭이 자연스럽다(PPT 그림 채우기).
        # 일반 이미지는 왜곡 방지를 위해 contain 유지.
        object_fit = "cover" if radius > 0 else "contain"
        return (
            f'<div style="{style}">'
            f'<img src="{escape_attr(safe_src)}" '
            f'style="width:100%;height:100%;object-fit:{object_fit};{radius_css}" alt="image" />'
            "</div>"
        )
    style = (
        pos_style + "background:rgba(128,128,128,0.15);"
        "border:1px dashed rgba(128,128,128,0.4);"
        "display:flex;flex-direction:column;align-items:center;justify-content:center;"
        "box-sizing:border-box;overflow:hidden;"
    )
    return (
        f'<div style="{style}">'
        f"{_IMAGE_ICON_SVG}"
        '<span style="font-size:9pt;color:rgba(128,128,128,0.6);margin-top:4px">IMAGE</span>'
        "</div>"
    )


def _with_animation(html: str, element: PptxTextBox | PptxShape | PptxImage) -> str:
    """애니메이션 요소를 데이터 속성 래퍼로 감싼다 (slides/0004).

    래퍼는 캔버스 전체를 덮는 투명 레이어라 내부 요소 좌표가 그대로 유지된다.
    정지 상태에서는 아무 스타일도 바꾸지 않으므로 단독 HTML·캡처는 최종 상태다.
    """
    animation = safe_animation(element.animation)
    if animation is None:
        return html
    left = min(element.left_px, element.left_px + element.width_px)
    top = min(element.top_px, element.top_px + element.height_px)
    box = ",".join(
        css_number(safe_number(value))
        for value in (left, top, abs(element.width_px), abs(element.height_px))
    )
    direction = (
        f' data-anim-direction="{animation.direction}"' if animation.direction else ""
    )
    return (
        f'<div class="ppt-anim" data-anim-effect="{animation.effect}"'
        f' data-anim-step="{animation.step}"{direction}'
        f' data-anim-duration="{animation.duration_ms}"'
        f' data-anim-delay="{animation.delay_ms}" data-anim-box="{box}">'
        f"{html}</div>"
    )


def _has_explicit_z_index(spec: PptxSlideSpec) -> bool:
    """요소 중 하나라도 명시적 렌더 순서(z_index)를 갖는지 반환한다."""
    return any(
        element.z_index is not None
        for elements in (spec.shapes, spec.images, spec.textboxes)
        for element in elements
    )


def slide_build_attrs(spec: PptxSlideSpec) -> str:
    """컨테이너가 쓰는 슬라이드별 클릭 수·전환 데이터 속성."""
    attrs = f' data-steps="{len(animation_steps(spec))}"'
    transition = safe_transition(spec.transition)
    if transition is not None:
        attrs += (
            f' data-transition="{transition.effect}"'
            f' data-transition-duration="{transition.duration_ms}"'
        )
        if transition.direction:
            attrs += f' data-transition-direction="{transition.direction}"'
    return attrs


def _background_image_css(spec: PptxSlideSpec, bg_image_base64: str | None) -> str:
    """슬라이드 배경 이미지 CSS. 명시 배경(src)이 기본 배경(base64)보다 우선한다."""
    bg_url: str | None = None
    if spec.background_image_src:
        safe_bg_src = safe_image_src(spec.background_image_src)
        if safe_bg_src:
            bg_url = css_url(safe_bg_src)
    elif bg_image_base64 and (safe_bg_data := safe_base64_data(bg_image_base64)):
        bg_url = f"url(data:image/png;base64,{safe_bg_data})"
    if bg_url is None:
        return ""
    return (
        f"background-image:{bg_url};background-size:cover;background-position:center;"
    )


def spec_to_html_section(
    slide_index: int,
    spec: PptxSlideSpec,
    *,
    bg_image_base64: str | None = None,
    image_srcs: list[str] | None = None,
) -> str:
    """PptxSlideSpec 하나를 <section> HTML로 결정론적 변환."""
    bg = safe_color(spec.background_color, "#1a1a2e")
    notes_attr = ""
    if spec.speaker_notes:
        escaped_notes = escape_attr(spec.speaker_notes)
        notes_attr = f' data-speaker-notes="{escaped_notes}"'

    bg_image_css = _background_image_css(spec, bg_image_base64)
    srcs = image_srcs or []

    parts: list[str] = []
    safe_slide_index = css_number(slide_index)
    parts.append(
        f'<section id="slide-{safe_slide_index}"{notes_attr}'
        f"{slide_build_attrs(spec)}>"
        f'<div style="position:absolute;top:0;left:0;right:0;bottom:0;'
        f'background-color:{bg};{bg_image_css}overflow:hidden;">'
    )

    # 기본 순서는 shapes → images → textboxes 이고, z_index 가 하나라도 있으면
    # 모든 요소를 z_index 순으로 안정 정렬한다 (PPTX 빌더와 같은 규칙).
    render_items: list[tuple[float, str]] = []
    for shape in spec.shapes:
        render_items.append(
            (safe_number(shape.z_index), _with_animation(shape_to_html(shape), shape))
        )
    for i, image in enumerate(spec.images):
        src = srcs[i] if i < len(srcs) else None
        render_items.append(
            (
                safe_number(image.z_index),
                _with_animation(image_to_html(image, image_src=src), image),
            )
        )
    for tb in spec.textboxes:
        render_items.append(
            (safe_number(tb.z_index), _with_animation(textbox_to_html(tb), tb))
        )
    if _has_explicit_z_index(spec):
        render_items.sort(key=lambda item: item[0])
    parts.extend(html for _, html in render_items)

    parts.append("</div></section>")
    return "\n".join(parts)
