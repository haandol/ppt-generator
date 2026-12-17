"""슬라이드 애니메이션·전환 계약 (slides/0004).

값 범위와 허용 조합을 한 곳에 두고 출력 모델·파서·HTML/PPTX 렌더러가 공유한다.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ppt_generator.interfaces.schemas import (
    PptxAnimation,
    PptxImage,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
    PptxTransition,
)

ANIMATION_EFFECTS = ("appear", "fade", "fly_in", "wipe", "zoom")
DIRECTIONAL_EFFECTS = ("fly_in", "wipe")
DIRECTIONS = ("left", "right", "top", "bottom")
DEFAULT_DIRECTION = {"fly_in": "bottom", "wipe": "left"}
ANIMATION_STEP_MIN, ANIMATION_STEP_MAX = 1, 20
ANIMATION_DURATION_MIN_MS, ANIMATION_DURATION_MAX_MS = 100, 3000
ANIMATION_DEFAULT_DURATION_MS = 500
ANIMATION_DELAY_MIN_MS, ANIMATION_DELAY_MAX_MS = 0, 5000

TRANSITION_EFFECTS = ("none", "fade", "push")
TRANSITION_DEFAULT_DIRECTION = "left"
TRANSITION_DURATION_MIN_MS, TRANSITION_DURATION_MAX_MS = 100, 2000
TRANSITION_DEFAULT_DURATION_MS = 400


def _int_in_range(value: Any, low: int, high: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{label} must be an integer")
    if int(value) != value:
        raise ValueError(f"{label} must be an integer")
    number = int(value)
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return number


def validate_animation(
    effect: Any,
    step: Any,
    direction: Any = None,
    duration_ms: Any = ANIMATION_DEFAULT_DURATION_MS,
    delay_ms: Any = 0,
) -> PptxAnimation:
    """애니메이션 값을 검증하고 기본 direction 을 채운 dataclass 를 반환한다."""
    if effect not in ANIMATION_EFFECTS:
        raise ValueError(f"animation.effect must be one of {list(ANIMATION_EFFECTS)}")
    if effect in DIRECTIONAL_EFFECTS:
        if direction is None:
            direction = DEFAULT_DIRECTION[effect]
        elif direction not in DIRECTIONS:
            raise ValueError(f"animation.direction must be one of {list(DIRECTIONS)}")
    elif direction is not None:
        raise ValueError(
            f"animation.direction is only allowed for {list(DIRECTIONAL_EFFECTS)}"
        )
    return PptxAnimation(
        effect=effect,
        step=_int_in_range(
            step, ANIMATION_STEP_MIN, ANIMATION_STEP_MAX, "animation.step"
        ),
        direction=direction,
        duration_ms=_int_in_range(
            duration_ms,
            ANIMATION_DURATION_MIN_MS,
            ANIMATION_DURATION_MAX_MS,
            "animation.duration_ms",
        ),
        delay_ms=_int_in_range(
            delay_ms,
            ANIMATION_DELAY_MIN_MS,
            ANIMATION_DELAY_MAX_MS,
            "animation.delay_ms",
        ),
    )


def validate_transition(
    effect: Any = "none",
    direction: Any = None,
    duration_ms: Any = TRANSITION_DEFAULT_DURATION_MS,
) -> PptxTransition:
    """전환 값을 검증하고 기본 direction 을 채운 dataclass 를 반환한다."""
    if effect not in TRANSITION_EFFECTS:
        raise ValueError(f"transition.effect must be one of {list(TRANSITION_EFFECTS)}")
    if effect == "push":
        if direction is None:
            direction = TRANSITION_DEFAULT_DIRECTION
        elif direction not in DIRECTIONS:
            raise ValueError(f"transition.direction must be one of {list(DIRECTIONS)}")
    elif direction is not None:
        raise ValueError("transition.direction is only allowed for 'push'")
    return PptxTransition(
        effect=effect,
        direction=direction,
        duration_ms=_int_in_range(
            duration_ms,
            TRANSITION_DURATION_MIN_MS,
            TRANSITION_DURATION_MAX_MS,
            "transition.duration_ms",
        ),
    )


def safe_animation(animation: PptxAnimation | None) -> PptxAnimation | None:
    """렌더 경계 검증: 유효하지 않은 값은 애니메이션 없음으로 취급한다."""
    if animation is None:
        return None
    try:
        return validate_animation(
            animation.effect,
            animation.step,
            animation.direction,
            animation.duration_ms,
            animation.delay_ms,
        )
    except ValueError:
        return None


def safe_transition(transition: PptxTransition | None) -> PptxTransition | None:
    """렌더 경계 검증: 유효하지 않거나 'none' 인 전환은 None 으로 정규화한다."""
    if transition is None:
        return None
    try:
        checked = validate_transition(
            transition.effect, transition.direction, transition.duration_ms
        )
    except ValueError:
        return None
    return None if checked.effect == "none" else checked


def parse_animation(data: Any) -> PptxAnimation | None:
    """저장된 JSON dict 를 읽는다. 손상된 값은 애니메이션 없음으로 둔다."""
    if not isinstance(data, dict):
        return None
    try:
        return validate_animation(
            data.get("effect"),
            data.get("step"),
            data.get("direction"),
            data.get("duration_ms", ANIMATION_DEFAULT_DURATION_MS),
            data.get("delay_ms", 0),
        )
    except ValueError:
        return None


def parse_transition(data: Any) -> PptxTransition | None:
    """저장된 JSON dict 를 읽는다. 손상된 값은 전환 없음으로 둔다."""
    if not isinstance(data, dict):
        return None
    try:
        return validate_transition(
            data.get("effect", "none"),
            data.get("direction"),
            data.get("duration_ms", TRANSITION_DEFAULT_DURATION_MS),
        )
    except ValueError:
        return None


def _elements(
    spec: PptxSlideSpec,
) -> Iterable[PptxTextBox | PptxShape | PptxImage]:
    yield from spec.textboxes
    yield from spec.shapes
    yield from spec.images


def animation_steps(spec: PptxSlideSpec) -> list[int]:
    """슬라이드의 서로 다른 step 값을 재생 순서(오름차순)로 반환한다."""
    steps = {
        animation.step
        for element in _elements(spec)
        if (animation := safe_animation(element.animation))
    }
    return sorted(steps)
