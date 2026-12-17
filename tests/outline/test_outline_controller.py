"""아웃라인 도구 입력 정규화 테스트."""

from __future__ import annotations

import pytest

from ppt_generator.interfaces.constants import (
    DEFAULT_AUDIENCE_TYPE,
    MAX_NUM_SLIDES,
    MAX_PRESENTATION_MINUTES,
    MIN_NUM_SLIDES,
    MIN_PRESENTATION_MINUTES,
)
from ppt_generator.interfaces.schemas import ProjectMetadata
from ppt_generator.tools.outline.controller import (
    _build_request,
    _request_from_metadata,
)


def _request(**overrides):
    values = {
        "topic": "주제",
        "purpose": "",
        "audience_type": "technical",
        "presentation_minutes": 20,
        "num_slides": 0,
        "presenter_name": "",
        "presenter_title": "",
        "presenter_org": "",
    }
    values.update(overrides)
    return _build_request(**values)


class TestBuildRequest:
    def test_unknown_audience_falls_back_to_default(self) -> None:
        assert _request(audience_type="kids").audience_type == DEFAULT_AUDIENCE_TYPE

    @pytest.mark.parametrize(
        ("minutes", "expected"),
        [(0, MIN_PRESENTATION_MINUTES), (10_000, MAX_PRESENTATION_MINUTES)],
    )
    def test_minutes_are_clamped(self, minutes: int, expected: int) -> None:
        assert _request(presentation_minutes=minutes).presentation_minutes == expected

    def test_auto_slide_count_uses_presentation_time(self) -> None:
        expected = max(MIN_NUM_SLIDES, min(MAX_NUM_SLIDES, 20 // 2 + 2))
        assert _request(presentation_minutes=20, num_slides=0).num_slides == expected

    @pytest.mark.parametrize(
        ("num_slides", "expected"),
        [(1, MIN_NUM_SLIDES), (10_000, MAX_NUM_SLIDES)],
    )
    def test_explicit_slide_count_is_clamped(
        self, num_slides: int, expected: int
    ) -> None:
        assert _request(num_slides=num_slides).num_slides == expected


class TestRequestFromMetadata:
    def test_restores_prepared_request(self) -> None:
        request = _request(
            purpose="설득",
            num_slides=8,
            presenter_name="홍길동",
            presenter_title="SA",
            presenter_org="ACME",
        )
        metadata = ProjectMetadata(
            topic=request.topic,
            num_slides=request.num_slides,
            steps_completed={},
            audience_type=request.audience_type,
            presentation_minutes=request.presentation_minutes,
            purpose=request.purpose,
            presenter_name=request.presenter_name,
            presenter_title=request.presenter_title,
            presenter_org=request.presenter_org,
        )

        assert _request_from_metadata(metadata) == request
