"""Antigravity run_workflow script: synthesizes V1_Ch05, V1_Ch40, V2_Ch78 via Gemini 4 Hydrogen XHigh (model='inherit')."""

import json
from pathlib import Path

ROOT = Path(WORKSPACES[0]) if WORKSPACES else Path(r"c:\Users\Admin\Desktop\Sutton")
PKT_DIR = ROOT / "data" / "pilot" / "packets"
CARDS_DIR = ROOT / "data" / "pilot" / "cards"
CARDS_DIR.mkdir(parents=True, exist_ok=True)

TARGET_CHAPTERS = ["V1_Ch05", "V1_Ch40", "V2_Ch78"]

STUDY_CARD_SCHEMA = {
    "type": "object",
    "required": [
        "topic_title",
        "exam_tier",
        "core_pattern",
        "modality_of_choice",
        "key_imaging_findings",
        "top_differentials",
        "cutoffs_and_staging",
        "pitfalls_and_contraindications",
        "next_best_step",
        "toacs_viva_script",
        "bullets_with_provenance",
        "flashcards",
        "entities",
        "skipped_fluff_summary",
    ],
    "additionalProperties": False,
    "properties": {
        "topic_title": {"type": "string"},
        "exam_tier": {"type": "integer", "enum": [1, 2, 3]},
        "core_pattern": {"type": "string"},
        "modality_of_choice": {"type": "string"},
        "key_imaging_findings": {"type": "array", "items": {"type": "string"}},
        "top_differentials": {"type": "array", "items": {"type": "string"}},
        "cutoffs_and_staging": {"type": "array", "items": {"type": "string"}},
        "pitfalls_and_contraindications": {"type": "array", "items": {"type": "string"}},
        "next_best_step": {"type": "string"},
        "toacs_viva_script": {"type": "string"},
        "bullets_with_provenance": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["section", "bullet", "source_chunk_ids", "supporting_quote"],
                "additionalProperties": False,
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": [
                            "modality",
                            "finding",
                            "differential",
                            "cutoff_staging",
                            "pitfall",
                            "management",
                            "viva",
                        ],
                    },
                    "bullet": {"type": "string"},
                    "source_chunk_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                    "supporting_quote": {"type": "string"},
                },
            },
        },
        "flashcards": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["card_type", "front", "back", "source_chunk_ids"],
                "additionalProperties": False,
                "properties": {
                    "card_type": {"type": "string", "enum": ["seq_ddx", "cutoff", "sign", "physics_safety"]},
                    "front": {"type": "string"},
                    "back": {"type": "string"},
                    "source_chunk_ids": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string"},
                    },
                },
            },
        },
        "entities": {
            "type": "object",
            "required": ["diseases", "signs", "modalities", "lexicons_staging"],
            "additionalProperties": False,
            "properties": {
                "diseases": {"type": "array", "items": {"type": "string"}},
                "signs": {"type": "array", "items": {"type": "string"}},
                "modalities": {"type": "array", "items": {"type": "string"}},
                "lexicons_staging": {"type": "array", "items": {"type": "string"}},
            },
        },
        "skipped_fluff_summary": {"type": "string"},
    },
}


def format_ctx(packet):
    lines = [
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
        lines.append("\n=== ATTACHED TABLES ===")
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
        lines.append("\n=== ATTACHED FIGURE CAPTIONS ===")
        for f in packet["attached_figures"][:20]:
            lines.append(f"- [{f['figure_id']}] {f['caption']}")
    return "\n".join(lines)


def make_prompt(packet):
    ctx = format_ctx(packet)
    return (
        "You are building ultra-high-yield, zero-hallucination exam study cards for FCPS Part 2 Diagnostic Radiology (CPSP Pakistan) from Sutton's Textbook of Radiology (8th Ed).\n\n"
        "STRICT RULES:\n"
        "1. USE ONLY FACTS EXPLICITLY IN THE SOURCE BELOW. Never add outside numbers, cutoffs, staging, or facts from memory.\n"
        "2. STRIP ALL FLUFF: Delete history, filler, and wordy epidemiology. Keep ONLY exam-testable imaging criteria, differentials, numbers/cutoffs, signs, protocols, pitfalls, contraindications, and next steps.\n"
        "3. TELEGRAPH CLARITY: Every bullet <= 15 words.\n"
        "4. MANDATORY PROVENANCE: In `bullets_with_provenance`, cite exact `source_chunk_ids` from `[V..._C...]` and copy a verbatim 6-20 word `supporting_quote` from those chunks.\n"
        "5. EXACT COMPARATORS & NEGATIONS: Preserve exact `<`, `>`, `<=`, `>=`, units, and contraindications (`not`, `contraindicated`, `absent`).\n"
        "6. Generate 1-4 crisp `flashcards` grounded strictly in the chunks.\n\n"
        + ctx
    )


async def run_all():
    total_saved = 0
    for cid in TARGET_CHAPTERS:
        phase(f"Synthesize {cid} (Gemini 4 Hydrogen XHigh)")
        pkts = json.loads((PKT_DIR / f"{cid}_packets.json").read_text(encoding="utf-8"))
        todo = [p for p in pkts if not (CARDS_DIR / f"{p['packet_id']}.json").exists()]
        log(f"{cid}: {len(pkts)} packets total, {len(todo)} remaining")
        for i in range(0, len(todo), 5):
            batch = todo[i : i + 5]
            results = await parallel(
                batch,
                lambda p: agent(
                    make_prompt(p),
                    schema=STUDY_CARD_SCHEMA,
                    role=f"Card {p['packet_id']}",
                    model="inherit",
                ),
            )
            for p, card in zip(batch, results):
                rec = {
                    "packet_id": p["packet_id"],
                    "chapter_id": p["chapter_id"],
                    "topic_title": p["topic_title"],
                    "writer_model": "antigravity:gemini-4-hydrogen-xhigh",
                    "card": card,
                }
                (CARDS_DIR / f"{p['packet_id']}.json").write_text(
                    json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                total_saved += 1
            log(f"{cid}: saved batch {i+1}..{i+len(batch)}")
    return {"saved": total_saved}


res = await run_all()
print(json.dumps(res))
