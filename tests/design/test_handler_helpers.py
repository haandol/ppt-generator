"""디자인 핸들러가 공유하는 검증·응답 헬퍼의 단위 테스트."""

from __future__ import annotations

import pytest

from ppt_generator.interfaces.schemas import (
    OutlineResponse,
    PptxAnimation,
    PptxShape,
    PptxTextBox,
    SlideOutline,
)
from ppt_generator.interfaces.spec_utils.lint_types import (
    LintResult,
    LintViolation,
    SlideLintResult,
)
from ppt_generator.tools.design.design_doc_md import PageRequest
from ppt_generator.tools.design.handlers.edit_validation import (
    _require_slide_in_range,
)
from ppt_generator.tools.design.handlers.generation import (
    _cross_layer_errors,
    _parse_overflow_json,
    _validate_page_requests,
)
from ppt_generator.tools.design.service import _preserve_element_metadata


class TestRequireSlideInRange:
    @pytest.mark.parametrize("slide_index", [1, 3])
    def test_accepts_existing_slide(self, slide_index: int) -> None:
        _require_slide_in_range(slide_index, 3)

    @pytest.mark.parametrize("slide_index", [0, 4])
    def test_rejects_out_of_range(self, slide_index: int) -> None:
        with pytest.raises(ValueError, match=r"valid range: 1-3"):
            _require_slide_in_range(slide_index, 3)


class TestParseOverflowJson:
    def test_empty_input_returns_empty_list(self) -> None:
        assert _parse_overflow_json("") == []

    def test_list_is_returned(self) -> None:
        assert _parse_overflow_json('[{"title": "a"}]') == [{"title": "a"}]

    def test_non_list_is_ignored(self) -> None:
        assert _parse_overflow_json('{"title": "a"}') == []

    def test_invalid_json_is_ignored(self) -> None:
        assert _parse_overflow_json("[not json") == []


class TestCrossLayerErrors:
    def test_keeps_only_cross_layer_errors(self) -> None:
        def violation(rule: str, severity: str, layer: str) -> LintViolation:
            return LintViolation(
                rule=rule,
                severity=severity,
                message=f"{rule} message",
                element_index=-1,
                element_type="slide",
                layer=layer,
            )

        result = LintResult(
            slides=[
                SlideLintResult(
                    slide_index=1,
                    violations=[
                        violation("cross-error", "error", "cross"),
                        violation("cross-warning", "warning", "cross"),
                        violation("content-error", "error", "content"),
                    ],
                ),
                SlideLintResult(
                    slide_index=2,
                    violations=[violation("second", "error", "cross")],
                ),
            ]
        )

        assert _cross_layer_errors(result) == [
            {"slide_index": 1, "rule": "cross-error", "message": "cross-error message"},
            {"slide_index": 2, "rule": "second", "message": "second message"},
        ]


class TestValidatePageRequests:
    _OUTLINE = OutlineResponse(
        slides=[
            SlideOutline(title="표지", content_summary="", slide_index=0),
            SlideOutline(title="아키텍처", content_summary="", slide_index=1),
        ]
    )

    def test_accepts_unique_exact_requests(self) -> None:
        _validate_page_requests(
            [
                PageRequest(number=1, title="표지", text="a"),
                PageRequest(number=2, title="아키텍처", text="b"),
            ],
            self._OUTLINE,
        )

    @pytest.mark.parametrize(
        "requests",
        [
            [PageRequest(number=None, title="표지", text="")],
            [PageRequest(number=0, title="표지", text="")],
            [PageRequest(number=3, title="표지", text="")],
            [PageRequest(number=2, title="표지", text="")],
            [
                PageRequest(number=1, title="표지", text=""),
                PageRequest(number=1, title="표지", text=""),
            ],
        ],
    )
    def test_rejects_invalid_requests(self, requests: list[PageRequest]) -> None:
        with pytest.raises(ValueError, match="page_requests"):
            _validate_page_requests(requests, self._OUTLINE)


class TestPreserveElementMetadata:
    @staticmethod
    def _existing() -> PptxTextBox:
        return PptxTextBox(
            left_px=0,
            top_px=0,
            width_px=10,
            height_px=10,
            component_id="old",
            z_index=7,
            grid_cell="A1",
            animation=PptxAnimation(effect="fade", step=1),
        )

    def test_copies_link_order_and_existing_animation(self) -> None:
        existing = self._existing()
        regenerated = PptxShape(left_px=1, top_px=2, width_px=3, height_px=4)

        preserved = _preserve_element_metadata(regenerated, existing, "body")

        assert preserved.component_id == "body"
        assert preserved.z_index == 7
        assert preserved.grid_cell == "A1"
        assert preserved.animation == existing.animation
        assert (preserved.left_px, preserved.top_px) == (1, 2)

    def test_keeps_newly_specified_animation(self) -> None:
        new_animation = PptxAnimation(effect="zoom", step=2)
        regenerated = PptxShape(
            left_px=1, top_px=2, width_px=3, height_px=4, animation=new_animation
        )

        preserved = _preserve_element_metadata(regenerated, self._existing(), "body")

        assert preserved.animation == new_animation
