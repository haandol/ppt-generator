"""화면 문구·시각화 원칙(design/0018) 프롬프트 효과 eval.

baseline 소스(예: 변경 전 커밋 worktree)와 candidate 소스의 prepare 프롬프트로 같은
케이스를 생성하고, 결정적 지표, 화면 문구 rubric(design/0020) 점수와 렌더 스크린샷 기반
블라인드 pairwise judge로 비교한다. --loop 는 rubric 생성 루프를 재현한 조건을 더한다.
서버 본체는 모델을 호출하지 않으므로 이 스크립트가 클라이언트 역할을 대신한다.

사용법 (Bedrock 자격 증명 필요):
    git worktree add /tmp/ppt-baseline <baseline-commit>
    uv run --group visual-qa --with boto3 python evals/on_screen_copy/run_eval.py run \\
        --baseline-src /tmp/ppt-baseline/src --reps 3
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CASES_PATH = Path(__file__).with_name("cases.json")
DEFAULT_MODEL = "us.anthropic.claude-sonnet-5-5"
DEFAULT_JUDGE = "us.anthropic.claude-opus-5-5"
# 클라이언트가 검증 오류를 받아 다시 생성하는 루프를 재현한다.
MAX_ATTEMPTS = 3
# candidate 결과를 rubric 생성 루프(ADR design/0020)로 다시 다듬은 조건
LOOP_CONDITION = "candidate_loop"
VISUAL_KEYWORDS = (
    "막대",
    "차트",
    "그래프",
    "전후",
    "대비",
    "화살표",
    "흐름",
    "타임라인",
    "도넛",
    "비율",
    "게이지",
    "다이어그램",
    "bar",
    "chart",
    "arrow",
    "flow",
    "timeline",
    "diagram",
)

JUDGE_PROMPT = """You compare two renderings (A and B) of the same presentation slide.
Both were generated from this source content:

<source>
{source}
</source>

Judge only how well each slide spends the audience's attention:
1. Visible text that carries no distinguishing information or does not help grasp the
   slide's core message (vague ranges, truisms, restated titles, meta text) counts against it.
2. Information with a visual form (compared quantities, order/flow, part-to-whole,
   timeline) should be shown with visual structure rather than explained in sentences.
3. Facts the core message needs (numbers, units, conditions, limits) must remain.
   Losing them, or inventing relationships/data, counts strongly against it.
