# on_screen_copy eval

Measures the on-screen copy and visualization principle (ADR design/0018) with a real
client model. The server never calls a model, so this script plays the client: it builds
prompts with `prepare_*` from two source trees, generates with Bedrock, validates through
the same `ingest_*` path, renders the slide HTML and compares the results.

## Cases

`cases.json` holds content slides whose outline mixes low-value text (vague ranges,
truisms, restated titles, meta text) with facts that must survive, plus one outline brief.
Each case has a visual form (before/after, flow, part-to-whole, timeline) except
`review_principles`, a control with no visual form where invented diagrams count against it.

## Metrics

- `filler_hits`: low-value patterns still visible (lower is better)
- `keep_recall`: share of required facts still visible (should stay 1.0)
- `visible_chars`, `long_items` (text items of 30+ characters)
- `lines` / `block_shapes`: connectors and block shapes as a structural signal
- Pairwise judge: a model compares rendered screenshots blind, in both orders
- Outline: `filler_hits`, `keep_recall`, bullets share and layout plans proposing a visual form

## Run

```bash
git worktree add --detach /tmp/ppt-baseline <baseline-commit>
uv run --group visual-qa --with boto3 python evals/on_screen_copy/run_eval.py run \
    --baseline-src /tmp/ppt-baseline/src --reps 3
```

Use `--model`/`--judge-model` for other Bedrock models and `--chromium <path>` (or
`EVAL_CHROMIUM`) when the Playwright-managed browser is missing.
`--reuse-generations <dir>/generations.json` re-validates, renders and judges a previous
run without calling the generator again. Results go to `output/evals/` (`summary.md`,
`results.json`, rendered PNG/HTML).
