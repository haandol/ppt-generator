"""선(a:ln) 대시·화살표 머리 XML 공통 처리.

직선/꺾인 커넥터와 자유형 도형 테두리가 같은 규칙으로 대시와 화살표를 기록한다.
"""

from __future__ import annotations

from lxml.etree import SubElement
from pptx.oxml.ns import qn

from ppt_generator.interfaces.schemas import PptxShape

# 선/화살표 전용 dash_style 매핑 (OOXML prstDash 유효값 사용)
DASH_STYLE_MAP = {
    "dash": "dash",
    "dot": "sysDot",
}


def _add_arrow_head(ln, tag: str) -> None:
    """a:ln 에 중간 크기 삼각형 화살표 머리(headEnd/tailEnd)를 추가한다."""
    end = SubElement(ln, qn(tag))
    end.set("type", "triangle")
    end.set("w", "med")
    end.set("len", "med")


def append_dash_and_arrows(ln, shape_spec: PptxShape) -> None:
    """a:ln 에 prstDash → headEnd → tailEnd 를 OOXML 자식 순서대로 추가한다."""
    dash = DASH_STYLE_MAP.get((shape_spec.dash_style or "").lower())
    if dash:
        dash_el = SubElement(ln, qn("a:prstDash"))
        dash_el.set("val", dash)
    if shape_spec.start_arrow:
        _add_arrow_head(ln, "a:headEnd")
    if shape_spec.end_arrow:
        _add_arrow_head(ln, "a:tailEnd")
