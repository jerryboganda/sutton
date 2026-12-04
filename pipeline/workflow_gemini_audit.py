"""Antigravity run_workflow script: Gate-2 adversarial cross-audit of DeepSeek cards (V1_Ch12, V2_Ch82) via Gemini 4 Hydrogen XHigh."""

import json
from pathlib import Path

ROOT = Path(WORKSPACES[0]) if WORKSPACES else Path(r"c:\Users\Admin\Desktop\Sutton")
PKT_DIR = ROOT / "data" / "pilot" / "packets"
CARDS_DIR = ROOT / "data" / "pilot" / "cards"
AUDIT_DIR = ROOT / "data" / "pilot" / "audits"
AUDIT_DIR.mkdir(parents=True, exist_ok=True)

TARGET_CHAPTERS = ["V1_Ch12", "V1_Ch40", "V2_Ch78", "V2_Ch82"]

AUDIT_VERDICT_SCHEMA = {
    "type": "object",
    "required": ["overall_status", "claim_checks", "critical_issues"],
    "additionalProperties": False,
    "properties": {
        "overall_status": {"type": "string", "enum": ["PASS", "NEEDS_REVISION"]},
        "claim_checks": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["bullet_index", "verdict", "reason"],
                "additionalProperties": False,
                "properties": {
                    "bullet_index": {"type": "integer"},
                    "verdict": {"type": "string", "enum": ["SUPPORTED", "PARTIAL", "UNSUPPORTED", "CONTRADICTED"]},
                    "reason": {"type": "string"},
                },
            },
        },
        "critical_issues": {"type": "array", "items": {"type": "string"}},
    },
}


def format_ctx(packet):
    lines = [f"CHAPTER: {packet['chapter_id']} — {packet['chapter_title']}\nTOPIC: {packet['topic_title']}\n=== SOURCE ==="]
    for c in packet["chunks"]:
        lines.append(f"\n[{c['chunk_id']}] ({' > '.join(c.get('heading_path', []))})")
        for p in c.get("paragraphs", []):
            lines.append(p["text"])
    if packet.get("attached_tables"):
        lines.append("\n=== TABLES ===")
        for t in packet["attached_tables"]:
            lines.append(f"\n[{t['table_id']}] {t.get('caption', '')}")
            for row in (t.get("headers", []) + t.get("rows", []))[:25]:
                lines.append(" | ".join(cell.get("text", "") for cell in row))
    if packet.get("attached_boxes"):
        lines.append("\n=== BOXES ===")
        for b in packet["attached_boxes"]:
            lines.append(f"\n[{b['box_id']}] {b.get('label', '')}: {b.get('title', '')}")
            for item in b.get("items", [])[:30]:
                lines.append(f"- {item}")
    return "\n".join(lines)


def make_audit_prompt(packet, card_rec):
    return (
        "You are an adversarial FCPS Part 2 Radiology fact-checker.\n"
        "Verify EVERY bullet in `bullets_with_provenance` and key cutoffs/differentials/flashcards STRICTLY against the verbatim Sutton text.\n"
        "Flag UNSUPPORTED or CONTRADICTED if ANY number, cutoff, `<`/`>` sign, staging level, negation, or fact is absent or altered.\n\n"
        "=== CARD ===\n"
        + json.dumps(card_rec["card"], ensure_ascii=False, indent=2)
        + "\n\n"
        + format_ctx(packet)
    )


async def run_audits():
    audited = 0
    for cid in TARGET_CHAPTERS:
        phase(f"Gate-2 Audit {cid} (Gemini 4 Hydrogen XHigh)")
        pkts = {p["packet_id"]: p for p in json.loads((PKT_DIR / f"{cid}_packets.json").read_text(encoding="utf-8"))}
        todo = []
        for pid, pkt in pkts.items():
            card_path = CARDS_DIR / f"{pid}.json"
            aud_path = AUDIT_DIR / f"{pid}_g2.json"
            if card_path.exists() and not aud_path.exists():
                rec = json.loads(card_path.read_text(encoding="utf-8"))
                # Cross-family rule: Gemini audits DeepSeek and Codex cards (never its own)
                if "gemini" in rec.get("writer_model", "").lower():
                    continue
                todo.append((pkt, rec))
        log(f"{cid}: {len(todo)} cards to audit")
        for i in range(0, len(todo), 6):
            batch = todo[i : i + 6]
            verdicts = await parallel(
                batch,
                lambda pair: agent(
                    make_audit_prompt(pair[0], pair[1]),
                    schema=AUDIT_VERDICT_SCHEMA,
                    role=f"Audit {pair[0]['packet_id']}",
                    model="inherit",
                ),
            )
            for (pkt, _), v in zip(batch, verdicts):
                out = {
                    "packet_id": pkt["packet_id"],
                    "audit_model": "antigravity:gemini-4-hydrogen-xhigh",
                    "verdict": v,
                }
                (AUDIT_DIR / f"{pkt['packet_id']}_g2.json").write_text(
                    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                audited += 1
    return {"audited": audited}


res = await run_audits()
print(json.dumps(res))
