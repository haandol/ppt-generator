"""Lint 데이터 클래스 및 공유 헬퍼."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ppt_generator.interfaces.schemas import PptxShape, PptxSlideSpec, PptxTextBox


@dataclass(frozen=True)
class LintViolation:
    rule: str
    severity: str  # "error" | "warning"
    message: str
    element_index: int  # -1 일 때 슬라이드 전체 위반
    element_type: str  # "textbox" | "shape" | "slide"
    current_value: Any = None
    expected: str = ""
    # 5단 계층 (Project / Slide / Layout / Section / Content / Cross).
    # "layout" = 격자 (grid_plan), "section" = design_doc.layout 트리 bbox/구조,
    # "content" = textbox/shape 의 텍스트·스타일·픽셀 충돌, "cross" = 계층 간 link.
    # "layout" | "section" | "content" | "cross"
    layer: str = "content"


@dataclass
class SlideLintResult:
    slide_index: int  # 1-based
    violations: list[LintViolation] = field(default_factory=list)

    @property
    def has_violations(self) -> bool:
        return len(self.violations) > 0

    def to_dict(self) -> dict:
        if not self.violations:
            return {"slide_index": self.slide_index, "status": "pass"}
        # layer 별 그룹화 — 5단 계층에 맞춰 어느 계층에서 위반이
        # 일어났는지 한 눈에 보이도록 정리.
        by_layer: dict[str, int] = {}
        for v in self.violations:
            by_layer[v.layer] = by_layer.get(v.layer, 0) + 1
        return {
            "slide_index": self.slide_index,
            "status": "fail",
            "violation_count": len(self.violations),
            "by_layer": by_layer,
            "violations": [
                {
                    "layer": v.layer,
                    "rule": v.rule,
                    "severity": v.severity,
                    "message": v.message,
                    "element_type": v.element_type,
                    "element_index": v.element_index,
                }
                for v in self.violations
            ],
        }


@dataclass
class LintResult:
    slides: list[SlideLintResult] = field(default_factory=list)
    cleaned_specs: list[PptxSlideSpec] = field(default_factory=list)

    @property
    def total_violations(self) -> int:
        return sum(len(s.violations) for s in self.slides)

    @property
    def has_violations(self) -> bool:
        return self.total_violations > 0

    def to_dict(self) -> dict:
        failed = [s for s in self.slides if s.has_violations]
        return {
            "total_slides": len(self.slides),
            "total_violations": self.total_violations,
            "failed_slides": len(failed),
            "passed_slides": len(self.slides) - len(failed),
            "per_slide": [s.to_dict() for s in self.slides if s.has_violations],
        }


# rule → layer 매핑. lint rule 파일 자체는 layer 모르고, 검사 결과를
# 만들 때 이 표를 참조해 LintViolation.layer 를 결정한다.
#
# 결정 8 (전수 분류): lint_rules/ 의 모든 규칙을 명시적으로 분류한다. 신규 규칙
# 추가 시 이 표에 entry 를 빠뜨리면 test_lint_layer_coverage 가 실패한다.
#
# 분류 가이드:
# - "layout": grid_plan(regions/columns/rows/cells) 위반
# - "section": design_doc.layout 트리 bbox/구조 위반
# - "content": 단일 textbox/shape 의 텍스트·픽셀·스타일 위반
# - "cross": 계층 간 link 또는 복수 element 간 관계 위반 (component_id↔leaf,
# label↔arrow 부착 등)
RULE_LAYER_MAP: dict[str, str] = {
    # Layout layer — grid_plan 격자
    "grid-plan-required": "layout",
    "grid-cell-uniformity": "layout",
    "grid-cell-coverage": "layout",
    "region-stacking": "layout",
    # Section layer — design_doc.layout 트리 bbox
    "layout-tree-sibling-overlap": "section",
    "layout-tree-containment": "section",
    "layout-tree-bbox-missing": "section",
    "layout-tree-canvas-overflow": "section",
    # Cross layer — element 간 관계 / 계층 간 link
    "arrow-endpoint-attachment": "cross",  # arrow 끝점 ↔ target shape 부착
    "arrow-endpoint-penetration": "cross",  # arrow 끝점이 target 내부 침투
    "cycle-topology-broken": "cross",  # 순환 다이어그램 노드↔화살표 위상 일관성
    "label-orphan": "cross",  # label textbox ↔ 인접 shape 매칭
    "decoration-shape-overlap": "cross",  # 장식 ↔ 콘텐츠 shape 겹침
    "textbox-shape-intrusion": "cross",  # textbox 가 다른 shape 를 침범
    "textbox-textbox-overlap": "cross",  # textbox ↔ textbox 겹침
    "sibling-gap-minimum": "cross",  # 형제 element 간 간격
    "sibling-grid-uniformity": "cross",  # 형제 element 간 크기 균일성
    # Cross layer — Section ↔ Content link 정합성
    "component-id-link-orphan-element": "cross",
    "component-id-link-orphan-leaf": "cross",
    "component-id-link-ambiguous": "cross",
    # Cross layer — Layout ↔ Section / Section ↔ Content
    "grid-section-link-orphan-cell": "cross",
    "section-element-bbox-mismatch": "cross",
    "element-out-of-section": "cross",  # 결정 13g
    "element-out-of-grid-cell": "cross",  # 결정 13g
    # Content layer — 슬라이드 외곽 정렬
    "slide-edge-alignment-left": "content",
    "slide-edge-alignment-right": "content",
    "slide-edge-alignment-top": "content",
    "slide-edge-alignment-bottom": "content",
    # Content layer — 단일 textbox/shape 의 텍스트·스타일·픽셀 위반
    "title-font-min": "content",
    "font-range": "content",
    "text-overflow": "content",
    "text-width-overflow": "content",
    "nowrap-overflow": "content",
    "expand-height-collision": "content",
    "row-autofit-mismatch": "content",
    "row-expand-height-unsafe": "content",
    "spacer-paragraph": "content",
    "decorative-no-rounding": "content",
    "hidden-decorative-strip": "content",
    "zero-size-shape": "content",
    "canvas-overflow": "content",
}


def layer_for_rule(rule: str) -> str:
    return RULE_LAYER_MAP.get(rule, "content")


# ---------------------------------------------------------------------------
# 규칙 간 공유 헬퍼 — 텍스트 유무와 사각형(left, top, right, bottom) 기하.
# ---------------------------------------------------------------------------

Rect = tuple[float, float, float, float]


def textbox_has_text(tb: PptxTextBox) -> bool:
    """공백이 아닌 run 텍스트가 하나라도 있는지."""
    return any(run.text.strip() for para in tb.paragraphs for run in para.runs)


def shape_has_text(shape: PptxShape) -> bool:
    """shape.text 또는 paragraphs run 에 공백이 아닌 텍스트가 있는지."""
    if shape.text and shape.text.strip():
        return True
    return any(run.text.strip() for para in shape.paragraphs for run in para.runs)


def textbox_chars(tb: PptxTextBox) -> int:
    return sum(len(run.text) for para in tb.paragraphs for run in para.runs if run.text)


def rect_bounds(left: float, top: float, width: float, height: float) -> Rect:
    return left, top, left + abs(width), top + abs(height)


def element_bounds(element: PptxTextBox | PptxShape) -> Rect:
    return rect_bounds(
        element.left_px, element.top_px, element.width_px, element.height_px
    )


def rect_area(b: Rect) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def intersection_area(a: Rect, b: Rect) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def is_decorative(shape: PptxShape) -> bool:
    """장식 요소 판별: 텍스트 없는 얇은 shape."""
    is_thin = abs(shape.height_px) <= 10 or abs(shape.width_px) <= 10
    return not shape_has_text(shape) and is_thin
