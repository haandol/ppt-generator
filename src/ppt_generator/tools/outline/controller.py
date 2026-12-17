import json
import logging
from dataclasses import asdict

from mcp.server.fastmcp import FastMCP

from ppt_generator.interfaces.constants import (
    DEFAULT_AUDIENCE_TYPE,
    DEFAULT_PRESENTATION_MINUTES,
    MAX_NUM_SLIDES,
    MAX_PRESENTATION_MINUTES,
    MIN_NUM_SLIDES,
    MIN_PRESENTATION_MINUTES,
    VALID_AUDIENCE_TYPES,
)
from ppt_generator.interfaces.schemas import OutlineRequest, ProjectMetadata
from ppt_generator.tools.outline.service import OutlineService
from ppt_generator.tools.project.service import ProjectService

logger = logging.getLogger(__name__)


def _clamp(value: int, low: int, high: int) -> int:
    """값을 [low, high] 범위로 제한한다."""
    return max(low, min(high, value))


def _build_request(
    topic: str,
    purpose: str,
    audience_type: str,
    presentation_minutes: int,
    num_slides: int,
    presenter_name: str,
    presenter_title: str,
    presenter_org: str,
) -> OutlineRequest:
    """도구 입력을 허용 범위로 정규화해 아웃라인 요청을 만든다.

    num_slides 가 0 이하이면 발표 시간에서 권장 슬라이드 수를 계산한다.
    """
    if audience_type not in VALID_AUDIENCE_TYPES:
        audience_type = DEFAULT_AUDIENCE_TYPE
    presentation_minutes = _clamp(
        presentation_minutes, MIN_PRESENTATION_MINUTES, MAX_PRESENTATION_MINUTES
    )
    if num_slides <= 0:
        num_slides = presentation_minutes // 2 + 2
    num_slides = _clamp(num_slides, MIN_NUM_SLIDES, MAX_NUM_SLIDES)
    return OutlineRequest(
        topic=topic,
        num_slides=num_slides,
        audience_type=audience_type,
        presentation_minutes=presentation_minutes,
        purpose=purpose,
        presenter_name=presenter_name,
        presenter_title=presenter_title,
        presenter_org=presenter_org,
    )


def _request_from_metadata(metadata: ProjectMetadata) -> OutlineRequest:
    """prepare 때 저장한 프로젝트 메타데이터로 원래 아웃라인 요청을 복원한다."""
    return OutlineRequest(
        topic=metadata.topic,
        num_slides=metadata.num_slides,
        audience_type=metadata.audience_type,
        presentation_minutes=metadata.presentation_minutes,
        purpose=metadata.purpose,
        presenter_name=metadata.presenter_name,
        presenter_title=metadata.presenter_title,
        presenter_org=metadata.presenter_org,
    )


def register_outline_tools(
    mcp: FastMCP, outline_service: OutlineService, project_service: ProjectService
) -> None:
    @mcp.tool()
    def prepare_outline(
        topic: str,
        purpose: str = "",
        audience_type: str = DEFAULT_AUDIENCE_TYPE,
        presentation_minutes: int = DEFAULT_PRESENTATION_MINUTES,
        num_slides: int = 0,
        presenter_name: str = "",
        presenter_title: str = "",
        presenter_org: str = "",
        project_id: str = "",
    ) -> str:
        """Prepares the prompt + JSON schema for the CLIENT to generate a slide outline.

        This tool does NOT call an LLM. It normalizes inputs, creates/loads the
        project, saves the presentation metadata, and returns the system prompt,
        user prompt, and the JSON schema the outline must conform to. **You (the
        client) then generate the outline JSON that follows `response_schema`, and
        pass it to `ingest_outline`.**

        Missing non-sensitive presentation conditions may use the defaults below or
        be inferred from the user's brief. Do not invent presenter identity.

        Args:
            topic: Presentation topic (e.g., "2024 Cloud Computing Trends")
            purpose: Presentation purpose (empty = general presentation).
            audience_type: "general" | "technical" | "executive".
            presentation_minutes: 3~60 min.
            num_slides: Recommended number of slides (0 = auto-calculate from presentation time).
            presenter_name: Presenter's name (empty = omit presenter block).
            presenter_title: Presenter's job title.
            presenter_org: Presenter's organization.
            project_id: Project ID (auto-generated if not specified)

        Returns:
            JSON string with: system_prompt, user_prompt, response_schema, project_id.

        **Next step:** Generate the outline JSON matching `response_schema`, then call
        `ingest_outline(project_id=<project_id>, outline_json=<your JSON>)`.
        """
        request = _build_request(
            topic,
            purpose,
            audience_type,
            presentation_minutes,
            num_slides,
            presenter_name,
            presenter_title,
            presenter_org,
        )

        project_id, project_dir = project_service.resolve_project_dir(project_id)
        project_service.save_metadata(
            project_dir,
            ProjectMetadata(
                topic=request.topic,
                num_slides=request.num_slides,
                steps_completed={},
                audience_type=request.audience_type,
                presentation_minutes=request.presentation_minutes,
                purpose=request.purpose,
                presenter_name=request.presenter_name,
                presenter_title=request.presenter_title,
                presenter_org=request.presenter_org,
            ),
        )

        task = outline_service.prepare(request)
        task["project_id"] = project_id
        logger.info(
            "outline prepare 완료 (topic=%s, num_slides=%d, project_id=%s)",
            topic,
            request.num_slides,
            project_id,
        )
        return json.dumps(task, ensure_ascii=False)

    @mcp.tool()
    def ingest_outline(project_id: str, outline_json: str) -> str:
        """Ingests the client-generated outline JSON: validates, injects presenter info, saves.

        Call this AFTER `prepare_outline`, passing the outline JSON you generated
        following the returned `response_schema`.

        An end-to-end deck request may proceed directly to design after this call.
        Stop for confirmation only when the user requested an outline-only result or
        explicitly asked to approve the slide composition.

        Args:
            project_id: Project ID returned by prepare_outline (required).
            outline_json: The outline JSON generated by the client, matching the
                schema from prepare_outline ({"slides": [...]}).

        Returns:
            JSON string containing outline_path and project_id.
        """
        _, project_dir = project_service.resolve_project_dir(project_id)
        metadata = project_service.load_metadata(project_dir)
        request = _request_from_metadata(metadata)

        response = outline_service.ingest(outline_json, request)
        actual_num_slides = len(response.slides)
        result = json.dumps(asdict(response), ensure_ascii=False, indent=2)

        # 실제 생성된 슬라이드 수로 메타데이터 갱신
        metadata.num_slides = actual_num_slides
        project_service.save_metadata(project_dir, metadata)
        project_service.save_outline(project_dir, result)
        project_service.update_step(project_dir, "outline")

        logger.info("outline ingest 완료 (slides=%d)", actual_num_slides)
        return json.dumps(
            {
                "outline_path": str(project_dir / "outline"),
                "project_id": project_id,
            },
            ensure_ascii=False,
        )
