"""Gate-1 deterministic parity verifier: checks numbers, comparators, citations, quotes, and negations."""

from __future__ import annotations

import re
from typing import Any

# Numbers including decimals/ranges (ignore pure citation markers or single-digit list indices when safe)
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.-])(\d+(?:\.\d+)?)(?![A-Za-z0-9_.-])")
COMP_NUM_RE = re.compile(r"([<>]=?|≤|≥)\s*(\d+(?:\.\d+)?)")
NEG_WORDS = ("contraindicated", "never", "absent", "avoid", "not recommended", "no enhancement", "without")


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _norm_comp(op: str) -> str:
    return {"≤": "<=", "≥": ">="}.get(op, op)


def build_packet_source_map(packet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index chunks, tables, boxes, and figures inside a topic packet as uniform verifiable sources."""
    src_map: dict[str, dict[str, Any]] = {}
    for c in packet.get("chunks", []):
        src_map[c["chunk_id"]] = c
    for t in packet.get("attached_tables", []):
        rows_txt = [" | ".join(cell.get("text", "") for cell in row) for row in t.get("headers", []) + t.get("rows", [])]
        src_map[t["table_id"]] = {
            "chunk_id": t["table_id"],
            "heading_path": t.get("heading_path", []),
            "paragraphs": [{"text": t.get("caption", "")}] + [{"text": rt} for rt in rows_txt],
        }
    for b in packet.get("attached_boxes", []):
        src_map[b["box_id"]] = {
            "chunk_id": b["box_id"],
            "heading_path": b.get("heading_path", []),
            "paragraphs": [{"text": f"{b.get('label', '')} {b.get('title', '')}"}] + [{"text": it} for it in b.get("items", [])],
        }
    for f in packet.get("attached_figures", []):
        src_map[f["figure_id"]] = {
            "chunk_id": f["figure_id"],
            "heading_path": f.get("heading_path", []),
            "paragraphs": [{"text": f.get("caption", "")}],
        }
    return src_map


def _extract_source_text(chunks_by_id: dict[str, dict[str, Any]], chunk_ids: list[str]) -> str:
    parts: list[str] = []
    for cid in chunk_ids:
        ch = chunks_by_id.get(cid)
        if not ch:
            continue
        parts.append(" ".join(ch.get("heading_path", [])))
        for p in ch.get("paragraphs", []):
            parts.append(p.get("text", ""))
        for t in ch.get("attached_tables", []):
            parts.append(t.get("caption", ""))
            for r in t.get("headers", []) + t.get("rows", []):
                parts.append(" ".join(c.get("text", "") for c in r))
    return " ".join(parts)


def verify_card_gate1(
    card: dict[str, Any],
    chunks_by_id: dict[str, dict[str, Any]],
    topic_all_chunk_ids: set[str],
    extra_source_texts: list[str] | None = None,
) -> dict[str, Any]:
    """Run deterministic Gate-1 verification on a synthesized study card against exact source chunks."""
    issues: list[str] = []
    full_topic_text = _extract_source_text(chunks_by_id, sorted(topic_all_chunk_ids))
    if extra_source_texts:
        full_topic_text = full_topic_text + " " + " ".join(extra_source_texts)
    full_topic_norm = _norm_ws(full_topic_text)
    full_topic_nums = set(NUM_TOKEN_RE.findall(full_topic_text))

    bullets = card.get("bullets_with_provenance", [])
    if not bullets:
        issues.append("NO_PROVENANCE_BULLETS: bullets_with_provenance is empty.")

    for idx, b in enumerate(bullets):
        cids = b.get("source_chunk_ids", [])
        if not cids:
            issues.append(f"B{idx}: missing source_chunk_ids.")
            continue
        unknown = [c for c in cids if c not in chunks_by_id]
        if unknown:
            issues.append(f"B{idx}: hallucinated chunk_id(s) {unknown}.")
            continue

        cited_text = _extract_source_text(chunks_by_id, cids)
        cited_norm = _norm_ws(cited_text)

        # Quote verification: normalize punctuation/spaces and verify substantial substring overlap
        quote = _norm_ws(b.get("supporting_quote", ""))
        if len(quote) < 10:
            issues.append(f"B{idx}: supporting_quote too short (<10 chars).")
        else:
            # Strip punctuation slightly for robust matching across hyphen/quote variants
            q_alnum = re.sub(r"[^a-z0-9\s]", "", quote)
            s_alnum = re.sub(r"[^a-z0-9\s]", "", cited_norm)
            if q_alnum not in s_alnum:
                # Try matching 5-word sliding anchor window in case quote has minor ellipsis
                words = q_alnum.split()
                matched = len(words) >= 5 and any(
                    " ".join(words[i : i + 5]) in s_alnum for i in range(len(words) - 4)
                )
                if not matched:
                    issues.append(f"B{idx}: supporting_quote not found in cited chunks {cids}.")

        # Numeric & comparator parity inside cited chunks
        b_text = b.get("bullet", "")
        cited_nums = set(NUM_TOKEN_RE.findall(cited_text))
        for num in NUM_TOKEN_RE.findall(b_text):
            if num not in cited_nums and num not in full_topic_nums:
                issues.append(f"B{idx}: number '{num}' not present in source chunks {cids}.")

        # Detect comparator flips (<X vs >X)
        for op, num in COMP_NUM_RE.findall(b_text):
            nop = _norm_comp(op)
            opp = {">": "<", ">=": "<=", "<": ">", "<=": ">="}.get(nop, "")
            # Check if opposite comparator appears right before same number in source while matching one does not
            same_pat = re.compile(rf"(?:{re.escape(op)}|{re.escape(nop)})\s*{re.escape(num)}\b")
            opp_pat = re.compile(rf"{re.escape(opp)}\s*{re.escape(num)}\b") if opp else None
            if opp_pat and opp_pat.search(cited_text) and not same_pat.search(cited_text):
                issues.append(f"B{idx}: comparator flip detected '{op}{num}' vs source '{opp}{num}'.")

        # Check critical negative words exist in source if used in bullet
        b_low = b_text.lower()
        for nw in NEG_WORDS:
            if re.search(rf"\b{re.escape(nw)}\b", b_low):
                # Allow 'not'/'no'/'without' if any negation exists in cited text; enforce strict check for contraindicated/never/absent
                if nw in ("contraindicated", "never") and nw not in cited_norm and "not" not in cited_norm and "avoid" not in cited_norm:
                    issues.append(f"B{idx}: strong restriction '{nw}' unverified in cited chunks {cids}.")

    # Also check flashcards for any ungrounded numbers or invalid chunk_ids
    for fidx, fc in enumerate(card.get("flashcards", [])):
        fcids = fc.get("source_chunk_ids", [])
        if any(c not in chunks_by_id for c in fcids):
            issues.append(f"FC{fidx}: invalid source_chunk_ids {fcids}.")
        fc_nums = set(NUM_TOKEN_RE.findall(f"{fc.get('front','')} {fc.get('back','')}"))
        for num in fc_nums:
            if num not in full_topic_nums and num not in {"1", "2", "3", "4", "5", "6"}:
                issues.append(f"FC{fidx}: number '{num}' in flashcard not found in topic source chunks.")

    return {
        "status": "PASS" if not issues else "FLAGGED",
        "issue_count": len(issues),
        "issues": issues,
    }
