"""임포트 슬라이드의 의미 트리 검증과 보완."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import NoReturn

from ppt_generator.interfaces.output_models.layout import grid_plan_from_output
from ppt_generator.interfaces.output_models.modification import (
    BackfillDesignDocOutput,
    BackfillElementRef,
    BackfillNode,
)
from ppt_generator.interfaces.schemas import (
    DesignDoc,
    GridPlan,
    LayoutNode,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
)

logger = logging.getLogger(__name__)


def _is_decorative(shape: PptxShape) -> bool:
    """단순 connecting line/arrow (텍스트 없고 두께 ≤3px) 는 backfill 에서 제외."""
    has_text = bool(shape.text and shape.text.strip())
    if not has_text and shape.paragraphs:
        has_text = any(
            run.text.strip() for para in shape.paragraphs for run in para.runs
        )
    if has_text:
        return False
    is_thin_line = (
        shape.shape_type == "line"
        or abs(shape.width_px) <= 3
        or abs(shape.height_px) <= 3
    )
    return is_thin_line


def _serialize_elements_for_backfill(spec: PptxSlideSpec) -> str:
    """LLM 에 전달할 element 요약 JSON. bbox + 텍스트 + 핵심 스타일."""
    items: list[dict] = []
    for i, tb in enumerate(spec.textboxes):
        text_parts: list[str] = []
        for para in tb.paragraphs:
            for run in para.runs:
                if run.text.strip():
                    text_parts.append(run.text)
        items.append(
            {
                "kind": "textbox",
                "index": i,
                "bbox": [tb.left_px, tb.top_px, tb.width_px, tb.height_px],
                "text": " ".join(text_parts).strip(),
            }
        )
    for i, s in enumerate(spec.shapes):
        text_parts = []
        if s.text and s.text.strip():
            text_parts.append(s.text)
        for para in s.paragraphs:
            for run in para.runs:
                if run.text.strip():
                    text_parts.append(run.text)
        item: dict = {
            "kind": "shape",
            "index": i,
            "bbox": [s.left_px, s.top_px, s.width_px, s.height_px],
            "shape_type": s.shape_type,
            "fill_color": s.fill_color,
            "text": " ".join(text_parts).strip(),
            "decorative": _is_decorative(s),
        }
        items.append(item)
    return json.dumps({"elements": items}, ensure_ascii=False, indent=2)


def _backfill_fail(reason: str, **context: object) -> NoReturn:
    """backfill 검증 실패를 로깅하고 ValueError raise. context 는 디버깅용 메타."""
    ctx_str = " ".join(f"{k}={v!r}" for k, v in context.items() if v is not None)
    logger.error("backfill validation failed: %s | %s", reason, ctx_str)
    raise ValueError(reason)


def _apply_backfill_output(
    spec: PptxSlideSpec, output: BackfillDesignDocOutput
) -> PptxSlideSpec:
    """LLM 응답을 검증하고, design_doc 트리 + textbox/shape component_id 를 채운다.

    bbox 후처리:
      - leaf component bbox = 참조한 element bbox
      - section/group bbox = 자식 bbox 의 axis-aligned 합집합
    """
    nodes_by_id = _index_backfill_nodes(output.nodes)
    tb_to_component, sh_to_component = _map_component_refs(spec, output.nodes)

    # parent → children 인덱스 (입력 순서 유지)
    children_of: dict[str, list[str]] = {}
    order: list[str] = []
    for n in output.nodes:
        order.append(n.id)
        children_of.setdefault(n.parent_id or "", []).append(n.id)

    bbox_of = _union_bboxes(spec, output.nodes, order, children_of)
    finalized = _build_layout_nodes(spec, nodes_by_id, order, children_of, bbox_of)

    roots: list[LayoutNode] = [
        finalized[nid] for nid in order if not (nodes_by_id[nid].parent_id or "")
    ]
    new_design_doc = DesignDoc(
        topic=output.topic,
        layout_summary=output.layout_summary,
        layout=roots,
    )

    # textbox/shape 에 component_id 채우기
    new_textboxes = [
        replace(tb, component_id=tb_to_component.get(i))
        for i, tb in enumerate(spec.textboxes)
    ]
    new_shapes = [
        replace(s, component_id=sh_to_component.get(i))
        for i, s in enumerate(spec.shapes)
    ]

    # grid_plan 백필 — LLM 이 grid_layout/cell_assignment 를 출력했을
    # 때만 채운다. 그렇지 않으면 기존 spec.grid_plan 유지 (보통 None).
    new_grid_plan: GridPlan | None = spec.grid_plan
    if output.grid_layout is not None:
        new_grid_plan = grid_plan_from_output(
            output.grid_layout, output.cell_assignment
        )

    return replace(
        spec,
        textboxes=new_textboxes,
        shapes=new_shapes,
        design_doc=new_design_doc,
        grid_plan=new_grid_plan,
    )


def _index_backfill_nodes(nodes: list[BackfillNode]) -> dict[str, BackfillNode]:
    """노드 id 의 유일성과 parent_id 참조를 검증하고 id 색인을 만든다."""
    nodes_by_id: dict[str, BackfillNode] = {}
    for ni, n in enumerate(nodes):
        if not n.id:
            _backfill_fail(
                "backfill output contains a node with empty id",
                node_position=ni,
                kind=n.kind,
                parent_id=n.parent_id,
            )
        if n.id in nodes_by_id:
            _backfill_fail(
                f"backfill output has duplicate node id: {n.id}",
                node_id=n.id,
                node_position=ni,
            )
        nodes_by_id[n.id] = n

    for n in nodes:
        pid = n.parent_id or ""
        if pid and pid not in nodes_by_id:
            _backfill_fail(
                f"backfill node {n.id!r} has unknown parent_id: {pid!r}",
                node_id=n.id,
                parent_id=pid,
                known_ids=sorted(nodes_by_id.keys()),
            )
    return nodes_by_id


def _map_component_refs(
    spec: PptxSlideSpec, nodes: list[BackfillNode]
) -> tuple[dict[int, str], dict[int, str]]:
    """component leaf 의 element_ref 를 검증해 (textbox, shape) → component 매핑을 만든다.

    모든 textbox 와 decorative 가 아닌 모든 shape 는 정확히 하나의 leaf 에 매핑되어야 한다.
    """
    tb_to_component: dict[int, str] = {}
    sh_to_component: dict[int, str] = {}
    for n in nodes:
        if n.kind != "component":
            continue
        if n.element_ref is None:
            _backfill_fail(
                f"component leaf {n.id!r} has no element_ref",
                node_id=n.id,
            )
        ref = n.element_ref
        if ref.kind == "textbox":
            _claim_element_ref(
                tb_to_component,
                node_id=n.id,
                kind="textbox",
                index=ref.index,
                count=len(spec.textboxes),
                plural="textboxes",
            )
        else:
            _claim_element_ref(
                sh_to_component,
                node_id=n.id,
                kind="shape",
                index=ref.index,
                count=len(spec.shapes),
                plural="shapes",
            )

    # 모든 textbox 가 매핑되었는지 확인 (decorative 가 textbox 일 수는 없음)
    missing_tb = [i for i in range(len(spec.textboxes)) if i not in tb_to_component]
    if missing_tb:
        _backfill_fail(
            f"backfill missed textbox indices: {missing_tb} — "
            "every textbox must map to exactly one component leaf",
            missing_textbox_indices=missing_tb,
        )
    # decorative 가 아닌 모든 shape 매핑 확인
    missing_sh = [
        i
        for i, s in enumerate(spec.shapes)
        if i not in sh_to_component and not _is_decorative(s)
    ]
    if missing_sh:
        _backfill_fail(
            f"backfill missed non-decorative shape indices: {missing_sh}",
            missing_shape_indices=missing_sh,
        )
    return tb_to_component, sh_to_component


def _claim_element_ref(
    claimed: dict[int, str],
    *,
    node_id: str,
    kind: str,
    index: int,
    count: int,
    plural: str,
) -> None:
    """element 참조가 범위 안이고 아직 다른 component 에 속하지 않았는지 확인한다."""
    if index >= count:
        _backfill_fail(
            f"component {node_id!r} references {kind}#{index} but slide "
            f"has {count} {plural}",
            node_id=node_id,
            ref_kind=kind,
            ref_index=index,
            **{f"{kind}_count": count},
        )
    if index in claimed:
        _backfill_fail(
            f"{kind}#{index} is referenced by multiple components: "
            f"{claimed[index]!r} and {node_id!r}",
            ref_index=index,
            first_node=claimed[index],
            second_node=node_id,
        )
    claimed[index] = node_id


def _referenced_element(
    spec: PptxSlideSpec, ref: BackfillElementRef
) -> PptxTextBox | PptxShape:
    """검증된 element_ref 가 가리키는 textbox/shape 를 반환한다."""
    if ref.kind == "textbox":
        return spec.textboxes[ref.index]
    return spec.shapes[ref.index]


def _union_bboxes(
    spec: PptxSlideSpec,
    nodes: list[BackfillNode],
    order: list[str],
    children_of: dict[str, list[str]],
) -> dict[str, tuple[float, float, float, float]]:
    """leaf 는 참조 element bbox, 상위 노드는 자식 bbox 합집합으로 계산한다."""
    bbox_of: dict[str, tuple[float, float, float, float]] = {}
    for n in nodes:
        if n.kind != "component":
            continue
        el = _referenced_element(spec, n.element_ref)
        bbox_of[n.id] = (el.left_px, el.top_px, el.width_px, el.height_px)

    # post-order 로 bbox 합집합
    pending = list(order)
    while pending:
        progress = False
        for nid in list(pending):
            kids = children_of.get(nid, [])
            if all(k in bbox_of for k in kids):
                if nid in bbox_of:
                    pending.remove(nid)
                    progress = True
                    continue
                if not kids:
                    _backfill_fail(
                        f"non-component node {nid!r} has no children — invalid tree",
                        node_id=nid,
                    )
                lefts = [bbox_of[k][0] for k in kids]
                tops = [bbox_of[k][1] for k in kids]
                rights = [bbox_of[k][0] + bbox_of[k][2] for k in kids]
                bottoms = [bbox_of[k][1] + bbox_of[k][3] for k in kids]
                left = min(lefts)
                top = min(tops)
                width = max(rights) - left
                height = max(bottoms) - top
                bbox_of[nid] = (left, top, width, height)
                pending.remove(nid)
                progress = True
        if not progress:
            _backfill_fail(
                f"backfill tree has cycle or dangling parent_id: pending={pending}",
                pending_ids=pending,
            )
    return bbox_of


def _build_layout_nodes(
    spec: PptxSlideSpec,
    nodes_by_id: dict[str, BackfillNode],
    order: list[str],
    children_of: dict[str, list[str]],
    bbox_of: dict[str, tuple[float, float, float, float]],
) -> dict[str, LayoutNode]:
    """post-order 로 frozen LayoutNode 트리를 구성한다."""
    finalized: dict[str, LayoutNode] = {}
    pending = list(order)
    while pending:
        progress = False
        for nid in list(pending):
            kids = children_of.get(nid, [])
            if all(k in finalized for k in kids):
                src = nodes_by_id[nid]
                left, top, width, height = bbox_of[nid]
                # leaf 의 cell_id 는 textbox/shape 의 grid_cell 에서 가져온다.
                # imported 슬라이드는 None 이므로 빈 문자열을 유지한다.
                cell_id = ""
                if src.element_ref is not None:
                    element = _referenced_element(spec, src.element_ref)
                    cell_id = element.grid_cell or ""
                finalized[nid] = LayoutNode(
                    id=nid,
                    kind=src.kind,
                    role=src.role or "",
                    description=src.description or "",
                    cell_id=cell_id,
                    left_px=left,
                    top_px=top,
                    width_px=width,
                    height_px=height,
                    children=[finalized[k] for k in kids],
                )
                pending.remove(nid)
                progress = True
        if not progress:
            _backfill_fail(
                "backfill tree finalization failed (cycle or unresolvable parent)",
                pending_ids=pending,
            )
    return finalized
