"""슬라이드·덱 검토 응답과 심각도 정합성 검증."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


# rule_id 별 허용 severity. 규칙이 정한 심각도와 다른 issue 는 거부한다.
_DESIGN_REVIEW_RULE_SEVERITIES: dict[str, frozenset[str]] = {
    "font_size_floor": frozenset({"high"}),
    "lr_font_consistency": frozenset({"high", "medium"}),
    "vstack_overlap": frozenset({"high"}),
    "vstack_height_uniformity": frozenset({"medium"}),
    "vstack_gap_uniformity": frozenset({"medium"}),
    "lr_bottom_alignment": frozenset({"medium"}),
    "same_level_overlap": frozenset({"high"}),
    "peer_font_consistency": frozenset({"high", "medium"}),
    "peer_padding_consistency": frozenset({"medium"}),
}


class DesignReviewIssue(BaseModel):
    """Design review에서 발견된 개별 이슈."""

    rule_id: Literal[
        "font_size_floor",
        "lr_font_consistency",
        "vstack_overlap",
        "vstack_height_uniformity",
        "vstack_gap_uniformity",
        "lr_bottom_alignment",
        "same_level_overlap",
        "peer_font_consistency",
        "peer_padding_consistency",
    ]
    severity: Literal["high", "medium"]
    description: str

    @model_validator(mode="after")
    def validate_rule_severity(self) -> "DesignReviewIssue":
        if self.severity not in _DESIGN_REVIEW_RULE_SEVERITIES[self.rule_id]:
            raise ValueError(f"{self.rule_id} does not allow severity {self.severity}")
        return self


class DesignReviewOutput(BaseModel):
    """Design spec 리뷰 결과."""

    has_high_severity: bool
    issues: list[DesignReviewIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def derive_high_severity(self) -> "DesignReviewOutput":
        """검증된 issue 목록에서 high-severity 여부를 계산한다."""
        self.has_high_severity = any(issue.severity == "high" for issue in self.issues)
        return self


class DeckReviewIssue(BaseModel):
    """덱 전체의 근거·서사·반복 문제."""

    issue_type: Literal[
        "unsupported_claim",
        "narrative_gap",
        "duplicate_content",
        "terminology_drift",
        "agenda_mismatch",
        "conclusion_mismatch",
        "time_density",
        "low_value_text",
        "visualizable_text",
    ]
    severity: Literal["high", "medium"]
    slide_indices: list[int] = Field(min_length=1)
    description: str
    suggested_action: str

    @model_validator(mode="after")
    def validate_slide_indices(self) -> "DeckReviewIssue":
        if any(index < 1 for index in self.slide_indices):
            raise ValueError("deck review slide_indices must be 1-based")
        if len(set(self.slide_indices)) != len(self.slide_indices):
            raise ValueError("deck review slide_indices must be unique")
        return self


class DeckReviewOutput(BaseModel):
    """덱 전체 read-only review 응답."""

    has_high_severity: bool
    issues: list[DeckReviewIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def derive_high_severity(self) -> "DeckReviewOutput":
        self.has_high_severity = any(issue.severity == "high" for issue in self.issues)
        return self


class CopyReviewFinding(BaseModel):
    """rubric 점수의 근거 — 대상 문구·요소, 문제, 개선 방향."""

    target: str = Field(min_length=1)
    issue: str = Field(min_length=1)
    suggestion: str = Field(min_length=1)


class CopyReviewSlide(BaseModel):
    """슬라이드 하나의 축 2·3 점수와 사실 보존 게이트 (ADR design/0020)."""

    slide_index: int = Field(ge=1)
    information_value: int = Field(ge=1, le=5)
    information_findings: list[CopyReviewFinding] = Field(default_factory=list)
    visualization_fit: int = Field(ge=1, le=5)
    visualization_findings: list[CopyReviewFinding] = Field(default_factory=list)
    fact_preservation: Literal["pass", "fail"]
    missing_facts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_evidence(self) -> "CopyReviewSlide":
        if self.information_value <= 3 and not self.information_findings:
            raise ValueError(
                f"slide {self.slide_index}: information_value <= 3 needs a finding"
            )
        if self.visualization_fit <= 3 and not self.visualization_findings:
            raise ValueError(
                f"slide {self.slide_index}: visualization_fit <= 3 needs a finding"
            )
        if self.fact_preservation == "fail" and not any(
            fact.strip() for fact in self.missing_facts
        ):
            raise ValueError(
                f"slide {self.slide_index}: fact_preservation fail needs missing_facts"
            )
        return self


class CopyReviewOutput(BaseModel):
    """화면 문구 rubric 평가 응답. 슬라이드마다 한 항목."""

    slides: list[CopyReviewSlide] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_slides(self) -> "CopyReviewOutput":
        indices = [slide.slide_index for slide in self.slides]
        if len(set(indices)) != len(indices):
            raise ValueError("copy review slide_index values must be unique")
        return self
