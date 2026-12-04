"""Prompt builders for zero-hallucination study card synthesis, Flowchart OCR, and verification."""

from __future__ import annotations

import json
from typing import Any


def format_packet_context(packet: dict[str, Any]) -> str:
    """Render a topic packet into a compact, ID-tagged source bundle for zero-hallucination prompting."""
    lines: list[str] = [
        f"CHAPTER: {packet['chapter_id']} — {packet['chapter_title']} (Tier {packet['tier']})",
        f"TOPIC: {packet['topic_title']}",
        "",
        "=== VERBATIM SOURCE CHUNKS (cite these exact chunk_ids) ===",
    ]
    for c in packet["chunks"]:
        hp = " > ".join(c.get("heading_path", []))
        lines.append(f"\n[{c['chunk_id']}] ({hp})")
        for p in c.get("paragraphs", []):
            lines.append(p["text"])

    if packet.get("attached_tables"):
        lines.append("\n=== ATTACHED TABLES (rendered verbatim separately; extract key cutoffs/differentials only) ===")
        for t in packet["attached_tables"]:
            lines.append(f"\n[{t['table_id']}] {t.get('caption', '')}")
            for row in (t.get("headers", []) + t.get("rows", []))[:25]:
                lines.append(" | ".join(cell.get("text", "") for cell in row))

    if packet.get("attached_boxes"):
        lines.append("\n=== ATTACHED BOXES ===")
        for b in packet["attached_boxes"]:
            lines.append(f"\n[{b['box_id']}] {b.get('label', '')}: {b.get('title', '')}")
            for item in b.get("items", [])[:30]:
                lines.append(f"- {item}")

    if packet.get("attached_figures"):
        lines.append("\n=== ATTACHED FIGURE CAPTIONS (for TOACS/sign awareness) ===")
        for f in packet["attached_figures"][:20]:
            lines.append(f"- [{f['figure_id']}] {f['caption']}")

    return "\n".join(lines)


def build_synthesis_prompt(packet: dict[str, Any], schema_json: str | None = None) -> str:
    ctx = format_packet_context(packet)
    schema_note = (
        f"\nReturn ONLY raw JSON strictly matching this schema:\n{schema_json}\n"
        if schema_json
        else ""
    )
    return f"""You are building ultra-high-yield, zero-hallucination 1-screen exam study cards for FCPS Part 2 Diagnostic Radiology (CPSP Pakistan) from David Sutton's Textbook of Radiology and Imaging (8th Ed).

STRICT RULES (CRITICAL FOR MEDICAL & 1-SCREEN SAFETY):
1. USE ONLY FACTS EXPLICITLY PRESENT IN THE PROVIDED SUTTON SOURCE BELOW. NEVER add outside numbers, cutoffs, staging criteria, or facts from memory.
2. STRICT 1-SCREEN BUDGET (~160-250 words total across core/summary fields — ~65-70% shorter than source):
   - `core_pattern`: 1-2 crisp sentences (<= 35 words).
   - `modality_of_choice`: <= 20 words (or "Not specified in this section").
   - `key_imaging_findings`, `top_differentials`, `cutoffs_and_staging`, `pitfalls_and_contraindications`: 2-5 telegraphic bullets MAX each (<= 15 words/bullet).
   - `next_best_step`: <= 30 words (or "Not specified in this section").
   - `toacs_viva_script`: <= 60 words (2-3 sharp Examiner/Candidate Q&A sentences on the classic exam vignette/differentiator ONLY; NEVER repeat bullet lists).
   - ZERO CROSS-FIELD REPETITION & NO TABLE TRANSCRIPTION: Verbatim attached tables/boxes render separately in the UI. Extract only the top exam cutoffs/differentials cleanly once in their best array.
3. MANDATORY PROVENANCE: In `bullets_with_provenance`, each key claim cites exact `source_chunk_ids` from `[V..._C...]`/`[V..._T...]`/`[V..._B...]`/`[V..._F...]` and copies a verbatim 6-20 word `supporting_quote` substring. Keep `bullets_with_provenance` tight (max 8-12 key claims).
4. ZERO COMPARATOR OR QUALIFIER ERRORS: Preserve exact `<`, `>`, `<=`, `>=`, units (`HU`, `mm`, `cm`, `mSv`, `%`), exclusions, and key frequency qualifiers (`usually`, `often`, `most commonly`, `not recommended`).
5. MISSING ASPECTS: Put `[]` or literal `"Not specified in this section"` ONLY — NEVER mention "TNM/FIGO/RADS" or add commentary about what is absent.
6. Generate 1 to 3 crisp active-recall `flashcards` (`seq_ddx`, `cutoff`, `sign`, or `physics_safety`; front <= 15 words, back <= 25 words) strictly grounded in source.
{schema_note}
{ctx}
"""


