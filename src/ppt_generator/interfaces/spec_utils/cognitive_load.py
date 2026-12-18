"""화면 인지부하 점수 (ADR design/0020 축 1).

저장된 슬라이드 스펙의 최종 상태에서 모델 호출 없이 결정적으로 계산한다.
텍스트는 읽기 단위 합에 볼록 함수를 적용해 양이 늘수록 빠르게 무거워지고,
이미지는 장당, 다이어그램 노드·연결선은 개수당 작은 가중치로 더한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ppt_generator.interfaces.constants import (
    COGNITIVE_LOAD_CONNECTOR_WEIGHT,
    COGNITIVE_LOAD_IMAGE_WEIGHT,
    COGNITIVE_LOAD_NODE_WEIGHT,
    COGNITIVE_LOAD_OTHER_CHAR_UNIT,
    COGNITIVE_LOAD_REVISION_SCORE_CONTENT,
    COGNITIVE_LOAD_REVISION_SCORE_TITLE_CLOSING,
    COGNITIVE_LOAD_SCORE_BOUNDS,
    COGNITIVE_LOAD_TEXT_EXPONENT,
    COGNITIVE_LOAD_TEXT_UNIT_DIVISOR,
)
from ppt_generator.interfaces.schemas import (
    PptxParagraph,
    PptxShape,
    PptxSlideSpec,
)

# 한글 자모·호환 자모·음절, CJK 통합 한자(확장 A·호환 포함)는 1단위로 센다.
_FULL_UNIT_RE = re.compile(
    "[\u1100-\u11ff\u3130-\u318f\uac00-\ud7a3\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
)
_THIN_DECORATION_MAX_PX = 10.0


@dataclass(frozen=True)
class VisibleText:
    """화면에 보이는 텍스트 한 덩어리와 그 출처 요소."""

    element: str
    text: str


@dataclass(frozen=True)
class CognitiveLoad:
    """축 1 결과. index 는 L, reading_units 는 U."""

    score: int
    index: float
    reading_units: float
    text: float
    images: float
    nodes: float
    connectors: float
    image_count: int
    node_count: int
    connector_count: int
    revision_threshold: int

    @property
    def exceeds_threshold(self) -> bool:
        return self.score >= self.revision_threshold

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "index": self.index,
            "reading_units": self.reading_units,
            "contributions": {
                "text": self.text,
                "images": self.images,
                "nodes": self.nodes,
                "connectors": self.connectors,
            },
            "counts": {
                "images": self.image_count,
                "nodes": self.node_count,
                "connectors": self.connector_count,
            },
            "revision_threshold": self.revision_threshold,
            "exceeds_threshold": self.exceeds_threshold,
        }


def reading_units(text: str) -> float:
    """한글·한자 1자는 1단위, 그 밖의 공백이 아닌 문자는 0.5단위로 센다."""
    full = len(_FULL_UNIT_RE.findall(text))
    other = len(re.sub(r"\s", "", _FULL_UNIT_RE.sub("", text)))
    return full + COGNITIVE_LOAD_OTHER_CHAR_UNIT * other


def score_for_index(index: float) -> int:
    """L 경계(이하 포함)로 1..5 점수를 정한다."""
    for score, bound in enumerate(COGNITIVE_LOAD_SCORE_BOUNDS, start=1):
        if index <= bound:
            return score
    return len(COGNITIVE_LOAD_SCORE_BOUNDS) + 1


def revision_threshold_for(slide_type: str | None) -> int:
    """content 는 4점, title·closing 은 3점 이상이면 재생성 대상이다."""
    if slide_type in ("title", "closing"):
        return COGNITIVE_LOAD_REVISION_SCORE_TITLE_CLOSING
    return COGNITIVE_LOAD_REVISION_SCORE_CONTENT


def visible_texts(spec: PptxSlideSpec) -> list[VisibleText]:
    """텍스트박스·도형의 보이는 텍스트를 요소 참조와 함께 모은다 (발표자 노트 제외)."""
    items: list[VisibleText] = []
    for index, textbox in enumerate(spec.textboxes):
        text = _paragraphs_text(textbox.paragraphs)
        if text.strip():
            items.append(VisibleText(f"textbox[{index}]", text.strip()))
    for index, shape in enumerate(spec.shapes):
        text = _shape_text(shape)
        if text.strip():
            items.append(VisibleText(f"shape[{index}]", text.strip()))
    return items


def compute_cognitive_load(spec: PptxSlideSpec) -> CognitiveLoad:
    """슬라이드 하나의 인지부하 점수를 계산한다."""
    units = sum(reading_units(item.text) for item in visible_texts(spec))
    text = (units / COGNITIVE_LOAD_TEXT_UNIT_DIVISOR) ** COGNITIVE_LOAD_TEXT_EXPONENT
    image_count = len(spec.images)
    node_count = sum(1 for shape in spec.shapes if _is_diagram_node(shape))
    connector_count = sum(1 for shape in spec.shapes if _is_connector(shape))
    images = COGNITIVE_LOAD_IMAGE_WEIGHT * image_count
    nodes = COGNITIVE_LOAD_NODE_WEIGHT * node_count
    connectors = COGNITIVE_LOAD_CONNECTOR_WEIGHT * connector_count
    index = round(text + images + nodes + connectors, 2)
    return CognitiveLoad(
        score=score_for_index(index),
        index=index,
        reading_units=round(units, 2),
        text=round(text, 2),
        images=round(images, 2),
        nodes=round(nodes, 2),
        connectors=round(connectors, 2),
        image_count=image_count,
        node_count=node_count,
        connector_count=connector_count,
        revision_threshold=revision_threshold_for(spec.slide_type),
    )


def summarize_deck_load(slides: list[PptxSlideSpec]) -> dict:
    """덱 완료 요약 — 슬라이드별 점수와 최댓값, 재생성 기준을 넘은 슬라이드."""
    rows = []
    for index, spec in enumerate(slides, start=1):
        load = compute_cognitive_load(spec)
        rows.append(
            {
                "slide_index": index,
                "slide_type": spec.slide_type or "content",
                "score": load.score,
                "index": load.index,
                "exceeds_threshold": load.exceeds_threshold,
            }
        )
    return {
        "slides": rows,
        "max_score": max((row["score"] for row in rows), default=0),
        "over_threshold": [
            row["slide_index"] for row in rows if row["exceeds_threshold"]
        ],
    }


def _paragraphs_text(paragraphs: list[PptxParagraph]) -> str:
    return "\n".join("".join(run.text for run in p.runs) for p in paragraphs)


def _shape_text(shape: PptxShape) -> str:
    # 렌더러와 같게 paragraphs 가 있으면 text 보다 우선한다.
    if shape.paragraphs:
        return _paragraphs_text(shape.paragraphs)
    return shape.text or ""


def _is_diagram_node(shape: PptxShape) -> bool:
    if shape.shape_type == "line":
        return False
    if _shape_text(shape).strip():
        return True
    thin = min(abs(shape.width_px), abs(shape.height_px)) <= _THIN_DECORATION_MAX_PX
    return bool(shape.component_id) and not thin


def _is_connector(shape: PptxShape) -> bool:
    return shape.shape_type == "line" and (
        shape.start_arrow or shape.end_arrow or bool(shape.component_id)
    )
