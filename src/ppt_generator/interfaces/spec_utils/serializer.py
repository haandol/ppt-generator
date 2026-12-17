"""PptxSlideSpec 직렬화 유틸리티.

PptxSlideSpec/DesignSpec → JSON 문자열 변환을 담당한다.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

from ppt_generator.interfaces.schemas import DesignSpec, PptxSlideSpec


# 값이 None 이면 키를 제거하는 요소 필드. 기존 스펙 JSON 모양을 그대로 유지한다.
_ELEMENT_KEYS = ("textboxes", "shapes", "images")
_OPTIONAL_ELEMENT_FIELDS = ("z_index", "grid_cell", "animation")


def _strip_image_internals(data: dict) -> None:
    """이미지에서 내부 전용 필드를 제거한다."""
    for img in data.get("images", []):
        img.pop("image_bytes", None)
        if not img.get("image_path"):
            img.pop("image_path", None)
        if img.get("corner_radius_px") is None:
            img.pop("corner_radius_px", None)


def _strip_slide_dict(data: dict) -> None:
    """asdict 결과에서 내부 전용 필드와 비어 있는 선택 필드를 제거한다."""
    _strip_image_internals(data)
    data.pop("background_image_bytes", None)
    if not data.get("background_image_src"):
        data.pop("background_image_src", None)
    for key in _ELEMENT_KEYS:
        for item in data.get(key, []):
            for field_name in _OPTIONAL_ELEMENT_FIELDS:
                if item.get(field_name) is None:
                    item.pop(field_name, None)
    for field_name in ("transition", "grid_plan"):
        if data.get(field_name) is None:
            data.pop(field_name, None)


def slide_spec_to_json(slide_spec: PptxSlideSpec) -> str:
    """단일 PptxSlideSpec을 JSON 문자열로 직렬화."""
    data = asdict(slide_spec)
    _strip_slide_dict(data)
    return json.dumps(data, ensure_ascii=False, indent=2)


def slide_spec_fingerprint(slide_spec: PptxSlideSpec) -> str:
    """편집과 리뷰의 준비 문맥을 기존 슬라이드 JSON 바이트에 결속한다."""
    return hashlib.sha256(slide_spec_to_json(slide_spec).encode("utf-8")).hexdigest()


def design_spec_to_json(design_spec: DesignSpec) -> str:
    """DesignSpec을 JSON 문자열로 직렬화."""
    data = asdict(design_spec)
    for slide in data.get("slides", []):
        _strip_slide_dict(slide)
    return json.dumps(data, ensure_ascii=False, indent=2)
