"""디자인 스펙 생성 핸들러 (prepare/ingest).

LLM 생성은 클라이언트가 수행한다. 서버는 프롬프트 조립(prepare)과 출력 검증·정합화·
저장·렌더·lint(ingest/finalize)를 담당한다. 슬라이드 단위로 stateless 하므로
클라이언트가 여러 슬라이드를 병렬로 prepare→생성→ingest 할 수 있다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ppt_generator.interfaces.constants import PROJECT_DESIGN_DRAFT_CONTEXT_FILE
from ppt_generator.interfaces.index_validation import require_positive_slide_index
from ppt_generator.interfaces.output_models.slides import slide_spec_output_model
from ppt_generator.interfaces.schemas import SlideOutline
from ppt_generator.interfaces.spec_utils import lint_design_spec, lint_slide_spec
from ppt_generator.interfaces.spec_utils.cognitive_load import (
    compute_cognitive_load,
    summarize_deck_load,
)
from ppt_generator.interfaces.utils import (
    complexity_to_budget_tokens,
    estimate_slide_complexity,
    parse_outline_json,
)
from ppt_generator.tools.design.backgrounds import _enforce_background_color
from ppt_generator.tools.design.copy_review import wrap_revision_feedback
from ppt_generator.tools.design.edit_context import (
    decode_signed_context,
    encode_signed_context,
    project_edit_lock,
)
from ppt_generator.tools.design.handlers.edit_validation import (
    _require_slide_in_range,
)
from ppt_generator.tools.project.slide_file_store import slide_filename
from ppt_generator.tools.slides.service import SlidesService

if TYPE_CHECKING:
    from ppt_generator.interfaces.schemas import OutlineResponse
    from ppt_generator.interfaces.spec_utils.lint_types import LintResult
    from ppt_generator.tools.design.design_doc_md import PageRequest
    from ppt_generator.tools.design.handlers.deps import DesignDeps
    from ppt_generator.tools.project.service import ProjectService

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# DESIGN.md 초안 (theme + tone + anti_slop + page_requests)
# ---------------------------------------------------------------------------


def handle_prepare_design_doc_draft(
    deps: DesignDeps,
    *,
    project_id: str,
    outline_json: str,
    color_theme: str,
) -> str:
    """초안 프롬프트와 검증 입력을 함께 준비하고 기존 DESIGN.md는 재생성하지 않는다.

    인라인 아웃라인은 별도의 서명된 준비 문맥에 보존해 저장된 아웃라인을 덮지 않는다.
    """
    outline = parse_outline_json(outline_json) if outline_json else None
    project_service = deps.project_service
    project_id, project_dir = _resolve_prepare_project(
        project_service, project_id, outline
    )

    # 배경 이미지 선택을 프로젝트 단위로 고정 (미리보기/내보내기 일관성).
    from ppt_generator.interfaces import bg_image_utils

    bg_image_utils.set_project_seed(project_id)

    if project_service.design_doc_md_exists(project_dir):
        return json.dumps(
            {"skip": True, "project_id": project_id, "reason": "DESIGN.md exists"},
            ensure_ascii=False,
        )

    if outline is None:
        outline = _load_outline(deps, project_id=project_id, outline_json="")
    metadata = project_service.load_metadata(project_dir)
    task = deps.design_service.prepare_design_doc_draft(
        outline,
        color_theme,
        presentation_context={
            "topic": metadata.topic,
            "purpose": metadata.purpose,
            "audience_type": metadata.audience_type,
            "presentation_minutes": metadata.presentation_minutes,
        },
    )
    # 인라인 입력을 프로젝트 아웃라인에 덮어쓰지 않고 수신 검증에 보존한다.
    context = encode_signed_context(
        {
            "kind": "design_doc_draft",
            "version": 1,
            "project_id": project_id,
            "outline": asdict(outline),
            "source": "inline" if outline_json else "stored",
        },
        project_dir,
    )
    _write_text_atomic(project_dir / PROJECT_DESIGN_DRAFT_CONTEXT_FILE, context)
    task["project_id"] = project_id
    task["color_theme"] = color_theme
    return json.dumps(task, ensure_ascii=False)


def handle_ingest_design_doc_draft(
    deps: DesignDeps,
    *,
    project_id: str,
    draft_json: str,
    color_theme: str,
) -> str:
    """준비한 아웃라인으로 초안을 검증하고 DESIGN.md로 저장한다.

    저장된 아웃라인이 준비 이후 바뀌면 거부하며 인라인 입력의 바인딩도 동일하게 검사한다.
    """
    from ppt_generator.tools.design.design_doc_md import render_design_doc_md

    project_service = deps.project_service
    _, project_dir = project_service.resolve_existing_project_dir(project_id)

    draft_result = deps.design_service.ingest_design_doc_draft(draft_json)
    if len(draft_result) == 3:
        # 기존 클라이언트/테스트 더블은 anti_slop 필드가 없을 수 있다.
        summary, tone, page_requests = draft_result
        anti_slop = ""
    else:
        summary, tone, anti_slop, page_requests = draft_result
    outline = _load_draft_context_outline(
        deps, project_id=project_id, project_dir=project_dir
    )
    if page_requests:
        if outline is None:
            # 준비 문맥을 도입하기 전에 저장된 프로젝트의 직접 수신도 지원한다.
            outline = _load_outline(deps, project_id=project_id, outline_json="")
        _validate_page_requests(page_requests, outline)
    summary["color_theme"] = color_theme
    project_service.save_design_doc_md(
        project_dir,
        render_design_doc_md(
            summary,
            tone=tone,
            anti_slop=anti_slop,
            page_requests=page_requests,
        ),
    )
    logger.info("DESIGN.md draft ingested and saved")
    return json.dumps(
        {
            "project_id": project_id,
            "design_doc_path": str(project_dir / "DESIGN.md"),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# 단일 슬라이드 design spec
# ---------------------------------------------------------------------------


def handle_prepare_design_slide(
    deps: DesignDeps,
    *,
    project_id: str,
    slide_index: int,
    outline_json: str,
    total_slides: int,
    color_theme: str,
    revision_feedback: str = "",
) -> str:
    """단일 슬라이드 design spec 생성 태스크를 조립한다.

    slide_index 는 1-based. outline 은 project 에 저장된 것 또는 전달된 것을 쓴다.
    """
    require_positive_slide_index(slide_index)
    outline = parse_outline_json(outline_json) if outline_json else None
    project_service = deps.project_service
    project_id, project_dir = _resolve_prepare_project(
        project_service, project_id, outline
    )

    if outline is None:
        outline = _load_outline(deps, project_id=project_id, outline_json="")
    if total_slides <= 0:
        total_slides = len(outline.slides)

    _require_slide_in_range(slide_index, len(outline.slides))
    idx = slide_index - 1
    slide_outline = outline.slides[idx]

    design_summary = project_service.load_design_summary(project_dir)
    directives = project_service.load_design_directives(
        project_dir, slide_index, slide_outline.title
    )
    prev_outline = outline.slides[idx - 1] if idx > 0 else None
    next_outline = outline.slides[idx + 1] if idx + 1 < len(outline.slides) else None
    budget_tokens = complexity_to_budget_tokens(
        estimate_slide_complexity(slide_outline)
    )

    task = deps.design_service.prepare_slide(
        slide_outline,
        design_summary=design_summary,
        slide_index=slide_index,
        total_slides=total_slides,
        color_theme=color_theme,
        prev_outline=prev_outline,
        next_outline=next_outline,
        design_directives=directives,
        budget_tokens=budget_tokens,
        review_feedback=wrap_revision_feedback(revision_feedback),
    )
    task["project_id"] = project_id
    task["slide_index"] = slide_index
    task["generation_context"] = encode_signed_context(
        {
            "kind": "design_slide_generation",
            "version": 1,
            "project_id": project_id,
            "slide_index": slide_index,
            "total_slides": total_slides,
            "color_theme": color_theme,
            "outline": asdict(slide_outline),
            "slide_type": slide_outline.slide_type,
            "schema_identity": _slide_schema_identity(slide_outline.slide_type),
            "target_revision": _slide_revision(project_dir, idx),
        },
        project_dir,
    )
    return json.dumps(task, ensure_ascii=False)


def handle_ingest_design_slide(
    deps: DesignDeps,
    *,
    project_id: str,
    slide_index: int,
    spec_json: str,
    generation_context: str,
    color_theme: str,
) -> str:
    """클라이언트가 생성한 슬라이드 spec 을 검증·정합화·저장·렌더·lint 한다.

    기존 병렬 생성 러너의 슬라이드별 후처리와 동일 (배경색 보정 포함).
    """
    require_positive_slide_index(slide_index)
    project_service = deps.project_service
    project_id, project_dir = project_service.resolve_existing_project_dir(project_id)

    idx = slide_index - 1
    context = decode_signed_context(generation_context, project_dir)
    expected = {
        "kind": "design_slide_generation",
        "version": 1,
        "project_id": project_id,
        "slide_index": slide_index,
        "color_theme": color_theme,
    }
    if any(context.get(key) != value for key, value in expected.items()):
        raise ValueError("generation_context does not match ingest request")
    try:
        slide_outline = SlideOutline(**context["outline"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid generation_context outline") from exc
    if context.get("slide_type") != slide_outline.slide_type:
        raise ValueError("Invalid generation_context slide_type")
    expected_schema = _slide_schema_identity(slide_outline.slide_type)
    if context.get("schema_identity") != expected_schema:
        raise ValueError("Stale generation_context: response schema changed")

    with project_edit_lock(project_dir):
        if context.get("target_revision") != _slide_revision(project_dir, idx):
            raise ValueError(
                "Stale generation_context: target slide changed after prepare"
            )
        return _ingest_design_slide_locked(
            deps,
            project_id=project_id,
            project_dir=project_dir,
            slide_index=slide_index,
            spec_json=spec_json,
            raw_slide_type=slide_outline.slide_type,
            speaker_notes=slide_outline.speaker_notes,
            color_theme=color_theme,
        )


def _ingest_design_slide_locked(
    deps: DesignDeps,
    *,
    project_id: str,
    project_dir: Path,
    slide_index: int,
    spec_json: str,
    raw_slide_type: str,
    speaker_notes: str,
    color_theme: str,
) -> str:
    """서명 컨텍스트 검증 뒤 대상 슬라이드 결과를 저장한다."""
    project_service = deps.project_service
    idx = slide_index - 1

    from ppt_generator.interfaces import bg_image_utils

    bg_image_utils.set_project_seed(project_id)

    spec, overflow = deps.design_service.ingest_slide(
        spec_json, slide_type=raw_slide_type
    )
    spec = replace(spec, speaker_notes=speaker_notes)

    design_summary = project_service.load_design_summary(project_dir)
    bg_image_policy = project_service.load_bg_image_policy(project_dir)
    spec = _enforce_background_color(spec, design_summary, bg_image_policy, idx)

    project_service.create_design_spec_slide(project_dir, idx, spec)

    slide_html_path: str | None = None
    if deps.slides_service is not None:
        html = deps.slides_service.render_single_slide_html(
            idx, spec, color_theme=color_theme, bg_image_policy=bg_image_policy
        )
        hp = project_service.save_single_slide_html(project_dir, idx, html)
        slide_html_path = str(hp)

    project_service.renumber_design_spec_image_srcs(project_dir)

    result: dict = {
        "project_id": project_id,
        "slide_index": slide_index,
        "status": "success",
        "slide_file": slide_filename(idx),
    }
    if slide_html_path:
        result["slide_html_path"] = slide_html_path
    if overflow:
        result["overflow"] = overflow
    result["cognitive_load"] = compute_cognitive_load(spec).to_dict()

    # 결정 13b — 단계적 lint.
    slide_lint = lint_slide_spec(
        spec, slide_index=slide_index, stop_on_layer_error=True
    )
    if slide_lint.has_violations:
        result["lint"] = slide_lint.to_dict()

    return json.dumps(result, ensure_ascii=False)


def handle_finalize_design_spec(
    deps: DesignDeps,
    *,
    project_id: str,
    overflow_json: str,
) -> str:
    """모든 슬라이드 ingest 후 호출 — 컨테이너 HTML + 덱 전체 lint + overflow 저장.

    LLM 없음. 클라이언트가 각 ingest 에서 모은 overflow 를 overflow_json 으로 넘긴다.
    """
    project_service = deps.project_service
    _, project_dir = project_service.resolve_existing_project_dir(project_id)

    try:
        expected_count = len(
            _load_outline(deps, project_id=project_id, outline_json="").slides
        )
    except (FileNotFoundError, ValueError):
        expected_count = None
    slide_count = project_service.validate_contiguous_design_spec(
        project_dir, expected_count
    )
    project_service.renumber_design_spec_image_srcs(project_dir)
    project_service.update_step(project_dir, "design_spec")

    slides = project_service.load_design_spec(project_dir).slides if slide_count else []

    slides_html_path: str | None = None
    if deps.slides_service is not None and slide_count > 0:
        container_html = SlidesService._build_container_html(slide_count, slides)
        path = project_dir / "slides.html"
        path.write_text(container_html, encoding="utf-8")
        slides_html_path = str(path)
        logger.info("slides.html container generated: %s", path)

    # overflow 저장 (클라이언트가 집계해 전달)
    all_overflow = _parse_overflow_json(overflow_json)
    if all_overflow:
        overflow_path = project_dir / "overflow.json"
        overflow_path.write_text(
            json.dumps(all_overflow, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # 덱 전체 lint (결정 13b/13e)
    lint_result_dict: dict | None = None
    cross_layer_errors: list[dict] = []
    if slide_count > 0:
        lint_result = lint_design_spec(slides, stop_on_layer_error=True)
        if lint_result.has_violations:
            lint_result_dict = lint_result.to_dict()
        cross_layer_errors = _cross_layer_errors(lint_result)

    resp: dict = {
        "design_spec_dir": str(project_dir / "design_spec"),
        "design_doc_path": str(project_dir / "DESIGN.md"),
        "slide_count": slide_count,
        "project_id": project_id,
        "visual_qa_suggestion": (
            "Visual QA를 실행하면 시각적 결함(줄바꿈, 겹침, 잘림 등)을 자동 감지하고 수정합니다. "
            f"실행하려면 capture_slides(project_id='{project_id}') 를 호출하세요."
        ),
        "design_doc_suggestion": (
            "디자인 의도(전역 톤, 페이지별 특별 요청)는 DESIGN.md 에서 관리합니다. "
            "DESIGN.md 를 편집한 뒤 다시 생성하면 변경된 의도가 반영됩니다."
        ),
    }
    if lint_result_dict:
        resp["lint"] = lint_result_dict
        resp["lint_suggestion"] = (
            f"디자인 lint에서 {lint_result_dict['total_violations']}건의 위반이 발견되었습니다. "
            "위반 내용을 확인하고, 수정이 필요하면 해당 슬라이드를 "
            "prepare_slide_edit(action='update')/ingest_slide_edit 로 수정하세요."
        )
    if cross_layer_errors:
        resp["cross_layer_errors"] = cross_layer_errors
    if slides:
        resp["cognitive_load_summary"] = summarize_deck_load(slides)
    if all_overflow:
        resp["overflow"] = all_overflow
    if slides_html_path:
        resp["slides_html_path"] = slides_html_path

    return json.dumps(resp, ensure_ascii=False)


# --- helpers ---


def _resolve_prepare_project(
    project_service: ProjectService,
    project_id: str,
    inline_outline: OutlineResponse | None,
) -> tuple[str, Path]:
    """기존 프로젝트를 쓰거나, 인라인 아웃라인만 있으면 새 프로젝트를 만든다."""
    if project_id:
        return project_service.resolve_existing_project_dir(project_id)
    if inline_outline is not None:
        return project_service.resolve_project_dir()
    raise ValueError("Either outline_json or project_id must be provided.")


def _write_text_atomic(path: Path, text: str) -> None:
    """같은 디렉토리의 임시 파일을 거쳐 텍스트 파일을 원자적으로 교체한다."""
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", delete=False
    ) as pending:
        pending.write(text)
    pending_path = Path(pending.name)
    try:
        pending_path.replace(path)
    finally:
        pending_path.unlink(missing_ok=True)


def _load_draft_context_outline(
    deps: DesignDeps, *, project_id: str, project_dir: Path
) -> OutlineResponse | None:
    """prepare 가 저장한 초안 준비 문맥을 검증하고 그 아웃라인을 돌려준다.

    준비 문맥이 없으면 None. 저장된 아웃라인 기반 문맥은 prepare 이후 변경을 거부한다.
    """
    context_path = project_dir / PROJECT_DESIGN_DRAFT_CONTEXT_FILE
    if not context_path.exists():
        return None
    context = decode_signed_context(
        context_path.read_text(encoding="utf-8"), project_dir
    )
    if (
        context.get("kind") != "design_doc_draft"
        or context.get("version") != 1
        or context.get("project_id") != project_id
    ):
        raise ValueError("draft context does not match project")
    outline = parse_outline_json(json.dumps(context["outline"], ensure_ascii=False))
    if context.get("source") == "stored":
        current = _load_outline(deps, project_id=project_id, outline_json="")
        if asdict(current) != asdict(outline):
            raise ValueError("Stale draft context: outline changed after prepare")
    return outline


def _validate_page_requests(
    page_requests: list[PageRequest], outline: OutlineResponse
) -> None:
    """페이지 요청이 아웃라인의 유일한 번호와 정확한 제목을 가리키는지 검증한다."""
    seen: set[int] = set()
    for request in page_requests:
        number = request.number
        if (
            number is None
            or number < 1
            or number > len(outline.slides)
            or request.title != outline.slides[number - 1].title
            or number in seen
        ):
            raise ValueError(
                "page_requests must use unique valid outline numbers and exact titles"
            )
        seen.add(number)


def _parse_overflow_json(overflow_json: str) -> list[dict]:
    """클라이언트가 모은 overflow 배열을 읽고, 형식이 다르면 무시한다."""
    if not overflow_json:
        return []
    try:
        parsed = json.loads(overflow_json)
    except json.JSONDecodeError:
        logger.warning("finalize: overflow_json parse 실패, 무시")
        return []
    return parsed if isinstance(parsed, list) else []


def _cross_layer_errors(lint_result: LintResult) -> list[dict]:
    """덱 lint 결과에서 cross layer error 만 응답용으로 추린다."""
    return [
        {
            "slide_index": slide_result.slide_index,
            "rule": violation.rule,
            "message": violation.message,
        }
        for slide_result in lint_result.slides
        for violation in slide_result.violations
        if violation.severity == "error" and violation.layer == "cross"
    ]


def _load_outline(
    deps: DesignDeps, *, project_id: str, outline_json: str
) -> OutlineResponse:
    """아웃라인을 JSON 문자열 또는 프로젝트 디렉토리에서 로드한다."""
    if outline_json:
        return parse_outline_json(outline_json)
    if project_id:
        _, proj_dir = deps.project_service.resolve_existing_project_dir(project_id)
        raw = deps.project_service.load_outline(proj_dir)
        return parse_outline_json(raw)
    logger.error(
        "design slide prepare validation failed: "
        "Either outline_json or project_id must be provided."
    )
    raise ValueError("Either outline_json or project_id must be provided.")


def _schema_identity(schema: dict) -> str:
    encoded = json.dumps(
        schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _slide_schema_identity(slide_type: str | None) -> str:
    model = slide_spec_output_model(slide_type)
    return _schema_identity(model.model_json_schema())


def _slide_revision(project_dir: Path, idx: int) -> str:
    path = project_dir / "design_spec" / slide_filename(idx)
    if not path.exists():
        return "missing"
    return hashlib.sha256(path.read_bytes()).hexdigest()