def build_flowchart_ocr_prompt(fig: dict[str, Any], schema_json: str) -> str:
    return (
        f"Extract {fig['label']} from the attached image into JSON with keys "
        f"figure_id ({fig['figure_id']}), label ({fig['label']}), entry_node, "
        "decision_rules (list of condition_path and action_or_diagnosis), key_cutoffs, summary_bullets. Output raw JSON only."
    )


def build_flowchart_audit_prompt(fig: dict[str, Any], ocr_json: dict[str, Any]) -> str:
    return f"""You are auditing a Flowchart OCR extraction against the attached medical flowchart image for FCPS Part 2 Diagnostic Radiology.

Figure: {fig['figure_id']} ({fig['label']})
Caption: {fig['caption']}

Extracted OCR JSON to audit:
{json.dumps(ocr_json, ensure_ascii=False, indent=2)}

Check EVERY branch, arrow direction, numeric cutoff (`<` vs `>`, units), and abbreviation directly against the attached image.
Return PASS only if 100% accurate and complete; otherwise return NEEDS_REVISION and list exact discrepancies in `critical_issues`."""


def build_gate2_audit_prompt(packet: dict[str, Any], card: dict[str, Any], schema_json: str | None = None) -> str:
    ctx = format_packet_context(packet)
    schema_note = (
        f"\nReturn ONLY raw JSON strictly matching this schema:\n{schema_json}\n"
        if schema_json
        else ""
    )
    return f"""You are an adversarial medical fact-checker for FCPS Part 2 Diagnostic Radiology.
Compare EVERY bullet in `bullets_with_provenance` (and the summary fields `core_pattern`, `modality_of_choice`, `cutoffs_and_staging`, `top_differentials`, `pitfalls_and_contraindications`, `next_best_step`, `flashcards`, `toacs_viva_script`) STRICTLY against the verbatim Sutton source text below.

IMPORTANT 1-SCREEN AUDIT POLICY:
- Cards follow a Strict 1-Screen condensation budget (toacs_viva_script <= 60 words; summary bullets concise). Attached tables and boxes render verbatim separately in the UI.
- NEVER flag NEEDS_REVISION merely because minor table rows, examples, or lower-yield prose details are omitted.
- DO flag UNSUPPORTED / CONTRADICTED / NEEDS_REVISION if ANY number, cutoff, `<`/`>` comparator, staging level, negation, differential item, exclusion clause, or frequency qualifier (`usually`, `most commonly`, `often`) is altered, missing where it flips meaning, or extrapolated beyond the source!
{schema_note}
=== SYNTHESIZED CARD TO AUDIT ===
{json.dumps(card, ensure_ascii=False, indent=2)}

=== VERBATIM SUTTON SOURCE ===
{ctx}
"""


def build_gate3_repair_prompt(
    packet: dict[str, Any],
    bad_card: dict[str, Any],
    gate1_report: dict[str, Any],
    gate2_report: dict[str, Any] | None,
) -> str:
    ctx = format_packet_context(packet)
    compact_g2 = gate2_report or {}
    if isinstance(compact_g2, dict) and "claim_checks" in compact_g2:
        compact_g2 = {
            **compact_g2,
            "claim_checks": [c for c in compact_g2["claim_checks"] if c.get("verdict") != "SUPPORTED"],
        }
    return f"""You are the senior Gate-3 Medical Tie-Breaker repairing a flagged FCPS Part 2 Radiology study card so it is 100% faithful to Sutton's text.

Flagged Gate-1 Deterministic Issues:
{json.dumps(gate1_report, ensure_ascii=False, indent=2)}

Flagged Gate-2 Cross-Audit Issues:
{json.dumps(compact_g2, ensure_ascii=False, indent=2)}

Prior Draft Card:
{json.dumps(bad_card, ensure_ascii=False, indent=2)}

REPAIR INSTRUCTIONS:
1. Fix EVERY flagged numeric/comparator/quote/extrapolation error strictly from the verbatim source below.
2. Delete any bullet or flashcard item that cannot be backed by an exact verbatim `supporting_quote` from the source chunks.
3. For missing aspects, use `[]` or literal `"Not specified in this section"` ONLY — never mention "TNM/FIGO/RADS" or add commentary about source silence.
4. Keep Strict 1-Screen density: `toacs_viva_script` <= 60 words, bullets <= 15 words (3-5 per array max), zero cross-field repetition, and never transcribe whole attached tables verbatim.

=== VERBATIM SUTTON SOURCE ===
{ctx}
"""
