"""grid-cell-uniformity: grid_plan 의 같은 row/column cell 크기 균일성 검사 (layout).

grid_plan.cells 의 (row, col, row_span, col_span) 을 신뢰하여, 같은 row 의 cell 들에
매핑된 element bbox 들이 같은 height 를, 같은 column 의 cell 들에 매핑된 element
bbox 들이 같은 width 를 갖는지 검사한다. row_span/col_span 이 다른 cell 끼리는
비교에서 제외해 의도된 비대칭은 허용한다. grid_plan 이 없는 슬라이드는
sibling_grid 의 좌표 추정 검사가 맡는다.
"""

from __future__ import annotations

from ppt_generator.interfaces.schemas import PptxSlideSpec
from ppt_generator.interfaces.spec_utils.lint_types import (
    LintViolation,
    SlideLintResult,
)

SIZE_TOLERANCE_PX = 4.0  # 균일 판정 시 허용 오차


def check_grid_cell_uniformity(spec: PptxSlideSpec, result: SlideLintResult) -> None:
    """grid_plan 기반: 같은 row 의 cell 끼리 height, 같은 column 끼리 width 비교."""
    plan = spec.grid_plan
    if plan is None or not plan.cells:
        return

    # cell id -> 매핑된 element 의 (left, top, width, height) 대표값
    cell_bbox: dict[str, tuple[float, float, float, float]] = {}
    for sh in spec.shapes:
        if sh.grid_cell and sh.grid_cell not in cell_bbox:
            cell_bbox[sh.grid_cell] = (
                sh.left_px,
                sh.top_px,
                abs(sh.width_px),
                abs(sh.height_px),
            )
    for tb in spec.textboxes:
        if tb.grid_cell and tb.grid_cell not in cell_bbox:
            cell_bbox[tb.grid_cell] = (
                tb.left_px,
                tb.top_px,
                abs(tb.width_px),
                abs(tb.height_px),
            )

    # row 별 그룹: 같은 region + 같은 row + 같은 row_span
    by_row: dict[tuple[str, int, int], list[tuple[str, int]]] = {}
    by_col: dict[tuple[str, int, int], list[tuple[str, int]]] = {}
    for c in plan.cells:
        if c.id not in cell_bbox:
            continue
        by_row.setdefault((c.region, c.row, c.row_span), []).append((c.id, c.col))
        by_col.setdefault((c.region, c.col, c.col_span), []).append((c.id, c.row))

    for (region, row, row_span), members in by_row.items():
        if len(members) < 2:
            continue
        heights = [cell_bbox[cid][3] for cid, _ in members]
        min_h, max_h = min(heights), max(heights)
        if max_h - min_h <= SIZE_TOLERANCE_PX:
            continue
        cell_ids = [cid for cid, _ in members]
        result.violations.append(
            LintViolation(
                rule="grid-cell-uniformity",
                severity="warning",
                message=(
                    f"같은 row(region={region}, row={row}, row_span={row_span}) "
                    f"cell {cell_ids} 의 height 가 불균일 "
                    f"(min={min_h:.0f}, max={max_h:.0f}, 차이 {max_h - min_h:.0f}px "
                    f"> 허용 {SIZE_TOLERANCE_PX:.0f}px)"
                ),
                element_index=-1,
                element_type="slide",
                current_value={
                    "cells": cell_ids,
                    "axis": "row",
                    "dimension": "height",
                    "heights": [round(h, 1) for h in heights],
                },
                expected=(f"row peer cell 의 height 가 {SIZE_TOLERANCE_PX:.0f}px 이내"),
            )
        )

    for (region, col, col_span), members in by_col.items():
        if len(members) < 2:
            continue
        widths = [cell_bbox[cid][2] for cid, _ in members]
        min_w, max_w = min(widths), max(widths)
        if max_w - min_w <= SIZE_TOLERANCE_PX:
            continue
        cell_ids = [cid for cid, _ in members]
        result.violations.append(
            LintViolation(
                rule="grid-cell-uniformity",
                severity="warning",
                message=(
                    f"같은 column(region={region}, col={col}, col_span={col_span}) "
                    f"cell {cell_ids} 의 width 가 불균일 "
                    f"(min={min_w:.0f}, max={max_w:.0f}, 차이 {max_w - min_w:.0f}px "
                    f"> 허용 {SIZE_TOLERANCE_PX:.0f}px)"
                ),
                element_index=-1,
                element_type="slide",
                current_value={
                    "cells": cell_ids,
                    "axis": "column",
                    "dimension": "width",
                    "widths": [round(w, 1) for w in widths],
                },
                expected=(
                    f"column peer cell 의 width 가 {SIZE_TOLERANCE_PX:.0f}px 이내"
                ),
            )
        )