Ignore color taste and minor alignment. Return only JSON:
{{"winner": "A" | "B" | "tie", "reason": "<one sentence>"}}"""


# ---------------------------------------------------------------------------
# prepare: 지정한 소스 트리의 ppt_generator 로 프롬프트를 조립한다 (subprocess 에서 실행)
# ---------------------------------------------------------------------------


def cmd_prepare(cases_path: Path) -> None:
    import ppt_generator
    from ppt_generator.interfaces.schemas import OutlineRequest, SlideOutline
    from ppt_generator.tools.design.service import DesignService
    from ppt_generator.tools.outline.service import OutlineService

    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    tasks: dict[str, Any] = {
        "package": ppt_generator.__file__,
        "design": {},
        "outline": {},
    }
    for case in cases["design"]:
        task = DesignService().prepare_slide(
            SlideOutline(slide_type="content", **case["outline"]),
            slide_index=3,
            total_slides=8,
        )
        tasks["design"][case["id"]] = task
    for case in cases["outline"]:
        tasks["outline"][case["id"]] = OutlineService().prepare(
            OutlineRequest(**case["request"])
        )
    json.dump(tasks, sys.stdout, ensure_ascii=False)


def load_tasks(src: Path, cases_path: Path) -> dict[str, Any]:
    env = dict(os.environ, PYTHONPATH=str(src))
    out = subprocess.run(
        [sys.executable, __file__, "prepare", "--cases", str(cases_path)],
        env=env,
        cwd="/",
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    tasks = json.loads(out)
    if not tasks["package"].startswith(str(src)):
        raise RuntimeError(f"{src} 대신 {tasks['package']} 를 import 했다")
    return tasks


# ---------------------------------------------------------------------------
# 생성: Bedrock converse — 검증 실패 시 오류를 돌려주고 한 번 재시도
# ---------------------------------------------------------------------------


class Bedrock:
    def __init__(self, region: str) -> None:
        import boto3
        from botocore.config import Config

        self.client = boto3.client(
            "bedrock-runtime",
            region_name=region,
            config=Config(read_timeout=600, retries={"mode": "adaptive"}),
        )

    def converse(
        self,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 16000,
    ) -> tuple[str, dict[str, int]]:
        kwargs: dict[str, Any] = {
            "modelId": model,
            "messages": messages,
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if system:
            kwargs["system"] = [{"text": system}]
        response = self.client.converse(**kwargs)
        blocks = response["output"]["message"]["content"]
        text = "".join(block.get("text", "") for block in blocks)
        return text, response["usage"]


def _task_user_text(task: dict[str, Any]) -> str:
    schema = json.dumps(task["response_schema"], ensure_ascii=False)
    return (
        f"{task['user_prompt']}\n\n<response_schema>\n{schema}\n</response_schema>\n"
        "Return only the JSON object that matches response_schema."
    )


def generate(
    llm: Bedrock,
    model: str,
    task: dict[str, Any],
    validate: Any,
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": _task_user_text(task)}]}
    ]
    errors: list[str] = []
    started = time.time()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        text, usage = llm.converse(model, task["system_prompt"], messages)
        try:
            parsed = validate(text)
            return {
                "valid": True,
                "attempts": attempt,
                "raw": text,
                "parsed": parsed,
                "errors": errors,
                "usage": usage,
                "seconds": round(time.time() - started, 1),
            }
        except Exception as exc:  # noqa: BLE001 — 클라이언트 재시도 루프 재현
            errors.append(str(exc)[:2000])
            messages += [
                {"role": "assistant", "content": [{"text": text}]},
                {
                    "role": "user",
                    "content": [
                        {
                            "text": "Validation failed:\n"
                            f"{str(exc)[:2000]}\nReturn the corrected full JSON only."
                        }
                    ],
                },
            ]
    return {"valid": False, "attempts": MAX_ATTEMPTS, "raw": text, "errors": errors}


# ---------------------------------------------------------------------------
# 채점
# ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"[\s,]", "", text).lower()


def _paragraph_texts(paragraphs: list[Any]) -> list[str]:
    return ["".join(run.text for run in p.runs) for p in paragraphs]


def visible_items(spec: Any) -> list[str]:
    items: list[str] = []
    for tb in spec.textboxes:
        items += _paragraph_texts(tb.paragraphs)
    for shape in spec.shapes:
        if shape.paragraphs:
            items += _paragraph_texts(shape.paragraphs)
        elif shape.text:
            items += shape.text.split("\n")
    return [item.strip() for item in items if item.strip()]


def text_metrics(text: str, filler: list[str], keep: list[str]) -> dict[str, Any]:
    flat = re.sub(r"\s+", " ", text)
    filler_hits = [p for p in filler if re.search(p, flat)]
    normalized = _norm(text)
    kept = [k for k in keep if _norm(k) in normalized]
    return {
        "filler_hits": len(filler_hits),
        "filler_matched": filler_hits,
        "keep_recall": len(kept) / len(keep),
        "missing": [k for k in keep if k not in kept],
    }


def design_metrics(spec: Any, case: dict[str, Any]) -> dict[str, Any]:
    from ppt_generator.interfaces.spec_utils.cognitive_load import (
        compute_cognitive_load,
    )

    items = visible_items(spec)
    text = "\n".join(items)
    metrics = text_metrics(text, case["filler"], case["keep"])
    load = compute_cognitive_load(spec)
    metrics.update(
        {
            # rubric 축 1 (ADR design/0020) — 결정적 인지부하 점수
            "load_score": load.score,
            "load_index": load.index,
            "reading_units": load.reading_units,
            "visible_chars": len(re.sub(r"\s", "", text)),
            "text_items": len(items),
            "long_items": sum(1 for item in items if len(item) >= 30),
            "lines": sum(1 for s in spec.shapes if s.shape_type == "line"),
            "block_shapes": sum(1 for s in spec.shapes if s.shape_type != "line"),
            "textboxes": len(spec.textboxes),
        }
    )
    return metrics


def outline_metrics(outline: Any, case: dict[str, Any]) -> dict[str, Any]:
    slides = outline.slides
    text = "\n".join(f"{s.title}\n{s.content_summary}" for s in slides)
    metrics = text_metrics(text, case["filler"], case["keep"])
    body = [
        s for s in slides if s.slide_type == "content" and s.component_hint != "agenda"
    ]
    metrics.update(
        {
            "slides": len(slides),
            "body_slides": len(body),
            "body_bullets": sum(1 for s in body if s.component_hint == "bullets"),
            "body_visual_plans": sum(
                1
                for s in body
                if any(k in s.layout_plan.lower() for k in VISUAL_KEYWORDS)
            ),
            "hints": [s.component_hint for s in slides],
        }
    )
    return metrics


# ---------------------------------------------------------------------------
# 렌더 + judge
# ---------------------------------------------------------------------------


def render_png(
    specs: dict[str, Any], out_dir: Path, executable: str | None
) -> dict[str, Path]:
    from playwright.sync_api import sync_playwright

    from ppt_generator.tools.slides.service import SlidesService

    paths: dict[str, Path] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        for key, spec in specs.items():
            html_path = out_dir / f"{key}.html"
            html_path.write_text(
                SlidesService.render_single_slide_html(1, spec), encoding="utf-8"
            )
            page.goto(f"file://{html_path}")
            page.wait_for_load_state("networkidle")
            png = out_dir / f"{key}.png"
            page.screenshot(path=str(png))
            paths[key] = png
        browser.close()
    return paths


def judge_pair(
    llm: Bedrock, model: str, source: str, first: Path, second: Path
) -> dict[str, str]:
    def image(path: Path) -> dict[str, Any]:
        return {"image": {"format": "png", "source": {"bytes": path.read_bytes()}}}

    content = [
        {"text": JUDGE_PROMPT.format(source=source)},
        {"text": "Slide A:"},
        image(first),
        {"text": "Slide B:"},
        image(second),
    ]
    text, _ = llm.converse(
        model, "", [{"role": "user", "content": content}], max_tokens=400
    )
    match = re.search(r"\{.*\}", text, re.S)
    data = json.loads(match.group(0)) if match else {}
    winner = data.get("winner", "tie")
    return {
        "winner": winner if winner in ("A", "B") else "tie",
        "reason": data.get("reason", text),
    }


def _case_outline(case: dict[str, Any]) -> Any:
    from ppt_generator.interfaces.schemas import SlideOutline

    return SlideOutline(slide_type="content", **case["outline"])


def rubric_review(
    llm: Bedrock, model: str, spec: Any, case: dict[str, Any]
) -> dict[str, Any]:
    """rubric 축 2·3과 사실 보존 게이트를 서버와 같은 prepare/ingest 경로로 판단한다."""
    from ppt_generator.tools.design import copy_review

    task = copy_review.prepare(
        [copy_review.build_slide_input(3, spec, _case_outline(case))]
    )
    result = generate(llm, model, task, copy_review.ingest)
    if not result["valid"]:
        return {"valid": False, "errors": result["errors"]}
    return {"valid": True, "review": result["parsed"].slides[0]}


def rubric_metrics(spec: Any, review: Any | None) -> dict[str, Any]:
    from ppt_generator.interfaces.spec_utils.cognitive_load import (
        compute_cognitive_load,
    )
    from ppt_generator.tools.design import copy_review

    reasons = copy_review.revision_reasons(review, compute_cognitive_load(spec))
    metrics: dict[str, Any] = {
        "needs_revision": int(bool(reasons)),
        "revision_reasons": reasons,
    }
    if review is not None:
        metrics.update(
            {
                "info_value": review.information_value,
                "viz_fit": review.visualization_fit,
                "fact_pass": int(review.fact_preservation == "pass"),
                "rubric": review.model_dump(),
            }
        )
    return metrics


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------


@dataclass
class Sample:
    kind: str
    case_id: str
    condition: str
    rep: int
    result: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    review: Any = None
    # candidate_loop: rubric 미달로 다시 생성한 횟수
    rounds: int = 0


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 3) if values else float("nan")


def cmd_run(args: argparse.Namespace) -> None:
    from ppt_generator.tools.design.service import DesignService
    from ppt_generator.tools.outline.service import OutlineService

    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    design_cases = {c["id"]: c for c in cases["design"]}
    outline_cases = {c["id"]: c for c in cases["outline"]}
    conditions = {
        "baseline": load_tasks(args.baseline_src.resolve(), args.cases),
        "candidate": load_tasks(args.candidate_src.resolve(), args.cases),
    }
    out_dir = args.out or ROOT / "output" / "evals" / time.strftime(
        "on_screen_copy-%Y%m%d-%H%M%S"
    )
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    llm = Bedrock(args.region)
    design = DesignService()
    outline_service = OutlineService()

    def validate_design(text: str) -> Any:
        spec, _ = design.ingest_slide(text, "content")
        return spec

    if args.loop and args.candidate_src.resolve() != (ROOT / "src").resolve():
        # 루프 재생성은 이 프로세스의 prepare_slide(review_feedback=…)로 만든다.
        raise SystemExit("--loop needs --candidate-src to be this repository's src")
    if args.loop and args.skip_rubric:
        raise SystemExit("--loop needs the rubric judge; drop --skip-rubric")

    reused: dict[tuple[str, str, str, int], str] = {}
    reused_rounds: dict[tuple[str, str, str, int], int] = {}
    if args.reuse_generations:
        for item in json.loads(args.reuse_generations.read_text(encoding="utf-8")):
            key = (item["kind"], item["case"], item["condition"], item["rep"])
            reused[key] = item["raw"]
            reused_rounds[key] = item.get("rounds", 0)

    # 재사용 모드에서는 저장된 루프 최종 결과를 다른 조건처럼 다시 검증만 한다.
    generated_conditions = list(conditions)
    if args.loop and reused:
        generated_conditions.append(LOOP_CONDITION)

    samples: list[Sample] = []
    for condition in generated_conditions:
        for rep in range(args.reps):
            for case_id in design_cases:
                if not args.only or case_id in args.only:
                    samples.append(Sample("design", case_id, condition, rep))
            if not args.skip_outline and condition in conditions:
                for case_id in outline_cases:
                    samples.append(Sample("outline", case_id, condition, rep))

    def rescore(sample: Sample, validate: Any) -> dict[str, Any]:
        key = (sample.kind, sample.case_id, sample.condition, sample.rep)
        raw = reused[key]
        sample.rounds = reused_rounds.get(key, 0)
        try:
            return {"valid": True, "raw": raw, "parsed": validate(raw), "errors": []}
        except Exception as exc:  # noqa: BLE001 — 저장된 최종 응답의 검증 실패 기록
            return {"valid": False, "raw": raw, "errors": [str(exc)[:2000]]}

    def run_sample(sample: Sample) -> Sample:
        if reused:
            if sample.kind == "design":
                sample.result = rescore(sample, validate_design)
            else:
                from ppt_generator.interfaces.schemas import OutlineRequest

                request = OutlineRequest(**outline_cases[sample.case_id]["request"])
                sample.result = rescore(
                    sample, lambda text: outline_service.ingest(text, request)
                )
            return sample
        task = conditions[sample.condition][sample.kind][sample.case_id]
        if sample.kind == "design":
            sample.result = generate(llm, args.model, task, validate_design)
        else:
            from ppt_generator.interfaces.schemas import OutlineRequest

            request = OutlineRequest(**outline_cases[sample.case_id]["request"])
            sample.result = generate(
                llm,
                args.model,
                task,
                lambda text: outline_service.ingest(text, request),
            )
        print(
            f"[{sample.condition}] {sample.kind}:{sample.case_id}#{sample.rep} "
            f"valid={sample.result['valid']}",
            flush=True,
        )
        return sample

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        samples = list(pool.map(run_sample, samples))

    def save_generations() -> None:
        # 렌더·judge 가 실패해도 --reuse-generations 로 다시 채점할 수 있게 먼저 저장한다.
        (out_dir / "generations.json").write_text(
            json.dumps(
                [
                    {
                        "kind": s.kind,
                        "case": s.case_id,
                        "condition": s.condition,
                        "rep": s.rep,
                        "rounds": s.rounds,
                        "raw": s.result.get("raw"),
                    }
                    for s in samples
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    save_generations()

    def review_sample(sample: Sample) -> Sample:
        if args.skip_rubric or sample.kind != "design" or not sample.result["valid"]:
            return sample
        judged = rubric_review(
            llm, args.judge_model, sample.result["parsed"], design_cases[sample.case_id]
        )
        sample.review = judged.get("review")
        if not judged["valid"]:
            sample.result["rubric_errors"] = judged["errors"]
        return sample

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        samples = list(pool.map(review_sample, samples))

    if args.loop and not reused:
        from ppt_generator.interfaces.constants import COPY_REVIEW_MAX_REVISIONS
        from ppt_generator.interfaces.spec_utils.cognitive_load import (
            compute_cognitive_load,
        )
        from ppt_generator.tools.design import copy_review

        def run_loop(start: Sample) -> Sample:
            """ppt-design 생성 루프를 재현한다: rubric 미달이면 피드백과 함께 다시 생성."""
            loop = Sample("design", start.case_id, LOOP_CONDITION, start.rep)
            loop.result, loop.review = start.result, start.review
            outline = _case_outline(design_cases[start.case_id])
            while loop.result["valid"] and loop.rounds < COPY_REVIEW_MAX_REVISIONS:
                spec = loop.result["parsed"]
                load = compute_cognitive_load(spec)
                if not copy_review.revision_reasons(loop.review, load):
                    break
                feedback = copy_review.format_revision_feedback(loop.review, load)
                task = design.prepare_slide(
                    outline,
                    slide_index=3,
                    total_slides=8,
                    review_feedback=copy_review.wrap_revision_feedback(feedback),
                )
                regenerated = generate(llm, args.model, task, validate_design)
                loop.rounds += 1
                if not regenerated["valid"]:
                    break
                judged = rubric_review(
                    llm,
                    args.judge_model,
                    regenerated["parsed"],
                    design_cases[start.case_id],
                )
                if not judged["valid"]:
                    break
                loop.result, loop.review = regenerated, judged["review"]
            print(
                f"[{LOOP_CONDITION}] design:{loop.case_id}#{loop.rep} "
                f"rounds={loop.rounds}",
                flush=True,
            )
            return loop

        starts = [
            s for s in samples if s.kind == "design" and s.condition == "candidate"
        ]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            samples += list(pool.map(run_loop, starts))
        save_generations()

    specs: dict[str, Any] = {}
    for s in samples:
        if not s.result["valid"]:
            continue
        parsed = s.result["parsed"]
        if s.kind == "design":
            s.metrics = design_metrics(parsed, design_cases[s.case_id])
            if not args.skip_rubric:
                s.metrics.update(rubric_metrics(parsed, s.review))
            s.metrics["rounds"] = s.rounds
            specs[f"{s.case_id}-{s.condition}-{s.rep}"] = parsed
        else:
            s.metrics = outline_metrics(parsed, outline_cases[s.case_id])

    pngs = render_png(specs, out_dir, args.chromium) if specs else {}

    # 각 도전 조건을 baseline 과 블라인드로 비교한다 (양쪽 순서 모두).
    challengers = ("candidate", LOOP_CONDITION)
    judge_jobs = []
    for case_id, case in design_cases.items():
        for rep in range(args.reps):
            base = pngs.get(f"{case_id}-baseline-{rep}")
            source = json.dumps(case["outline"], ensure_ascii=False)
            for challenger in challengers:
                other = pngs.get(f"{case_id}-{challenger}-{rep}")
                if not base or not other:
                    continue
                judge_jobs.append((case_id, rep, challenger, True, source, other, base))
                judge_jobs.append(
                    (case_id, rep, challenger, False, source, base, other)
                )

    def run_judge(job: tuple) -> dict[str, Any]:
        case_id, rep, challenger, challenger_first, source, first, second = job
        verdict = judge_pair(llm, args.judge_model, source, first, second)
        winner = verdict["winner"]
        if winner == "tie":
            preferred = "tie"
        elif (winner == "A") == challenger_first:
            preferred = "challenger"
        else:
            preferred = "baseline"
        return {
            "case": case_id,
            "rep": rep,
            "challenger": challenger,
            "order": "challenger_first" if challenger_first else "baseline_first",
            "preferred": preferred,
            **verdict,
        }

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        judgments = list(pool.map(run_judge, judge_jobs))

    report = summarize(samples, judgments, design_cases, args)
    (out_dir / "results.json").write_text(
        json.dumps(
            {
                "args": {k: str(v) for k, v in vars(args).items()},
                "samples": [
                    {
                        "kind": s.kind,
                        "case": s.case_id,
                        "condition": s.condition,
                        "rep": s.rep,
                        "valid": s.result.get("valid"),
                        "attempts": s.result.get("attempts"),
                        "errors": s.result.get("errors"),
                        "usage": s.result.get("usage"),
                        "rubric_errors": s.result.get("rubric_errors"),
                        "metrics": s.metrics,
                        "raw": s.result.get("raw"),
                    }
                    for s in samples
                ],
                "judgments": judgments,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "summary.md").write_text(report, encoding="utf-8")
    print(report)
    print(f"\nresults: {out_dir}")


def summarize(
    samples: list[Sample],
    judgments: list[dict[str, Any]],
    design_cases: dict[str, Any],
    args: argparse.Namespace,
) -> str:
    lines = [
        "# on_screen_copy eval",
        "",
        f"- generation model: `{args.model}`, judge: `{args.judge_model}`, reps: {args.reps}",
        "",
        "## Design slides (mean per sample)",
        "",
        "| case | condition | valid | filler_hits | keep_recall | visible_chars "
        "| long_items | lines | block_shapes |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    conditions = ("baseline", "candidate", LOOP_CONDITION)
    design_samples = [s for s in samples if s.kind == "design"]

    def groups() -> list[tuple[str, str, list[Sample], list[Sample]]]:
        rows = []
        for case_id in list(design_cases) + ["ALL"]:
            for condition in conditions:
                group = [
                    s
                    for s in design_samples
                    if s.condition == condition
                    and (case_id == "ALL" or s.case_id == case_id)
                ]
                if group:
                    valid = [s for s in group if s.result["valid"]]
                    rows.append((case_id, condition, group, valid))
        return rows

    def mean_of(valid: list[Sample], key: str) -> float:
        return _mean([s.metrics[key] for s in valid if key in s.metrics])

    rows = groups()
    keys = [
        "filler_hits",
        "keep_recall",
        "visible_chars",
        "long_items",
        "lines",
        "block_shapes",
    ]
    for case_id, condition, group, valid in rows:
        lines.append(
            f"| {case_id} | {condition} | {len(valid)}/{len(group)} | "
            + " | ".join(str(mean_of(valid, k)) for k in keys)
            + " |"
        )
    # rubric (ADR design/0020): 축 1 은 결정적, 축 2·3·게이트는 judge 모델 판단
    rubric_keys = [
        "load_score",
        "load_index",
        "info_value",
        "viz_fit",
        "fact_pass",
        "needs_revision",
        "rounds",
    ]
    lines += [
        "",
        "## Rubric (ADR design/0020, mean per sample)",
        "",
        "`load_score` 1 (light) – 5 (heavy); `info_value`, `viz_fit` 1–5 (5 best); "
        "`fact_pass` and `needs_revision` are shares; `rounds` counts loop regenerations.",
        "",
        "| case | condition | " + " | ".join(rubric_keys) + " |",
        "|---|---|" + "---|" * len(rubric_keys),
    ]
    for case_id, condition, _group, valid in rows:
        lines.append(
            f"| {case_id} | {condition} | "
            + " | ".join(str(mean_of(valid, k)) for k in rubric_keys)
            + " |"
        )
    lines += [
        "",
        "## Pairwise judge vs baseline (rendered screenshots, both orders)",
        "",
    ]
    lines += [
        "| case | challenger | challenger wins | baseline wins | tie |",
        "|---|---|---|---|---|",
    ]
    for challenger in conditions[1:]:
        for case_id in list(design_cases) + ["ALL"]:
            group = [
                j
                for j in judgments
                if j["challenger"] == challenger
                and (case_id == "ALL" or j["case"] == case_id)
            ]
            if not group:
                continue
            counts = {
                k: sum(1 for j in group if j["preferred"] == k)
                for k in ("challenger", "baseline", "tie")
            }
            lines.append(
                f"| {case_id} | {challenger} | {counts['challenger']} | "
                f"{counts['baseline']} | {counts['tie']} |"
            )
    outline_samples = [s for s in samples if s.kind == "outline"]
    if outline_samples:
        lines += [
            "",
            "## Outline",
            "",
            "| condition | valid | filler_hits | keep_recall | body_bullets / body "
            "| body_visual_plans |",
            "|---|---|---|---|---|---|",
        ]
        for condition in ("baseline", "candidate"):
            group = [s for s in outline_samples if s.condition == condition]
            valid = [s for s in group if s.result["valid"]]
            lines.append(
                f"| {condition} | {len(valid)}/{len(group)} | "
                f"{mean_of(valid, 'filler_hits')} | "
                f"{mean_of(valid, 'keep_recall')} | "
                f"{mean_of(valid, 'body_bullets')} / "
                f"{mean_of(valid, 'body_slides')} | "
                f"{mean_of(valid, 'body_visual_plans')} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--cases", type=Path, default=CASES_PATH)
    run = sub.add_parser("run")
    run.add_argument("--baseline-src", type=Path, required=True)
    run.add_argument("--candidate-src", type=Path, default=ROOT / "src")
    run.add_argument("--cases", type=Path, default=CASES_PATH)
    run.add_argument("--model", default=DEFAULT_MODEL)
    run.add_argument("--judge-model", default=DEFAULT_JUDGE)
    run.add_argument("--reps", type=int, default=3)
    run.add_argument("--workers", type=int, default=8)
    run.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    run.add_argument("--only", nargs="*", help="design case ids to run")
    run.add_argument("--skip-outline", action="store_true")
    run.add_argument("--out", type=Path)
    run.add_argument(
        "--reuse-generations",
        type=Path,
        help="re-score a previous generations.json without calling the generator",
    )
    run.add_argument(
        "--skip-rubric",
        action="store_true",
        help="skip the judge-model rubric axes (cognitive load is still computed)",
    )
    run.add_argument(
        "--loop",
        action="store_true",
        help="add a candidate_loop condition that regenerates slides below the "
        "rubric bar with revision feedback, up to the server's revision limit",
    )
    run.add_argument(
        "--chromium",
        default=os.environ.get("EVAL_CHROMIUM"),
        help="Chromium executable when the Playwright-managed browser is absent",
    )
    args = parser.parse_args()
    if args.command == "prepare":
        cmd_prepare(args.cases)
    else:
        cmd_run(args)


if __name__ == "__main__":
    main()
