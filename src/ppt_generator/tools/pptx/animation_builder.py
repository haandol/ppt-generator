"""PPTX 슬라이드 애니메이션 타이밍·전환 XML 작성 (slides/0004).

python-pptx 에는 애니메이션 API 가 없으므로 PowerPoint 가 쓰는 `p:timing` /
`p:transition` 구조를 직접 만든다. 각 step 은 클릭 하나이며, 같은 step 의 첫
효과는 clickEffect, 나머지는 withEffect 로 같은 클릭에 재생된다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import count

from lxml import etree
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn

from ppt_generator.interfaces.animation import safe_animation, safe_transition
from ppt_generator.interfaces.schemas import PptxAnimation, PptxTransition

# effect → (presetID, presetSubtype by direction)
_DIRECTION_SUBTYPE = {"top": 1, "right": 2, "bottom": 4, "left": 8}
_PRESET_ID = {"appear": 1, "fly_in": 2, "fade": 10, "wipe": 22, "zoom": 53}
# 들어오는 쪽 → 와이프가 진행하는 방향
_WIPE_FILTER = {"left": "right", "right": "left", "top": "down", "bottom": "up"}
# 들어오는 쪽 → 시작 좌표 (슬라이드 비율 단위)
_FLY_FROM = {
    "left": ("ppt_x", "0-#ppt_w/2"),
    "right": ("ppt_x", "1+#ppt_w/2"),
    "top": ("ppt_y", "0-#ppt_h/2"),
    "bottom": ("ppt_y", "1+#ppt_h/2"),
}
# 새 슬라이드가 들어오는 쪽 → push 진행 방향
_PUSH_DIR = {"left": "r", "right": "l", "top": "d", "bottom": "u"}
_MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"


@dataclass(frozen=True)
class AnimatedShape:
    """슬라이드에 추가된 shape id 와 그 요소의 애니메이션."""

    spid: int
    animation: PptxAnimation
    is_sp: bool = True
    is_textbox: bool = False


def _target(spid: int) -> str:
    return f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'


def _behaviors(item: AnimatedShape, ids: count) -> str:
    anim = item.animation
    duration = anim.duration_ms
    target = _target(item.spid)
    visible = (
        f'<p:set><p:cBhvr><p:cTn id="{next(ids)}" dur="1" fill="hold">'
        '<p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>'
        f"{target}<p:attrNameLst><p:attrName>style.visibility</p:attrName>"
        '</p:attrNameLst></p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set>'
    )
    if anim.effect == "appear":
        return visible
    if anim.effect == "fade":
        return visible + (
            '<p:animEffect transition="in" filter="fade"><p:cBhvr>'
            f'<p:cTn id="{next(ids)}" dur="{duration}"/>{target}</p:cBhvr></p:animEffect>'
        )
    if anim.effect == "wipe":
        wipe = _WIPE_FILTER[anim.direction or "left"]
        return visible + (
            f'<p:animEffect transition="in" filter="wipe({wipe})"><p:cBhvr>'
            f'<p:cTn id="{next(ids)}" dur="{duration}"/>{target}</p:cBhvr></p:animEffect>'
        )

    def prop(name: str, start: str, end: str) -> str:
        return (
            '<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
            f'<p:cTn id="{next(ids)}" dur="{duration}" fill="hold"/>{target}'
            f"<p:attrNameLst><p:attrName>{name}</p:attrName></p:attrNameLst></p:cBhvr>"
            f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="{start}"/></p:val></p:tav>'
            f'<p:tav tm="100000"><p:val><p:strVal val="{end}"/></p:val></p:tav>'
            "</p:tavLst></p:anim>"
        )

    if anim.effect == "fly_in":
        axis, start = _FLY_FROM[anim.direction or "bottom"]
        other = "ppt_y" if axis == "ppt_x" else "ppt_x"
        return (
            visible
            + prop(axis, start, f"#{axis}")
            + prop(other, f"#{other}", f"#{other}")
        )
    # zoom
    return (
        visible
        + prop("ppt_w", "0", "#ppt_w")
        + prop("ppt_h", "0", "#ppt_h")
        + '<p:animEffect transition="in" filter="fade"><p:cBhvr>'
        f'<p:cTn id="{next(ids)}" dur="{duration}"/>{target}</p:cBhvr></p:animEffect>'
    )


def _effect_par(item: AnimatedShape, node_type: str, ids: count) -> str:
    anim = item.animation
    subtype = (
        _DIRECTION_SUBTYPE[anim.direction]
        if anim.effect in ("fly_in", "wipe") and anim.direction
        else (16 if anim.effect == "zoom" else 0)
    )
    ctn_id = next(ids)
    behaviors = _behaviors(item, ids)
    return (
        f'<p:par><p:cTn id="{ctn_id}" presetID="{_PRESET_ID[anim.effect]}" '
        f'presetClass="entr" presetSubtype="{subtype}" fill="hold" grpId="0" '
        f'nodeType="{node_type}"><p:stCondLst><p:cond delay="{anim.delay_ms}"/>'
        f"</p:stCondLst><p:childTnLst>{behaviors}</p:childTnLst></p:cTn></p:par>"
    )


def build_timing_xml(items: Sequence[AnimatedShape]) -> str | None:
    """애니메이션 shape 목록으로 `p:timing` XML 문자열을 만든다. 없으면 None."""
    valid = [item for item in items if safe_animation(item.animation) is not None]
    if not valid:
        return None
    ids = count(3)
    clicks: list[str] = []
    for step in sorted({item.animation.step for item in valid}):
        members = [item for item in valid if item.animation.step == step]
        effects = "".join(
            _effect_par(item, "clickEffect" if index == 0 else "withEffect", ids)
            for index, item in enumerate(members)
        )
        outer, inner = next(ids), next(ids)
        clicks.append(
            f'<p:par><p:cTn id="{outer}" fill="hold"><p:stCondLst>'
            '<p:cond delay="indefinite"/></p:stCondLst><p:childTnLst>'
            f'<p:par><p:cTn id="{inner}" fill="hold"><p:stCondLst>'
            '<p:cond delay="0"/></p:stCondLst>'
            f"<p:childTnLst>{effects}</p:childTnLst></p:cTn></p:par>"
            "</p:childTnLst></p:cTn></p:par>"
        )
    builds = "".join(
        f'<p:bldP spid="{spid}" grpId="0"{"" if is_textbox else ' animBg="1"'}/>'
        for spid, is_textbox in dict.fromkeys(
            (item.spid, item.is_textbox) for item in valid if item.is_sp
        )
    )
    build_list = f"<p:bldLst>{builds}</p:bldLst>" if builds else ""
    return (
        f"<p:timing {nsdecls('p')}><p:tnLst><p:par>"
        '<p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot"><p:childTnLst>'
        '<p:seq concurrent="1" nextAc="seek">'
        f'<p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>{"".join(clicks)}'
        "</p:childTnLst></p:cTn>"
        '<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl>'
        "</p:cond></p:prevCondLst>"
        '<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl>'
        "</p:cond></p:nextCondLst></p:seq></p:childTnLst></p:cTn></p:par></p:tnLst>"
        f"{build_list}</p:timing>"
    )


def _speed(duration_ms: int) -> str:
    if duration_ms <= 500:
        return "fast"
    if duration_ms <= 750:
        return "med"
    return "slow"


def build_transition_xml(transition: PptxTransition | None) -> str | None:
    """슬라이드 전환 XML. PowerPoint 2010+ 는 정확한 지속 시간(p14:dur)을 읽는다."""
    checked = safe_transition(transition)
    if checked is None:
        return None
    body = (
        "<p:fade/>"
        if checked.effect == "fade"
        else f'<p:push dir="{_PUSH_DIR[checked.direction or "left"]}"/>'
    )
    speed = _speed(checked.duration_ms)
    return (
        f'<mc:AlternateContent {nsdecls("p")} xmlns:mc="{_MC_NS}">'
        f'<mc:Choice xmlns:p14="{_P14_NS}" Requires="p14">'
        f'<p:transition spd="{speed}" p14:dur="{checked.duration_ms}">{body}</p:transition>'
        f'</mc:Choice><mc:Fallback><p:transition spd="{speed}">{body}</p:transition>'
        "</mc:Fallback></mc:AlternateContent>"
    )


def shape_id(element: etree._Element) -> int | None:
    """spTree 자식 요소의 cNvPr id."""
    c_nv_pr = element.find(".//" + qn("p:cNvPr"))
    if c_nv_pr is None:
        return None
    try:
        return int(c_nv_pr.get("id"))
    except (TypeError, ValueError):
        return None


def apply_slide_motion(
    slide,
    items: Sequence[AnimatedShape],
    transition: PptxTransition | None,
) -> None:
    """슬라이드 XML 에 전환과 타이밍을 스키마 순서(transition → timing)로 추가한다."""
    root = slide._element
    ext_lst = root.find(qn("p:extLst"))

    def insert(xml: str) -> None:
        element = parse_xml(xml)
        if ext_lst is not None:
            ext_lst.addprevious(element)
        else:
            root.append(element)

    transition_xml = build_transition_xml(transition)
    if transition_xml:
        insert(transition_xml)
    timing_xml = build_timing_xml(items)
    if timing_xml:
        insert(timing_xml)
