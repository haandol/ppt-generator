import logging
import os
from logging.handlers import RotatingFileHandler

from mcp.server.fastmcp import FastMCP

from ppt_generator.di.container import DIContainer
from ppt_generator.tools.design.controller import register_design_tools
from ppt_generator.tools.outline.controller import register_outline_tools
from ppt_generator.tools.pptx.controller import register_pptx_tools
from ppt_generator.tools.pptx_import.controller import register_pptx_import_tools
from ppt_generator.tools.project.controller import register_project_tools
from ppt_generator.tools.script.controller import register_script_tools
from ppt_generator.tools.slides.controller import register_slides_tools
from ppt_generator.tools.visual_qa.controller import register_visual_qa_tools

logger = logging.getLogger(__name__)

_LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"
_LOG_MAX_BYTES = 10 * 1024 * 1024
_LOG_BACKUP_COUNT = 2


def create_server() -> FastMCP:
    mcp = FastMCP(
        "ppt-generator",
        instructions=(
            "## LLM Offloading — prepare/ingest handshake\n"
            "This server does NOT call an LLM. Each generation step is split into a "
            "`prepare_*` tool (returns the system/user prompt + a `response_schema`) "
            "and an `ingest_*` tool (validates + post-processes + saves the JSON YOU, "
            "the client, generate). Workflow for a new deck:\n"
            "1. prepare_outline → generate outline JSON (matching response_schema) → ingest_outline.\n"
            "   The outline must be 4-20 slides: Title, Agenda, at least one Body, Closing.\n"
            "   End-to-end deck requests may proceed without a separate outline approval.\n"
            "2. prepare_design_doc_draft → generate DESIGN.md draft JSON → ingest_design_doc_draft "
            '(call ONCE; skip if it returns {"skip": true}).\n'
            "3. For EACH slide (parallelize when supported): prepare_design_slide → generate spec JSON "
            "(matching response_schema) → ingest_design_slide.\n"
            "   Then evaluate content slides with prepare_copy_review → generate → ingest_copy_review "
            "(use the ppt-copy-review skill); regenerate a slide in needs_revision by passing its "
            "revision_feedback to prepare_design_slide, at most twice per slide.\n"
            "4. finalize_design_spec once. Use the ppt-speaker-script skill: "
            "prepare_speaker_script → generate script JSON → ingest_speaker_script, "
            "echoing script_context unchanged. Skip script generation if the user asks to.\n"
            "   Then prepare_deck_review → generate → ingest_deck_review.\n"
            "5. Run read-only Visual QA and apply issue-scoped low-risk visual patches.\n"
            "6. At the stable completion checkpoint export_speaker_script + export_html + export_pptx, open the "
            "HTML in an available browser, and share all artifact paths.\n"
            "## Rules\n"
            "- Always generate JSON that conforms to the `response_schema` returned by prepare_*.\n"
            '- **Adding a slide**: prepare_slide_edit(action="add") → generate → ingest_slide_edit.\n'
            '- **Updating a slide**: prepare_slide_edit(action="update") → generate → ingest_slide_edit.\n'
            "- **Narrow single-element edit**: prepare_modify_component → generate → ingest_modify_component "
            '(imported slides return stage="backfill" first: generate → ingest_backfill → retry).\n'
            "- **Moving/deleting**: move_slide / delete_slide are pure file ops (no generation).\n"
            "- **Speaker notes only**: use ppt-speaker-script and the script prepare/ingest pair; "
            "do not regenerate the slide design. Recheck transitions after content/order changes.\n"
            "- **On-screen copy rubric**: prepare_copy_review → generate → ingest_copy_review "
            "(report-only; cognitive load is also returned by every slide ingest).\n"
            "- **Review**: prepare_review → generate → ingest_review (report-only; regenerate via prepare_slide_edit).\n"
            "- **Visual QA**: capture_slides → "
            "prepare_visual_qa_analysis → generate → ingest_visual_qa_analysis → (if issues) "
            "prepare_visual_qa_fix → generate → ingest_visual_qa_fix → finalize_visual_qa.\n"
            "  If Playwright is unavailable, pass a client-captured PNG as screenshot_path.\n"
            "  Echo prepared_context from prepare_visual_qa_analysis when calling "
            "ingest_visual_qa_analysis; restart analysis if its inputs changed.\n"
            "- During a batch of edits use incremental slide HTML; export both formats once at "
            "the stable completion checkpoint.\n"
            "- Visual patches may change geometry, spacing, typography, color, autofit, and "
            "verified z-order only. Route text/data/structure edits through the appropriate tools. "
            "Reuse existing user authorization; ask only for changes beyond its scope.\n"
            "- Imported projects have no outline: pass title/content_summary inline to prepare_slide_edit.\n"
        ),
    )
    container = DIContainer()
    register_outline_tools(mcp, container.outline_service, container.project_service)
    register_design_tools(
        mcp,
        container.project_service,
        design_service=container.design_service,
        slides_service=container.slides_service,
        review_service=container.review_service,
    )
    register_pptx_tools(mcp, container.export_service, container.project_service)
    register_pptx_import_tools(
        mcp,
        container.import_service,
        container.project_service,
        container.slides_service,
    )
    register_slides_tools(mcp, container.slides_service, container.project_service)
    register_project_tools(mcp, container.project_service)
    register_script_tools(mcp, container.script_service, container.project_service)
    register_visual_qa_tools(
        mcp,
        container.project_service,
        visual_qa_service=container.visual_qa_service,
        slides_service=container.slides_service,
        export_service=container.export_service,
    )
    return mcp


def _debug_file_handler(path: str) -> RotatingFileHandler:
    """디버그 레벨 회전 파일 핸들러를 만든다."""
    handler = RotatingFileHandler(
        path,
        maxBytes=_LOG_MAX_BYTES,
        backupCount=_LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    return handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)

    # File logging (for debugging)
    # PPT_LOG_DIR: directory for per-project log files (e.g. /tmp/ppt-generator/)
    # PPT_LOG_FILE: single log file path (legacy, e.g. /tmp/ppt-generator.log)
    log_dir = os.environ.get("PPT_LOG_DIR")
    log_file = os.environ.get("PPT_LOG_FILE")

    # PPT_LOG_DIR → 프로젝트별 동적 핸들러 (ProjectService에서 처리)
    if log_dir:
        import ppt_generator.tools.project.service as ps

        ps._log_dir = log_dir
        ps._log_fmt = _LOG_FORMAT

        # 서버 전역 로그 (MCP stdio 통신 에러 등 진단용)
        server_log = os.path.join(log_dir, "_server.log")
        os.makedirs(log_dir, exist_ok=True)
        sfh = _debug_file_handler(server_log)
        logging.getLogger().addHandler(sfh)
        # MCP/FastMCP 라이브러리 내부 로그도 캡처
        for lib_logger_name in ("mcp", "fastmcp"):
            lib_logger = logging.getLogger(lib_logger_name)
            lib_logger.setLevel(logging.DEBUG)
            lib_logger.addHandler(sfh)
    elif log_file:
        logging.getLogger().addHandler(_debug_file_handler(log_file))

    try:
        mcp = create_server()
        logger.info("MCP server starting (stdio transport)...")
        mcp.run(transport="stdio")
        logger.info("MCP server exited normally (mcp.run returned).")
    except KeyboardInterrupt:
        logger.info("MCP server interrupted (KeyboardInterrupt).")
    except BrokenPipeError:
        logger.warning("MCP server: client closed stdio pipe (BrokenPipeError).")
    except Exception:
        logger.exception("MCP server crashed unexpectedly")


if __name__ == "__main__":
    main()
