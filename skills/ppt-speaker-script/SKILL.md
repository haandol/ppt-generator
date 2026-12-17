---
name: ppt-speaker-script
description: Write or revise a read-aloud speaker script for a generated or imported ppt-generator deck, save it as speaker notes, and export the matching Markdown script. Use for presenter notes, narration, speaking scripts, or 발표 대본 and 스피커 스크립트 requests, including the script stage of a complete deck.
---

# Speaker scripts for ppt-generator

Write what the presenter will actually say while showing the finished slides. This
skill owns spoken wording and review; the server owns deck inputs, the output schema,
validation and storage/export. Change notes here, never by regenerating slide designs.

Apply [the shared handshake](../_shared/handshake.md). For a new script or substantial
revision, read [the writing guide](references/speaker-script-guide.md); for a narrow
edit, consult its relevant sections.

## Establish the delivery brief

From the user's request, saved presentation context and supplied notes, establish
language, audience, purpose, content time, question time, and who closes the session.
Honor explicit preferences and infer routine details; ask only for a missing detail
that would materially change the script. Do not invent a host, presenter experience
or customer situation, and label inferred delivery defaults as estimates.

The guide's non-native English presenter in a small online meeting is a **delivery
profile**, not a universal restriction. Apply its breath lines and pacing only when
that profile fits; otherwise preserve the requested language and style. Existing notes
are source material: revise only the requested scope, and for a narrow edit return all
slides with unaffected notes copied verbatim. A silent slide may keep empty notes.

## Draft from the actual deck

1. If the deck has not been designed or imported, finish that step with `ppt-design`
   or `ppt-modify`. Do not write a final script from an imagined visual layout.
2. Call `mcp__ppt-generator__prepare_speaker_script(project_id, brief)` with the
   user's delivery requirements. It returns the actual design specs, existing notes,
   outline sources/assumptions where available, presentation context,
   `response_schema` and `script_context`.
3. Generate JSON for that schema from the returned prompts and the writing guide.
   Cover every slide exactly once (1-based), including silent slides. Put only spoken
   words and meaningful line breaks in `speaker_notes`. When an image or diagram
   carries meaning the text does not explain, inspect its local image or slide preview
   first; `mcp__ppt-generator__load_design_spec(project_id)` gives the spec directory
   for relative asset paths. Never infer image content from a filename; report
   visual evidence you could not inspect.
4. Review the **whole sequence**, especially each slide's end and the next slide's
   start. Fix in-scope factual, flow and wording issues before saving. Keep greetings,
   question openings, closing signals and host handoffs that serve the conversation.
5. Call `mcp__ppt-generator__ingest_speaker_script(project_id, script_json, script_context)`
   with the prepared `script_context`. After slide content, order, evidence or brief
   changes, prepare again instead of reusing the result.

Ingest saves only notes, syncs outline notes when an outline exists (imported decks
need none), and writes `speaker-script.md` from the same saved notes. It does not
refresh previously exported HTML/PPTX; see the completion checkpoint.

## Check time without damaging speech

For English read-aloud scripts, expand numbers into their spoken form and count spoken
words with Python; the server's `word_counts` are whitespace tokens, not a multilingual
speaking-time measure. Prefer a user-supplied rate or rehearsal result. For other
languages, use an agreed measure or report that time still needs a read-through; never
apply English words/minute automatically. The guide's time section gives the profile's
starting pace, transition and reserve allowances, and the calculation.

When over time, cut duplicated points and optional tangents first; do not shave words
into unnatural fragments. If fixed time and required content cannot both fit, explain
the scope decision needed rather than silently lengthening the session or removing
required content.

## Completion checkpoint

- Within a complete deck workflow, return control to `ppt-design` for deck review,
  Visual QA and final export. Respect a request to omit script generation.
- For a standalone script request, finish the notes edit, then call
  `mcp__ppt-generator__export_speaker_script(project_id)`,
  `mcp__ppt-generator__export_html(project_id=project_id)`, and
  `mcp__ppt-generator__export_pptx(project_id=project_id)` from the same saved deck,
  and deliver per [quality and delivery](../_shared/quality-and-delivery.md).
- After slide edits, additions, deletion or moves, recheck the affected script and its
  neighboring transitions. Re-export Markdown at the stable checkpoint even if no
  wording changed, so titles and order match the current deck.
- Report the Markdown and deck paths, the language/profile used, and any unresolved
  timing or evidence limitation.
