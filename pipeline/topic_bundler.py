"""Bundle chapter micro-chunks into coherent clinical topic packets (~1,200-2,500 words) with attached tables/figures."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


ASPECT_HEADERS = {
    "introduction",
    "epidemiology",
    "epidemiology and pathology",
    "epidemiology and pathophysiology",
    "embryology and epidemiology",
    "pathophysiology and clinical features",
    "imaging",
    "imaging features",
    "management",
    "treatment and outcomes",
    "clinical features",
    "pathology",
    "radiologic features",
    "clinical presentation",
}


def _topic_key(heading_path: list[str], chapter_num: int | None) -> str:
    """Derive a balanced clinical topic key (usually Group / Entity) from heading_path."""
    if len(heading_path) <= 1:
        return heading_path[0]
    trimmed = list(heading_path)
    while len(trimmed) >= 3 and trimmed[-1].rstrip(":").strip().lower() in ASPECT_HEADERS:
        trimmed.pop()
    if len(trimmed) >= 3:
        # Use [L2 / L3] (skipping Chapter title at index 0) so major tumor/disease groups stay coherent
        return " / ".join(trimmed[1:3])
    return trimmed[1]


def build_topic_packets(chapter_data: dict[str, Any], max_words: int = 2400) -> list[dict[str, Any]]:
    """Group consecutive chunks into self-contained clinical topic packets with attached tables & figures."""
    chunks = chapter_data.get("chunks", [])
    tables_by_heading: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    figs_by_heading: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    boxes_by_heading: dict[tuple[str, ...], list[dict[str, Any]]] = {}

    for t in chapter_data.get("tables", []):
        tables_by_heading.setdefault(tuple(t.get("heading_path", [])), []).append(t)
    for f in chapter_data.get("figures", []):
        figs_by_heading.setdefault(tuple(f.get("heading_path", [])), []).append(f)
    for b in chapter_data.get("boxes", []):
        boxes_by_heading.setdefault(tuple(b.get("heading_path", [])), []).append(b)

    packets: list[dict[str, Any]] = []
    cur_key: str | None = None
    cur_chunks: list[dict[str, Any]] = []
    cur_words = 0

    def flush() -> None:
        nonlocal cur_chunks, cur_words, cur_key
        if not cur_chunks:
            return
        # Skip trivial 5-word chapter-title stub if next packet covers content
        if cur_words < 20 and len(cur_chunks) == 1 and cur_key == chapter_data["title"]:
            cur_chunks = []
            cur_words = 0
            return

        seen_hp: set[tuple[str, ...]] = set()
        attached_tables: list[dict[str, Any]] = []
        attached_figures: list[dict[str, Any]] = []
        attached_boxes: list[dict[str, Any]] = []

        for c in cur_chunks:
            hp = tuple(c.get("heading_path", []))
            if hp not in seen_hp:
                seen_hp.add(hp)
                attached_tables.extend(tables_by_heading.get(hp, []))
                attached_figures.extend(figs_by_heading.get(hp, []))
                attached_boxes.extend(boxes_by_heading.get(hp, []))

        pkt_idx = len(packets) + 1
        packets.append(
            {
                "packet_id": f"{chapter_data['chapter_id']}_P{pkt_idx:03d}",
                "chapter_id": chapter_data["chapter_id"],
                "chapter_title": chapter_data["title"],
                "tier": chapter_data["tier"],
                "topic_title": cur_key or chapter_data["title"],
                "word_count": cur_words,
                "chunk_ids": [c["chunk_id"] for c in cur_chunks],
                "chunks": cur_chunks,
                "attached_tables": attached_tables,
                "attached_figures": attached_figures,
                "attached_boxes": attached_boxes,
            }
        )
        cur_chunks = []
        cur_words = 0

    for c in chunks:
        tkey = _topic_key(c.get("heading_path", []), chapter_data.get("chapter_num"))
        w = c.get("word_count", 0)
        # Merge very small consecutive DDx/short subsections only if different topics? No — keep distinct DDx topics
        # if they have tables (like Ch 12), otherwise cap packet size at max_words
        if cur_chunks and (tkey != cur_key or cur_words + w > max_words):
            # Keep tiny 1-line intro stub attached if same chapter opener
            if cur_words < 20 and cur_key == chapter_data["title"]:
                cur_chunks = []
                cur_words = 0
            else:
                flush()
        cur_key = tkey
        cur_chunks.append(c)
        cur_words += w

    flush()
    return _merge_small_siblings(packets, max_words=max_words)


def _l2_parent(pkt: dict[str, Any]) -> str:
    hp = pkt["chunks"][0].get("heading_path", [])
    return hp[1] if len(hp) > 1 else hp[0]


def _merge_small_siblings(packets: list[dict[str, Any]], max_words: int = 2400) -> list[dict[str, Any]]:
    """Coalesce tiny subsection fragments sharing the same L2 parent into cohesive 1-screen packets."""
    if not packets:
        return packets

    merged: list[dict[str, Any]] = []
    for pkt in packets:
        if not merged:
            merged.append(pkt)
            continue
        prev = merged[-1]
        same_l2 = _l2_parent(prev) == _l2_parent(pkt)
        prev_small = prev["word_count"] < 350 and len(prev["attached_tables"]) <= 1
        cur_small = pkt["word_count"] < 350 and len(pkt["attached_tables"]) <= 1
        both_fit = (prev["word_count"] + pkt["word_count"]) <= max_words and (
            len(prev["attached_tables"]) + len(pkt["attached_tables"]) <= 4
        )
        # Merge tiny same-parent siblings OR tiny <75w chapter transition stubs
        is_tiny_stub = pkt["word_count"] < 75 and not pkt["attached_tables"] and not pkt["attached_figures"]
        if (same_l2 and prev_small and cur_small and both_fit) or (is_tiny_stub and both_fit) or (prev["word_count"] < 80 and same_l2 and both_fit):
            if prev["word_count"] < 75 and same_l2:
                prev["topic_title"] = pkt["topic_title"]
            elif same_l2 and _l2_parent(prev) not in prev["topic_title"]:
                prev["topic_title"] = _l2_parent(prev)
            elif same_l2 and len(prev["topic_title"]) < 60 and pkt["topic_title"] != prev["topic_title"]:
                # Collapse back to L2 parent title when combining sibling subtopics
                prev["topic_title"] = _l2_parent(prev)
            prev["word_count"] += pkt["word_count"]
            prev["chunk_ids"].extend(pkt["chunk_ids"])
            prev["chunks"].extend(pkt["chunks"])
            # Deduplicate tables/figures/boxes by ID
            seen_t = {t["table_id"] for t in prev["attached_tables"]}
            for t in pkt["attached_tables"]:
                if t["table_id"] not in seen_t:
                    prev["attached_tables"].append(t)
                    seen_t.add(t["table_id"])
            seen_f = {f["figure_id"] for f in prev["attached_figures"]}
            for f in pkt["attached_figures"]:
                if f["figure_id"] not in seen_f:
                    prev["attached_figures"].append(f)
                    seen_f.add(f["figure_id"])
            seen_b = {b["box_id"] for b in prev["attached_boxes"]}
            for b in pkt["attached_boxes"]:
                if b["box_id"] not in seen_b:
                    prev["attached_boxes"].append(b)
                    seen_b.add(b["box_id"])
        else:
            merged.append(pkt)

    for idx, p in enumerate(merged, 1):
        p["packet_id"] = f"{p['chapter_id']}_P{idx:03d}"
    return merged


if __name__ == "__main__":
    parsed = Path(r"c:\Users\Admin\Desktop\Sutton\data\parsed\chapters")
    for cid in ["V1_Ch05", "V1_Ch12", "V1_Ch40", "V2_Ch78", "V2_Ch82"]:
        ch = json.loads((parsed / f"{cid}.json").read_text(encoding="utf-8"))
        pkts = build_topic_packets(ch)
        print(f"{cid}: {len(pkts)} packets -> {[p['topic_title'][:35] for p in pkts[:8]]}")
