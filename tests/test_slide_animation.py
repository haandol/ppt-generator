"""slides/0004 슬라이드 애니메이션·전환 계약과 페이지 단위 뷰어 테스트."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from pptx import Presentation
from pptx.oxml.ns import qn
from pydantic import ValidationError

from ppt_generator.interfaces.animation import animation_steps
from ppt_generator.interfaces.llm_output_models import (
    AnimationOutput,
    ShapeOutput,
    SimpleSlideSpecOutput,
    TextBoxOutput,
    TransitionOutput,
)
from ppt_generator.interfaces.schemas import (
    DesignSpec,
    PptxAnimation,
    PptxParagraph,
    PptxShape,
    PptxSlideSpec,
    PptxTextBox,
    PptxTextRun,
    PptxTransition,
)
from ppt_generator.interfaces.spec_utils import (
    parse_slide_spec_json,
    slide_spec_to_json,
)
from ppt_generator.tools.pptx.service import ExportService
from ppt_generator.tools.slides.html_renderer import spec_to_html_section
from ppt_generator.tools.slides.service import SlidesService
from ppt_generator.tools.visual_qa.service import _apply_visual_patch
from ppt_generator.interfaces.output_models.visual_qa import VisualQAPatchOperation

_P14_DUR = "{http://schemas.microsoft.com/office/powerpoint/2010/main}dur"


def _textbox(text: str, left: float, animation: PptxAnimation | None = None):
    return PptxTextBox(
        left_px=left,
        top_px=200,
        width_px=240,
        height_px=60,
        paragraphs=[PptxParagraph(runs=[PptxTextRun(text=text, font_size_pt=18)])],
        animation=animation,
    )


def _animated_spec() -> PptxSlideSpec:
    """step 1: 도형(fade) + 텍스트(wipe, 지연), step 3: 텍스트(fly_in), 제목은 정적."""
    return PptxSlideSpec(
        background_color="#101820",
        textboxes=[
            _textbox("Title", 64),
            _textbox(
                "Request",
                360,
                PptxAnimation(effect="wipe", step=1, direction="left", delay_ms=200),
            ),
            _textbox(
                "Response",
                700,
                PptxAnimation(
                    effect="fly_in", step=3, direction="right", duration_ms=800
                ),
            ),
        ],
        shapes=[
            PptxShape(
                left_px=340,
                top_px=180,
                width_px=300,
                height_px=120,
                fill_color="#22446A",
                animation=PptxAnimation(effect="fade", step=1, duration_ms=600),
            )
        ],
        transition=PptxTransition(effect="push", direction="right", duration_ms=600),
    )


def _export(tmp_path, spec: PptxSlideSpec):
    response = ExportService().export_from_design_spec(
        DesignSpec(slides=[spec]), output_dir=tmp_path, bg_image_policy="none"
    )
    return Presentation(response.pptx_path).slides[0]


class TestAnimationContract:
    def test_round_trip_preserves_values(self):
        spec = _animated_spec()
        restored = parse_slide_spec_json(slide_spec_to_json(spec))

        assert restored.transition == spec.transition
        assert [tb.animation for tb in restored.textboxes] == [
            tb.animation for tb in spec.textboxes
        ]
        assert restored.shapes[0].animation == spec.shapes[0].animation

    def test_output_models_convert_and_fill_default_direction(self):
        slide = SimpleSlideSpecOutput(
            grid_layout=None,
            cell_assignment=None,
            textboxes=[
                TextBoxOutput(
                    left_px=10,
                    top_px=10,
                    width_px=100,
                    height_px=40,
                    animation=AnimationOutput(effect="fly_in", step=2),
                )
            ],
            shapes=[
                ShapeOutput(
                    left_px=0,
                    top_px=0,
                    width_px=50,
                    height_px=50,
                    animation=AnimationOutput(effect="wipe", step=1, delay_ms=150),
                )
            ],
            transition=TransitionOutput(effect="fade", duration_ms=300),
        ).to_dataclass()

        assert slide.textboxes[0].animation == PptxAnimation(
            effect="fly_in", step=2, direction="bottom"
        )
        assert slide.shapes[0].animation == PptxAnimation(
            effect="wipe", step=1, direction="left", delay_ms=150
        )
        assert slide.transition == PptxTransition(effect="fade", duration_ms=300)

    def test_transition_none_is_stored_as_absent(self):
        slide = SimpleSlideSpecOutput(
            grid_layout=None,
            cell_assignment=None,
            transition=TransitionOutput(effect="none"),
        ).to_dataclass()
        assert slide.transition is None

    @pytest.mark.parametrize(
        "payload",
        [
            {"effect": "fade", "step": 0},
            {"effect": "fade", "step": 21},
            {"effect": "fade", "step": 1, "duration_ms": 99},
            {"effect": "fade", "step": 1, "duration_ms": 3001},
            {"effect": "fade", "step": 1, "delay_ms": 5001},
            {"effect": "fade", "step": 1, "direction": "left"},
            {"effect": "spin", "step": 1},
            {"effect": "wipe", "step": 1, "direction": "diagonal"},
        ],
    )
    def test_invalid_animation_is_rejected(self, payload):
        with pytest.raises(ValidationError):
            AnimationOutput.model_validate(payload)

    @pytest.mark.parametrize(
        "payload",
        [
            {"effect": "fade", "direction": "left"},
            {"effect": "push", "duration_ms": 2001},
            {"effect": "dissolve"},
        ],
    )
    def test_invalid_transition_is_rejected(self, payload):
        with pytest.raises(ValidationError):
            TransitionOutput.model_validate(payload)

    def test_steps_are_distinct_sorted_values(self):
        assert animation_steps(_animated_spec()) == [1, 3]

    def test_spec_without_animation_serializes_like_before(self):
        spec = replace(
            _animated_spec(),
            textboxes=[_textbox("Static", 64)],
            shapes=[],
            transition=None,
        )
        data = json.loads(slide_spec_to_json(spec))
        assert "transition" not in data
        assert "animation" not in data["textboxes"][0]


class TestPptxTiming:
    def test_each_step_is_one_click_with_matching_effects(self, tmp_path):
        slide = _export(tmp_path, _animated_spec())
        timing = slide._element.find(qn("p:timing"))
        assert timing is not None

        main_seq = timing.find(".//" + qn("p:cTn") + "[@nodeType='mainSeq']")
        clicks = main_seq.find(qn("p:childTnLst")).findall(qn("p:par"))
        assert len(clicks) == 2

        effects = [
            ctn for ctn in timing.iter(qn("p:cTn")) if ctn.get("presetClass") == "entr"
        ]
        summary = [
            (ctn.get("nodeType"), ctn.get("presetID"), ctn.get("presetSubtype"))
            for ctn in effects
        ]
        # step 1: 도형이 클릭으로, 텍스트가 함께. step 3: 오른쪽에서 fly_in.
        assert summary == [
            ("clickEffect", "10", "0"),
            ("withEffect", "22", "8"),
            ("clickEffect", "2", "2"),
        ]
        delays = [
            ctn.find(qn("p:stCondLst")).find(qn("p:cond")).get("delay")
            for ctn in effects
        ]
        assert delays == ["0", "200", "0"]

        xml = slide._element.xml
        assert 'filter="wipe(right)"' in xml
        assert 'dur="600"' in xml and 'dur="800"' in xml
        assert 'strVal val="1+#ppt_w/2"' in xml

        spids = {int(tgt.get("spid")) for tgt in timing.iter(qn("p:spTgt"))}
        shape_ids = {shape.shape_id: shape for shape in slide.shapes}
        assert {shape_ids[spid].text_frame.text for spid in spids} == {
            "",
            "Request",
            "Response",
        }

    def test_transition_records_effect_direction_and_duration(self, tmp_path):
        slide = _export(tmp_path, _animated_spec())
        transitions = list(slide._element.iter(qn("p:transition")))
        assert transitions
        assert transitions[0].get(_P14_DUR) == "600"
        push = transitions[0].find(qn("p:push"))
        assert push is not None and push.get("dir") == "l"

    def test_no_animation_adds_no_timing(self, tmp_path):
        spec = replace(
            _animated_spec(),
            textboxes=[_textbox("Static", 64)],
            shapes=[],
            transition=None,
        )
        slide = _export(tmp_path, spec)
        assert slide._element.find(qn("p:timing")) is None
        assert not list(slide._element.iter(qn("p:transition")))


class TestHtmlBuild:
    def test_section_carries_animation_and_transition_data(self):
        html = spec_to_html_section(0, _animated_spec())

        assert 'data-steps="2"' in html
        assert 'data-transition="push"' in html
        assert 'data-transition-direction="right"' in html
        assert 'data-transition-duration="600"' in html
        assert (
            'data-anim-effect="wipe" data-anim-step="1" data-anim-direction="left"'
            ' data-anim-duration="500" data-anim-delay="200"'
        ) in html
        assert 'data-anim-effect="fade" data-anim-step="1"' in html
        assert 'data-anim-effect="fly_in" data-anim-step="3"' in html
        assert html.count('class="ppt-anim"') == 3

    def test_standalone_slide_shows_final_state(self):
        response = SlidesService().generate_from_design_spec(
            DesignSpec(slides=[_animated_spec()])
        )
        slide_html = response.slide_htmls[0]

        # 정지 상태 마크업에는 숨김 클래스가 없고, 숨김은 #build 에서만 적용된다.
        assert (
            "ppt-hidden"
            not in re.sub(r"<script>.*?</script>", "", slide_html, flags=re.S).split(
                "</style>"
            )[1]
        )
        assert "location.hash !== '#build'" in slide_html

    def test_container_knows_click_counts_and_transitions(self):
        static = replace(
            _animated_spec(),
            textboxes=[_textbox("Static", 64)],
            shapes=[],
            transition=None,
        )
        response = SlidesService().generate_from_design_spec(
            DesignSpec(slides=[_animated_spec(), static])
        )
        container = response.container_html

        assert (
            '<div class="slide" data-index="1" data-steps="2" data-transition="push"'
            in container
        )
        assert '<div class="slide" data-index="2" data-steps="0">' in container
        assert 'src="slides/slide_01.html#build" data-src="slides/slide_01.html"' in (
            container
        )

    def test_invalid_stored_animation_is_not_rendered(self):
        broken = replace(
            _animated_spec(),
            textboxes=[
                _textbox(
                    "Bad",
                    64,
                    PptxAnimation(effect="fade", step=1, direction="left"),
                )
            ],
            shapes=[],
            transition=PptxTransition(effect="push", direction="sideways"),
        )
        html = spec_to_html_section(0, broken)
        assert "ppt-anim" not in html
        assert "data-transition" not in html
        assert 'data-steps="0"' in html


class TestVisualPatchPreservesMotion:
    def test_geometry_patch_keeps_animation_and_transition(self):
        spec = _animated_spec()
        patched = _apply_visual_patch(
            spec,
            [
                VisualQAPatchOperation(
                    element_type="textbox",
                    element_index=1,
                    field="width_px",
                    value=260,
                )
            ],
            [
                {
                    "issue_type": "text_truncation",
                    "element_type": "textbox",
                    "element_index": 1,
                }
            ],
        )
        assert patched.textboxes[1].width_px == 260
        assert patched.textboxes[1].animation == spec.textboxes[1].animation
        assert patched.transition == spec.transition


def _launch_browser(playwright):
    for options in ({}, {"channel": "chrome"}):
        try:
            return playwright.chromium.launch(**options)
        except Exception:  # noqa: BLE001 — 브라우저 미설치 환경은 건너뛴다
            continue
    return None


class TestPagedViewerInBrowser:
    """ADR 관찰 기준 6: 뷰어의 step·슬라이드 진행, 해시, 개요 모드."""

    @pytest.fixture
    def deck_dir(self, tmp_path):
        static = replace(
            _animated_spec(),
            textboxes=[_textbox("Static", 64)],
            shapes=[],
            transition=None,
        )
        response = SlidesService().generate_from_design_spec(
            DesignSpec(slides=[_animated_spec(), static, _animated_spec()])
        )
        (tmp_path / "slides").mkdir()
        for index, html in enumerate(response.slide_htmls):
            (tmp_path / "slides" / f"slide_{index + 1:02d}.html").write_text(html)
        (tmp_path / "slides.html").write_text(response.container_html)
        return tmp_path

    def test_navigation_steps_slides_hash_and_overview(self, deck_dir):
        sync_api = pytest.importorskip("playwright.sync_api")
        with sync_api.sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            if browser is None:
                pytest.skip("no Chromium or Chrome available")
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.emulate_media(reduced_motion="reduce")
            page.goto(f"file://{deck_dir}/slides.html")
            page.wait_for_function("document.getElementById('counter').textContent")
            first = next(
                f for f in page.frames if f.url.endswith("slide_01.html#build")
            )

            def hidden():
                return first.evaluate(
                    "() => Array.from(document.querySelectorAll('.ppt-anim'))"
                    ".map(e => e.classList.contains('ppt-hidden'))"
                )

            first.wait_for_function(
                "document.querySelectorAll('.ppt-anim.ppt-hidden').length === 3"
            )
            assert page.inner_text("#counter").startswith("1 / 3")

            page.keyboard.press("ArrowRight")
            first.wait_for_function(
                "document.querySelectorAll('.ppt-anim.ppt-hidden').length === 1"
            )
            assert hidden() == [False, False, True]
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowRight")
            page.wait_for_function("location.hash === '#2'")

            page.keyboard.press("ArrowLeft")
            page.wait_for_function("location.hash === '#1'")
            first.wait_for_function(
                "document.querySelectorAll('.ppt-anim.ppt-hidden').length === 0"
            )
            page.keyboard.press("ArrowLeft")
            first.wait_for_function(
                "document.querySelectorAll('.ppt-anim.ppt-hidden').length === 1"
            )

            page.keyboard.press("o")
            assert page.locator(".thumb").count() == 3
            page.locator(".thumb").nth(2).click()
            page.wait_for_function("location.hash === '#3'")
            assert not page.is_visible("#overview")

            page.goto(f"file://{deck_dir}/slides.html#99")
            page.reload()
            page.wait_for_function("location.hash === '#3'")

            solo = browser.new_page()
            solo.goto(f"file://{deck_dir}/slides/slide_01.html")
            assert solo.locator(".ppt-anim.ppt-hidden").count() == 0
            browser.close()
