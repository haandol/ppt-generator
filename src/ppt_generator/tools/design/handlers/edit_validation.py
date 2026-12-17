"""편집 요청 검증과 실패 로깅의 공통 헬퍼."""

from __future__ import annotations

import logging
from typing import NoReturn

logger = logging.getLogger(__name__)


def _raise_validation(tool: str, msg: str, **context: object) -> NoReturn:
    """입력 검증 실패를 로깅하고 ValueError 를 raise."""
    ctx_str = " ".join(f"{k}={v!r}" for k, v in context.items() if v is not None)
    logger.error("%s validation failed: %s | %s", tool, msg, ctx_str)
    raise ValueError(msg)


def _require_slide_in_range(slide_index: int, slide_count: int) -> None:
    """1-based slide_index 가 현재 슬라이드 수 범위 안에 있는지 검증한다."""
    if slide_index < 1 or slide_index > slide_count:
        raise ValueError(
            f"Invalid slide_index: {slide_index} (valid range: 1-{slide_count})"
        )
