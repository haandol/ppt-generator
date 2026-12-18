# PPT Generator — Agent Guide

Python MCP server that generates presentations. The server makes no model calls: it owns
prompts, output schemas and deterministic post-processing (validation, layout, lint,
render), and the client generates the JSON in between. Details live under `docs/`.

- Python 3.13+ · MCP · Pydantic · uv · hatchling · entry point `ppt_generator.server:main`
- Distributed as a Claude Code plugin (`.claude-plugin/plugin.json`) with `skills/`;
  Kiro and Codex entry points are described in [kiro-codex.md](docs/harness/kiro-codex.md)

## Repository Structure

```
.claude-plugin/            # Plugin manifest (runs the MCP server via uv)
skills/                    # Client workflows: ppt-outline, ppt-design, ppt-copy-review,
                           # ppt-speaker-script, ppt-modify, ppt-visual-qa, ppt-import-verify,
                           # presentation-design
.kiro/                     # Kiro steering + MCP config example
src/ppt_generator/
├── server.py              # MCP server entry point + server instructions
├── di/                    # DI container (stateless services)
├── interfaces/            # Schemas, constants, prompts, output models, spec_utils, handoff
├── templates/             # HTML templates, layout mapping
└── tools/                 # outline, design, script, slides, visual_qa, pptx, pptx_import, project
```

## prepare/ingest Contract

Every generation step is a pair:
- `prepare_*` returns the system/user prompt and `response_schema` (the Pydantic
  model's `model_json_schema()`).
- `ingest_*` validates the client JSON against the same model, then runs post-processing
  (`to_dataclass` → `clean_slide_spec` → lint → render → save).

Prompts (`interfaces/prompts/`) and output models (`interfaces/output_models/`) are the
source of truth. Change a prompt and its schema/validating model together, and never
fork either into a skill. Per-slide tools are stateless; the client drives parallelism
and iteration loops. Speaker notes are written by `skills/ppt-speaker-script` after
design; outline/design only preserve supplied notes.

## Commands

```bash
uv sync                                          # Install dependencies
uv run ppt-generator                             # Run MCP server (stdio)
python3 scripts/verify.py                        # Full local/CI verification + packages
uv run pytest tests/test_xxx.py::test_func -v    # Targeted test
```

## Workflow

1. **ADR first** for feature additions or behavior changes: update the ADR that owns the
   decision (create one only if none fits) and get user approval before writing code.
   ADRs live under `docs/adr/` as `NNNN-<kebab-case-title>.md` and record why/what, not
   how — no code snippets or file paths.
2. **Tests with every change**: new behavior gets tests; a bug fix starts with a failing
   reproduction. Never delete or weaken a test to make it pass — fix the code or the
   lagging doc/skill. See [testing.md](docs/harness/testing.md).
3. Finish with `uv run pytest` (or `scripts/verify.py`) passing and the related ADR current.

## Pipeline Abstraction Levels

| Stage | Decides | Does NOT decide |
|-------|---------|-----------------|
| **Outline** | WHAT (topics, evidence, key points) + proposed HOW (grouping, direction, count, relationships) | Colors, fonts, coordinates, exact sizes |
| **Design Spec** | WHERE + STYLE; may refine the proposed composition while preserving the message and essential relationships | New claims/topics or changes to explicit user-fixed constraints |

Pass information between stages explicitly rather than duplicating a decision. Keep
schema/link/unit contracts separate from visual guidance; examples and thresholds are
guidance, not templates.

## HTML/PPTX Render Parity

HTML preview and PPTX export render the same `DesignSpec`. When changing either
renderer, render schemas or shared layout/text calculations:

- Classify each affected field as shared, HTML-only, PPTX-only or metadata in the render
  parity manifest; output-specific fields need a concrete rationale.
- Test shared behavior from one `DesignSpec` against both outputs.
- For typography, geometry, wrapping, autofit, paragraph spacing, bullets, lines, arrows
  and effects, also compare the actual HTML and PPTX renders visually.

## Conventions and Constraints

- Type hints required. Constants in `interfaces/constants.py`, prompts in
  `interfaces/prompts/*.prompt.md`.
- MCP tool docstrings are English (they become client-facing tool descriptions);
  internal helpers keep Korean docstrings.
- Tests mock client generation at the service `ingest_*` boundary.
- Conventional Commits: `<type>(<scope>): <subject>` ([CONTRIBUTING.md](CONTRIBUTING.md)).
- Bump only the patch version unless the user explicitly asks for minor/major.
- Do not bypass git hooks (`--no-verify` etc.).
- Changing an existing tool signature affects MCP clients; update skills to match
  (`tests/test_skill_tool_contracts.py` checks names and parameters).

## Detailed Documentation

| Document | Description |
| --- | --- |
| [architecture.md](docs/harness/architecture.md) | Pipeline, Controller-Service pattern, MCP tool list, adding a tool |
| [schemas.md](docs/harness/schemas.md) | Domain models, output models, component_hint table |
| [environment.md](docs/harness/environment.md) | Environment variables, MCP client/plugin config |
| [kiro-codex.md](docs/harness/kiro-codex.md) | Running the workflow from Kiro and Codex |
| [testing.md](docs/harness/testing.md) | Test conventions and project-specific checks |
| [release.md](docs/harness/release.md) | Verification, version preparation, publishing |
