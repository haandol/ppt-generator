"""backfill 검증 헬퍼의 단위 테스트."""

from __future__ import annotations

import logging

import pytest

from ppt_generator.tools.design.backfill import _claim_element_ref


class TestClaimElementRef:
    def test_records_first_claim(self) -> None:
        claimed: dict[int, str] = {}

        _claim_element_ref(
            claimed, node_id="a", kind="shape", index=1, count=2, plural="shapes"
        )

        assert claimed == {1: "a"}

    @pytest.mark.parametrize(
        ("kind", "plural"), [("textbox", "textboxes"), ("shape", "shapes")]
    )
    def test_out_of_range_reports_kind_and_count(
        self, kind: str, plural: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            caplog.at_level(logging.ERROR),
            pytest.raises(
                ValueError,
                match=rf"'a' references {kind}#2 but slide has 2 {plural}$",
            ),
        ):
            _claim_element_ref(
                {}, node_id="a", kind=kind, index=2, count=2, plural=plural
            )

        assert f"{kind}_count=2" in caplog.text

    def test_duplicate_claim_names_both_components(self) -> None:
        with pytest.raises(
            ValueError,
            match=r"textbox#0 is referenced by multiple components: 'a' and 'b'",
        ):
            _claim_element_ref(
                {0: "a"},
                node_id="b",
                kind="textbox",
                index=0,
                count=1,
                plural="textboxes",
            )
