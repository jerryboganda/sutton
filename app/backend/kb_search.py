"""Unified search, uncarded-packet fallback, study-pool resolution, and dossier export helpers."""

from __future__ import annotations

import bisect
import html
import json
import re
import sqlite3
import threading
from collections import OrderedDict, defaultdict
from typing import Any, Callable

from .lexicon import Lexicon, build_once, get_lexicon, kb_identity
from .search_plan import APART, DOUBT, NEARBY, TERM, Leaf, Node, SearchPlan, build_search_plan
from .textnorm import Doc


def _has_table(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_cols(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}


def item_exists(kb: sqlite3.Connection, item_id: str) -> bool:
    """Return True if item_id maps to a synthesized card or an uncarded packet."""
    if kb.execute("SELECT 1 FROM cards WHERE card_id = ?", (item_id,)).fetchone():
        return True
    if _has_table(kb, "packets") and kb.execute("SELECT 1 FROM packets WHERE packet_id = ?", (item_id,)).fetchone():
        return True
    return False


def existing_item_ids(kb: sqlite3.Connection, item_ids: list[str]) -> set[str]:
    """Subset of item_ids that are real cards or packets."""
    found: set[str] = set()
    has_packets = _has_table(kb, "packets")
    for start in range(0, len(item_ids), 900):
        batch = item_ids[start : start + 900]
        ph = ",".join("?" for _ in batch)
        found.update(r["card_id"] for r in kb.execute(f"SELECT card_id FROM cards WHERE card_id IN ({ph})", batch).fetchall())
        if has_packets:
            found.update(r["packet_id"] for r in kb.execute(f"SELECT packet_id FROM packets WHERE packet_id IN ({ph})", batch).fetchall())
    return found


def get_chapter_items(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    user: dict[str, Any],
    chapter_id: str,
    dedup: bool | None = None,
) -> dict[str, Any] | None:
    """Fetch chapter metadata, synthesized cards, uncarded fallback packets, and flowcharts."""
    apply_dedup = user["dedup_ch91_92"] if dedup is None else dedup
    ch = kb.execute("SELECT * FROM chapters WHERE chapter_id = ?", (chapter_id,)).fetchone()
    if not ch:
        return None

    sql = (
        "SELECT card_id, chapter_id, volume, tier, topic_title, card_order, word_count_source, "
        "word_count_study, dedup_role, overlap_primary_card_id, overlap_score, "
        "has_tables, has_figures, has_flowcharts, has_boxes, card_json "
        "FROM cards WHERE chapter_id = ?"
    )
    if apply_dedup and chapter_id in ("V2_Ch91", "V2_Ch92"):
        sql += " AND dedup_role != 'redundant_overview'"
    sql += " ORDER BY card_order"
    rows = kb.execute(sql, (chapter_id,)).fetchall()
    # How many cards the toggle can actually hide here, so the UI can say "nothing to hide" instead of a dead switch.
    redundant_total = (
        int(kb.execute("SELECT COUNT(*) FROM cards WHERE chapter_id = ? AND dedup_role = 'redundant_overview'", (chapter_id,)).fetchone()[0])
        if chapter_id in ("V2_Ch91", "V2_Ch92")
        else 0
    )

    flowcharts = [
        dict(r)
        for r in kb.execute(
            "SELECT figure_id, label, caption, media_rel, entry_node, rules_json, key_cutoffs_json, summary_bullets_json FROM flowcharts WHERE chapter_id = ?",
            (chapter_id,),
        ).fetchall()
    ]
    for fc in flowcharts:
        fc["rules"] = json.loads(fc.pop("rules_json"))
        fc["key_cutoffs"] = json.loads(fc.pop("key_cutoffs_json"))
        fc["summary_bullets"] = json.loads(fc.pop("summary_bullets_json"))

    prog = {
        r["card_id"]: {"mastered": bool(r["mastered"]), "bookmarked": bool(r["bookmarked"])}
        for r in udb.execute(
            "SELECT card_id, mastered, bookmarked FROM user_card_progress WHERE user_id = ?",
            (user["user_id"],),
        ).fetchall()
    }

    items_by_order: list[tuple[int, dict[str, Any]]] = []
    seen_ids: set[str] = set()
    for r in rows:
        doc = json.loads(r["card_json"])
        body = doc["card"]
        p = prog.get(r["card_id"], {"mastered": False, "bookmarked": False})
        seen_ids.add(r["card_id"])
        items_by_order.append(
            (
                int(r["card_order"]),
                {
                    "card_id": r["card_id"],
                    "chapter_id": r["chapter_id"],
                    "tier": r["tier"],
                    "topic_title": r["topic_title"],
                    "core_pattern": body.get("core_pattern", ""),
                    "modality_of_choice": body.get("modality_of_choice", ""),
                    "word_count_source": r["word_count_source"],
                    "word_count_study": r["word_count_study"],
                    "dedup_role": r["dedup_role"],
                    "overlap_primary_card_id": r["overlap_primary_card_id"],
                    "has_tables": bool(r["has_tables"]),
                    "has_figures": bool(r["has_figures"]),
                    "has_flowcharts": bool(r["has_flowcharts"]),
                    "has_boxes": bool(r["has_boxes"]),
                    "flashcard_count": len(body.get("flashcards", []) or []),
                    "mastered": p["mastered"],
                    "bookmarked": p["bookmarked"],
                    "is_raw_fallback": False,
                },
            )
        )

    if _has_table(kb, "packets"):
        raw_pkts = kb.execute(
            "SELECT * FROM packets WHERE chapter_id = ? AND is_synthesized = 0 ORDER BY packet_order",
            (chapter_id,),
        ).fetchall()
        for pk in raw_pkts:
            pid = pk["packet_id"]
            if pid in seen_ids:
                continue
            p = prog.get(pid, {"mastered": False, "bookmarked": False})
            t_ids = json.loads(pk["table_ids_json"])
            f_ids = json.loads(pk["figure_ids_json"])
            b_ids = json.loads(pk["box_ids_json"])
            items_by_order.append(
                (
                    int(pk["packet_order"]),
                    {
                        "card_id": pid,
                        "chapter_id": pk["chapter_id"],
                        "tier": pk["tier"],
                        "topic_title": pk["topic_title"],
                        "core_pattern": "Verbatim Sutton 8e source section (prose, tables, boxes & figures available immediately).",
                        "modality_of_choice": "Verbatim Source",
                        "word_count_source": int(pk["word_count"]),
                        "word_count_study": int(pk["word_count"]),
                        "dedup_role": "unique",
                        "overlap_primary_card_id": None,
                        "has_tables": bool(t_ids),
                        "has_figures": bool(f_ids),
                        "has_flowcharts": False,
                        "has_boxes": bool(b_ids),
                        "flashcard_count": 0,
                        "mastered": p["mastered"],
                        "bookmarked": p["bookmarked"],
                        "is_raw_fallback": True,
                    },
                )
            )

    items_by_order.sort(key=lambda pair: (pair[0], pair[1]["card_id"]))
    ch_dict = dict(ch)
    ch_dict["packet_count"] = len(items_by_order)
    return {
        "chapter": ch_dict,
        "cards": [item for _, item in items_by_order],
        "flowcharts": flowcharts,
        "dedup_applied": apply_dedup,
        "dedup_redundant_total": redundant_total,
        "dedup_hidden": redundant_total if apply_dedup else 0,
    }


# --------------------------------------------------------------------------------------------
# Attachments. A table/figure/box can be attached to several topics; its owner columns keep only
# the first, so the packet's own id lists are the authority for what a card or packet shows.
# --------------------------------------------------------------------------------------------


def _attachment_ids(kb: sqlite3.Connection, item_id: str, doc: dict[str, Any] | None = None) -> tuple[list[str], list[str], list[str]]:
    """(table ids, box ids, figure ids) attached to a card or packet."""
    if _has_table(kb, "packets"):
        pkt = kb.execute(
            "SELECT table_ids_json, box_ids_json, figure_ids_json FROM packets WHERE packet_id = ?", (item_id,)
        ).fetchone()
        if pkt:
            return json.loads(pkt["table_ids_json"]), json.loads(pkt["box_ids_json"]), json.loads(pkt["figure_ids_json"])
    if doc:
        return (
            [t["table_id"] for t in doc.get("attached_tables", []) or [] if t.get("table_id")],
            [b["box_id"] for b in doc.get("attached_boxes", []) or [] if b.get("box_id")],
            [f["figure_id"] for f in doc.get("attached_figures", []) or [] if f.get("figure_id")],
        )
    return [], [], []


def _attached_rows(kb: sqlite3.Connection, table: str, id_col: str, item_id: str, ids: list[str]) -> list[sqlite3.Row]:
    cols = _table_cols(kb, table)
    clauses = ["card_id = ?"]
    params: list[Any] = [item_id]
    if "packet_id" in cols:
        clauses.append("packet_id = ?")
        params.append(item_id)
    if ids:
        clauses.append(f"{id_col} IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    return kb.execute(f"SELECT * FROM {table} WHERE {' OR '.join(clauses)} ORDER BY {id_col}", params).fetchall()


def _figure_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    figures: list[dict[str, Any]] = []
    for f in rows:
        fd = dict(f)
        fd["images"] = json.loads(fd.pop("images_json"))
        fd["modalities"] = json.loads(fd.pop("modalities_json"))
        fd["heading_path"] = json.loads(fd.pop("heading_path_json"))
        figures.append(fd)
    return figures


def get_item_figures(kb: sqlite3.Connection, item_id: str) -> list[dict[str, Any]]:
    """Every figure attached to a card or packet (used by the reader and the blind TOACS spotter)."""
    _t, _b, fids = _attachment_ids(kb, item_id)
    return _figure_dicts(_attached_rows(kb, "figures", "figure_id", item_id, fids))


def _item_attachments(
    kb: sqlite3.Connection, item_id: str, doc: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """(tables, boxes, figures, flowcharts) for a card or packet."""
    tids, bids, fids = _attachment_ids(kb, item_id, doc)
    tables = [
        {
            "table_id": t["table_id"],
            "caption": t["caption"],
            "headers": json.loads(t["headers_json"]),
            "rows": json.loads(t["rows_json"]),
        }
        for t in _attached_rows(kb, "tables_data", "table_id", item_id, tids)
    ]
    if not tables and doc and doc.get("attached_tables"):
        tables = doc["attached_tables"]
    boxes = [
        {"box_id": b["box_id"], "label": b["label"], "title": b["title"], "items": json.loads(b["items_json"])}
        for b in _attached_rows(kb, "boxes_data", "box_id", item_id, bids)
    ]
    figures = _figure_dicts(_attached_rows(kb, "figures", "figure_id", item_id, fids))
    fc_ids = [f["figure_id"] for f in figures if f.get("is_flowchart")]
    flowcharts: list[dict[str, Any]] = []
    if fc_ids:
        ph = ",".join("?" for _ in fc_ids)
        for fc in kb.execute(f"SELECT * FROM flowcharts WHERE figure_id IN ({ph})", fc_ids).fetchall():
            d = dict(fc)
            d["rules"] = json.loads(d.pop("rules_json"))
            d["key_cutoffs"] = json.loads(d.pop("key_cutoffs_json"))
            d["summary_bullets"] = json.loads(d.pop("summary_bullets_json"))
            flowcharts.append(d)
    return tables, boxes, figures, flowcharts


def _fetch_study_set_ids(udb: sqlite3.Connection, uid: int, item_id: str) -> list[int]:
    if not _has_table(udb, "user_study_set_items"):
        return []
    rows = udb.execute(
        """
        SELECT i.study_set_id
        FROM user_study_set_items i
        JOIN user_study_sets s ON s.study_set_id = i.study_set_id
        WHERE s.user_id = ? AND i.item_id = ?
        """,
        (uid, item_id),
    ).fetchall()
    return [int(r["study_set_id"]) for r in rows]


def _chapter_siblings(kb: sqlite3.Connection, chapter_id: str, item_id: str) -> tuple[str | None, str | None]:
    items: list[tuple[int, str]] = [
        (int(r["card_order"]), r["card_id"])
        for r in kb.execute("SELECT card_order, card_id FROM cards WHERE chapter_id = ?", (chapter_id,)).fetchall()
    ]
    seen = {x[1] for x in items}
    if _has_table(kb, "packets"):
        for r in kb.execute(
            "SELECT packet_order, packet_id FROM packets WHERE chapter_id = ? AND is_synthesized = 0",
            (chapter_id,),
        ).fetchall():
            if r["packet_id"] not in seen:
                items.append((int(r["packet_order"]), r["packet_id"]))
    items.sort(key=lambda t: (t[0], t[1]))
    ordered = [x[1] for x in items]
    idx = ordered.index(item_id) if item_id in ordered else -1
    prev_id = ordered[idx - 1] if idx > 0 else None
    next_id = ordered[idx + 1] if 0 <= idx < len(ordered) - 1 else None
    return prev_id, next_id


def _ordered_chunks(kb: sqlite3.Connection, chunk_ids: list[str], quotes: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    if not chunk_ids:
        return []
    ph = ",".join("?" for _ in chunk_ids)
    by_id = {
        r["chunk_id"]: {
            "chunk_id": r["chunk_id"],
            "heading_path": json.loads(r["heading_path_json"]),
            "word_count": r["word_count"],
            "paragraphs": json.loads(r["paragraphs_json"]),
            "highlighted_quotes": (quotes or {}).get(r["chunk_id"], []),
        }
        for r in kb.execute(f"SELECT * FROM chunks WHERE chunk_id IN ({ph})", chunk_ids).fetchall()
    }
    return [by_id[c] for c in chunk_ids if c in by_id]


def get_card_or_packet_detail(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    user: dict[str, Any],
    item_id: str,
    *,
    fetch_highlights: Any,
    fetch_notes: Any,
    fetch_folders: Any,
) -> dict[str, Any] | None:
    """Return full CardDetailResponse for either a synthesized card or an uncarded Verbatim Source Packet."""
    uid = user["user_id"]
    row = kb.execute("SELECT * FROM cards WHERE card_id = ?", (item_id,)).fetchone()
    if row:
        ch = kb.execute("SELECT * FROM chapters WHERE chapter_id = ?", (row["chapter_id"],)).fetchone()
        doc = json.loads(row["card_json"])
        tables, boxes, figures, flowcharts = _item_attachments(kb, item_id, doc)
        relations = [
            {
                "related_card_id": r["related_card_id"],
                "chapter_id": r["chapter_id"],
                "volume": r["volume"],
                "topic_title": r["topic_title"],
                "score": r["score"],
                "cross_volume": bool(r["cross_volume"]),
                "shared_entities": json.loads(r["shared_entities_json"]),
            }
            for r in kb.execute(
                """
                SELECT cr.*, c.chapter_id, c.volume, c.topic_title
                FROM card_relations cr
                JOIN cards c ON c.card_id = cr.related_card_id
                WHERE cr.card_id = ?
                ORDER BY cr.score DESC
                """,
                (item_id,),
            ).fetchall()
        ]
        emergency_supplements = [
            dict(r)
            for r in kb.execute(
                "SELECT card_id, chapter_id, topic_title, dedup_role FROM cards WHERE overlap_primary_card_id = ?",
                (item_id,),
            ).fetchall()
        ]
        overlap_target = None
        if row["overlap_primary_card_id"]:
            ot = kb.execute(
                "SELECT card_id, chapter_id, topic_title FROM cards WHERE card_id = ?",
                (row["overlap_primary_card_id"],),
            ).fetchone()
            if ot:
                overlap_target = dict(ot)
        prev_id, next_id = _chapter_siblings(kb, row["chapter_id"], item_id)
        prog = udb.execute(
            "SELECT mastered, bookmarked, personal_note, views FROM user_card_progress WHERE user_id = ? AND card_id = ?",
            (uid, item_id),
        ).fetchone()
        return {
            "card_id": row["card_id"],
            "chapter": dict(ch) if ch else {"chapter_id": row["chapter_id"]},
            "tier": row["tier"],
            "writer_model": row["writer_model"],
            "gate2_model": row["gate2_model"],
            "word_count_source": row["word_count_source"],
            "word_count_study": row["word_count_study"],
            "dedup_role": row["dedup_role"],
            "overlap_target": overlap_target,
            "emergency_supplements": emergency_supplements,
            "card": doc["card"],
            "tables": tables,
            "boxes": boxes,
            "figures": figures,
            "flowcharts": flowcharts,
            "related_cards": relations,
            "prev_card_id": prev_id,
            "next_card_id": next_id,
            "progress": dict(prog) if prog else {"mastered": 0, "bookmarked": 0, "personal_note": "", "views": 0},
            "highlights": fetch_highlights(udb, uid, card_id=item_id),
            "notes": fetch_notes(udb, uid, card_id=item_id),
            "folders": fetch_folders(udb, uid),
            "study_set_ids": _fetch_study_set_ids(udb, uid, item_id),
            "is_raw_fallback": False,
            "raw_chunks": [],
        }

    # Uncarded packet fallback
    if not _has_table(kb, "packets"):
        return None
    pkt = kb.execute("SELECT * FROM packets WHERE packet_id = ?", (item_id,)).fetchone()
    if not pkt:
        return None
    ch = kb.execute("SELECT * FROM chapters WHERE chapter_id = ?", (pkt["chapter_id"],)).fetchone()
    raw_chunks = _ordered_chunks(kb, json.loads(pkt["chunk_ids_json"]))
    tables, boxes, figures, flowcharts = _item_attachments(kb, item_id)

    prev_id, next_id = _chapter_siblings(kb, pkt["chapter_id"], item_id)
    prog = udb.execute(
        "SELECT mastered, bookmarked, personal_note, views FROM user_card_progress WHERE user_id = ? AND card_id = ?",
        (uid, item_id),
    ).fetchone()

    synthetic_card = {
        "topic_title": pkt["topic_title"],
        "exam_tier": pkt["tier"],
        "core_pattern": "Verbatim Sutton 8e textbook section (full source prose, tables, boxes & figures ready; 1-screen synthesis queued).",
        "modality_of_choice": "Verbatim Sutton Source",
        "key_imaging_findings": [],
        "top_differentials": [],
        "cutoffs_and_staging": [],
        "pitfalls_and_contraindications": [],
        "next_best_step": "Read verbatim Sutton prose and figures below.",
        "toacs_viva_script": "",
        "bullets_with_provenance": [],
        "flashcards": [],
        "entities": {"diseases": [], "signs": [], "modalities": [], "lexicons_staging": []},
        "skipped_fluff_summary": "",
    }
    return {
        "card_id": item_id,
        "chapter": dict(ch) if ch else {"chapter_id": pkt["chapter_id"]},
        "tier": pkt["tier"],
        "writer_model": "verbatim-source",
        "gate2_model": "verbatim-epub",
        "word_count_source": int(pkt["word_count"]),
        "word_count_study": int(pkt["word_count"]),
        "dedup_role": "unique",
        "overlap_target": None,
        "emergency_supplements": [],
        "card": synthetic_card,
        "tables": tables,
        "boxes": boxes,
        "figures": figures,
        "flowcharts": flowcharts,
        "related_cards": [],
        "prev_card_id": prev_id,
        "next_card_id": next_id,
        "progress": dict(prog) if prog else {"mastered": 0, "bookmarked": 0, "personal_note": "", "views": 0},
        "highlights": fetch_highlights(udb, uid, card_id=item_id),
        "notes": fetch_notes(udb, uid, card_id=item_id),
        "folders": fetch_folders(udb, uid),
        "study_set_ids": _fetch_study_set_ids(udb, uid, item_id),
        "is_raw_fallback": True,
        "raw_chunks": raw_chunks,
    }


def get_item_sources(kb: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
    """Return verbatim EPUB source chunks and provenance quotes for a card or uncarded packet."""
    row = kb.execute("SELECT chunk_ids_json, card_json FROM cards WHERE card_id = ?", (item_id,)).fetchone()
    cited_quotes: dict[str, list[str]] = {}
    bullets: list[dict[str, Any]] = []
    if row:
        cids = json.loads(row["chunk_ids_json"])
        doc = json.loads(row["card_json"])
        bullets = doc["card"].get("bullets_with_provenance", [])
        for b in bullets:
            for cid in b.get("source_chunk_ids", []):
                if cid not in cids and "_C" in cid:
                    cids.append(cid)
                cited_quotes.setdefault(cid, []).append(b.get("supporting_quote", ""))
    elif _has_table(kb, "packets"):
        pkt = kb.execute("SELECT chunk_ids_json FROM packets WHERE packet_id = ?", (item_id,)).fetchone()
        if not pkt:
            return None
        cids = json.loads(pkt["chunk_ids_json"])
    else:
        return None
    return {"card_id": item_id, "chunks": _ordered_chunks(kb, cids, cited_quotes), "bullets_with_provenance": bullets}


# --------------------------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------------------------


def _utf16_spans(text: str, spans: list[tuple[int, int]]) -> list[list[int]]:
    """Character offsets as a browser counts them (a character outside the basic plane counts as two)."""
    if text.isascii() or max(text) <= "\uffff":
        return [[a, b] for a, b in spans]
    at: dict[int, int] = {}
    extra = 0
    pos = 0
    for point in sorted({p for span in spans for p in span}):
        while pos < point:
            if text[pos] > "\uffff":
                extra += 1
            pos += 1
        at[point] = point + extra
    return [[at[a], at[b]] for a, b in spans]


def get_item_term_marks(
    kb: sqlite3.Connection, item_id: str, *, q: str, exact: bool = False, loose: bool = False
) -> dict[str, Any] | None:
    """Where a search is printed in everything the reader shows of one study item.

    The marks are found by the search's own rules (word forms, a word or two in between, acronyms in capitals
    and in the right chapter), so what is marked is exactly what made the item a hit. `marks` maps a text of
    the item, as the card and source responses give it, to its [start, end) ranges. `unprinted` names what the
    search matched that the reader does not print as text of the item. `loose` is for an item listed as a
    looser mention: the single words of the term are marked as well."""
    row = kb.execute("SELECT chapter_id, topic_title, card_json FROM cards WHERE card_id = ?", (item_id,)).fetchone()
    texts: list[str] = []
    tags: list[str] = []
    if row:
        chapter_id = row["chapter_id"]
        doc = json.loads(row["card_json"])
        card = doc.get("card") or {}
        texts.extend([row["topic_title"] or "", str(card.get("topic_title") or "")])
        for key in ("core_pattern", "modality_of_choice", "next_best_step", "toacs_viva_script"):
            texts.append(str(card.get(key) or ""))
        for key in ("key_imaging_findings", "top_differentials", "cutoffs_and_staging", "pitfalls_and_contraindications"):
            texts.extend(str(x) for x in card.get(key) or [])
        for fc in card.get("flashcards") or []:
            texts.extend([str(fc.get("front") or ""), str(fc.get("back") or "")])
        tags = [str(x) for values in (card.get("entities") or {}).values() for x in values or []]
        tables, boxes, figures, flowcharts = _item_attachments(kb, item_id, doc)
    else:
        pkt = kb.execute("SELECT chapter_id, topic_title FROM packets WHERE packet_id = ?", (item_id,)).fetchone() if _has_table(kb, "packets") else None
        if not pkt:
            return None
        chapter_id = pkt["chapter_id"]
        texts.append(pkt["topic_title"] or "")
        tables, boxes, figures, flowcharts = _item_attachments(kb, item_id)
    for t in tables:
        texts.extend([str(t.get("caption") or ""), *_cell_texts(t.get("headers")), *_cell_texts(t.get("rows"))])
    for b in boxes:
        texts.extend([str(b.get("label") or ""), str(b.get("title") or ""), *(str(x) for x in b.get("items") or [])])
    figure_notes: list[str] = []
    for f in figures:
        texts.extend([str(f.get("label") or ""), str(f.get("caption") or "")])
        figure_notes.extend([*(f.get("linked_signs") or "").split("; "), *(str(m) for m in f.get("modalities") or [])])
    for fc in flowcharts:
        texts.extend([str(fc.get("label") or ""), str(fc.get("caption") or ""), str(fc.get("entry_node") or "")])
        for rule in fc.get("rules") or []:
            texts.extend([str(rule.get("condition_path") or ""), str(rule.get("action_or_diagnosis") or "")])
        texts.extend(str(x) for x in [*(fc.get("key_cutoffs") or []), *(fc.get("summary_bullets") or [])])
    sources = get_item_sources(kb, item_id) or {}
    for chunk in sources.get("chunks") or []:
        texts.extend(str(h) for h in chunk.get("heading_path") or [])
        texts.extend(str(p.get("text") or "") for p in chunk.get("paragraphs") or [])
    for b in sources.get("bullets_with_provenance") or []:
        texts.extend([str(b.get("bullet") or ""), str(b.get("supporting_quote") or "")])

    plan = make_plan(kb, q, exact)
    marks: dict[str, list[list[int]]] = {}
    for text in dict.fromkeys(t for t in texts if t):
        spans = plan.spans(text, chapter_id, TERM, words=loose, doubtful=loose)
        if spans:
            marks[text] = _utf16_spans(text, spans)
    unprinted: list[dict[str, str]] = []
    for kind, values in (("tag", tags), ("figure", figure_notes)):
        for value in dict.fromkeys(v for v in values if v):
            if len(unprinted) < 8 and plan.spans(value, chapter_id, TERM, words=loose, doubtful=loose):
                unprinted.append({"kind": kind, "text": value})
    return {"card_id": item_id, "query": q, "exact": plan.exact, "loose": loose, "marks": marks, "unprinted": unprinted}

_ID_COLS = frozenset({"card_id", "chapter_id", "chunk_id", "packet_id", "box_id", "figure_id", "table_id"})
_CACHE_LOCK = threading.Lock()
_META_CACHE: "OrderedDict[tuple[str, int, int], _KbMeta]" = OrderedDict()
_SEARCH_CACHE: "OrderedDict[tuple[Any, ...], dict[str, Any]]" = OrderedDict()
_PHRASE_CACHE: "OrderedDict[tuple[Any, ...], Any]" = OrderedDict()
_SEARCH_CACHE_MAX_ROWS = 60000
_SEARCH_CACHE_MAX_ENTRIES = 64


class _KbMeta:
    """Card/packet lookup used to roll every hit up to the study item it belongs to."""

    def __init__(self, kb: sqlite3.Connection) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.cited_chunk_card: dict[str, str] = {}
        self.first_item: dict[str, str] = {}
        self.chapter_items: dict[str, list[str]] = defaultdict(list)
        self._title_docs: dict[str, Doc] = {}
        for r in kb.execute(
            "SELECT c.card_id, c.chapter_id, c.volume, c.tier, c.topic_title, c.card_order, c.chunk_ids_json, "
            "ch.title AS chapter_title, ch.chapter_num FROM cards c JOIN chapters ch ON ch.chapter_id = c.chapter_id"
        ).fetchall():
            self.items[r["card_id"]] = {
                "card_id": r["card_id"],
                "chapter_id": r["chapter_id"],
                "chapter_title": r["chapter_title"],
                "chapter_num": int(r["chapter_num"]),
                "volume": int(r["volume"]),
                "tier": int(r["tier"]),
                "topic_title": r["topic_title"],
                "item_order": int(r["card_order"]),
                "is_raw_fallback": False,
            }
            for chunk_id in json.loads(r["chunk_ids_json"]):
                self.cited_chunk_card.setdefault(chunk_id, r["card_id"])
        if _has_table(kb, "packets"):
            for r in kb.execute(
                "SELECT p.packet_id, p.chapter_id, p.volume, p.tier, p.topic_title, p.packet_order, "
                "ch.title AS chapter_title, ch.chapter_num FROM packets p JOIN chapters ch ON ch.chapter_id = p.chapter_id"
            ).fetchall():
                if r["packet_id"] in self.items:
                    continue
                self.items[r["packet_id"]] = {
                    "card_id": r["packet_id"],
                    "chapter_id": r["chapter_id"],
                    "chapter_title": r["chapter_title"],
                    "chapter_num": int(r["chapter_num"]),
                    "volume": int(r["volume"]),
                    "tier": int(r["tier"]),
                    "topic_title": r["topic_title"],
                    "item_order": int(r["packet_order"]),
                    "is_raw_fallback": True,
                }
        for info in sorted(self.items.values(), key=lambda x: (x["chapter_id"], x["item_order"], x["card_id"])):
            self.chapter_items[info["chapter_id"]].append(info["card_id"])
            self.first_item.setdefault(info["chapter_id"], info["card_id"])


    def title_doc(self, key: str, title: str) -> Doc:
        """A title prepared for matching (item titles and chapter titles are matched on every search)."""
        doc = self._title_docs.get(key)
        if doc is None:
            doc = self._title_docs[key] = Doc(title or "")
        return doc


def _kb_meta(kb: sqlite3.Connection) -> _KbMeta:
    ident = kb_identity(kb)
    if ident is None:
        return _KbMeta(kb)

    def lookup() -> _KbMeta | None:
        with _CACHE_LOCK:
            hit = _META_CACHE.get(ident)
            if hit is not None:
                _META_CACHE.move_to_end(ident)
            return hit

    def build() -> _KbMeta:
        built = _KbMeta(kb)
        with _CACHE_LOCK:
            _META_CACHE[ident] = built
            while len(_META_CACHE) > 3:
                _META_CACHE.popitem(last=False)
        return built

    return build_once(("meta", ident), lookup, build)


def make_plan(kb: sqlite3.Connection, q: str, exact: bool = False) -> SearchPlan:
    """Build the search plan for a query against this KB (aliases, acronym meanings, word forms)."""
    lex = get_lexicon(kb)
    ident = kb_identity(kb)
    has_chunks_fts = _has_table(kb, "chunks_fts")

    def cached(kind: str, seq: tuple[str, ...], compute: Any) -> Any:
        if ident is None:
            return compute()
        key = (ident, kind, seq)
        with _CACHE_LOCK:
            if key in _PHRASE_CACHE:
                _PHRASE_CACHE.move_to_end(key)
                return _PHRASE_CACHE[key]
        value = compute()
        with _CACHE_LOCK:
            _PHRASE_CACHE[key] = value
            while len(_PHRASE_CACHE) > 4000:
                _PHRASE_CACHE.popitem(last=False)
        return value

    text_layers = tuple(t for t in ("chunks_fts", "tables_fts", "boxes_fts", "figures_fts") if _has_table(kb, t))

    def phrase_chapters(seq: tuple[str, ...]) -> frozenset[str]:
        """Chapters whose source text (prose, tables, boxes, captions) prints this phrase."""
        if not text_layers or not seq:
            return frozenset()

        def compute() -> frozenset[str]:
            found: set[str] = set()
            expr = '"' + " ".join(seq) + '"*'
            for table in text_layers:
                try:
                    found.update(r[0] for r in kb.execute(f"SELECT DISTINCT chapter_id FROM {table} WHERE {table} MATCH ?", (expr,)))
                except sqlite3.Error:
                    continue
            return frozenset(found)

        return cached("chapters", seq, compute)

    def phrase_exists(seq: tuple[str, ...]) -> bool:
        if not has_chunks_fts or not seq:
            return False

        def compute() -> bool:
            try:
                rows = kb.execute(
                    "SELECT 1 FROM chunks_fts WHERE chunks_fts MATCH ? LIMIT 2", ('"' + " ".join(seq) + '"',)
                ).fetchall()
            except sqlite3.Error:
                return False
            return len(rows) >= 2

        return cached("exists", seq, compute)

    def printed(expr: str) -> bool:
        """Does any passage or card match this FTS expression at all?"""

        def compute() -> bool:
            try:
                for table in ("chunks_fts", "cards_fts"):
                    if _has_table(kb, table) and kb.execute(f"SELECT 1 FROM {table} WHERE {table} MATCH ? LIMIT 1", (expr,)).fetchone():
                        return True
            except sqlite3.Error:
                return True
            return False

        return cached("printed", (expr,), compute)

    return build_search_plan(
        q, exact=exact, lexicon=lex, phrase_chapters=phrase_chapters, phrase_exists=phrase_exists, printed=printed
    )


def plan_summary(kb: sqlite3.Connection, q: str, exact: bool = False) -> dict[str, Any]:
    plan = make_plan(kb, q, exact)
    return {
        "query": q,
        "exact": plan.exact,
        "expanded_terms": list(plan.expanded_terms),
        "highlight_terms": list(plan.highlight_terms),
        "expansion_notes": list(plan.notes),
    }


def warm_caches(kb: sqlite3.Connection) -> None:
    """Read the KB file in and build its lexicon, lookup tables and row texts ahead of the first search."""
    get_lexicon(kb)
    _kb_meta(kb)
    ident = kb_identity(kb)
    if ident is None:
        return
    for name, spec in _layer_specs(kb).items():
        fts_table, fts_id, base_table, alias = spec["fts_table"], spec["fts_id"], spec["base_table"], spec["alias"]
        if not (_has_table(kb, fts_table) and _has_table(kb, base_table)):
            continue
        rows = kb.execute(
            f"SELECT {spec['columns']} FROM {base_table} {alias} JOIN chapters ch ON ch.chapter_id = {alias}.chapter_id"
        ).fetchall()
        for r in rows:
            _row_text(kb, ident, name, r)


def _entity_candidates(lex: Lexicon, plan: SearchPlan) -> set[int]:
    """Positions of the Correlator entities whose name has the words of every part of the plan (checked exactly afterwards)."""
    words, vocab = lex.entity_words, lex.entity_vocab

    def leaf_ids(lf: Leaf) -> set[int]:
        acc: set[int] | None = None
        last = len(lf.tokens) - 1
        for k, tok in enumerate(lf.tokens):
            ids: set[int] = set()
            if lf.prefix and k == last:
                i = bisect.bisect_left(vocab, tok)
                while i < len(vocab) and vocab[i].startswith(tok):
                    ids.update(words[vocab[i]])
                    i += 1
            else:
                ids.update(words.get(tok, ()))
                if lf.guard and last == 0:
                    ids.update(words.get(tok + "s", ()))
            acc = ids if acc is None else (acc & ids)
            if not acc:
                return set()
        return acc or set()

    def node_ids(node: Node) -> set[int]:
        if isinstance(node, Leaf):
            return leaf_ids(node)
        parts = [node_ids(c) for c in node.children]
        if not parts:
            return set()
        return set().union(*parts) if node.op == "any" else set.intersection(*parts)

    result: set[int] | None = None
    for slot in plan.slots:
        ids = node_ids(slot)
        result = ids if result is None else (result & ids)
        if not result:
            return set()
    return result or set()


def _match_entities(kb: sqlite3.Connection, plan: SearchPlan) -> list[dict[str, Any]]:
    """Correlator entities whose name really contains the searched term (whole words; acronyms in capitals)."""
    if not plan.slots:
        return []
    lex = get_lexicon(kb)
    wanted = {t.lower() for t in plan.expanded_terms}
    scored: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for pos in _entity_candidates(lex, plan):
        ent = lex.entities[pos]
        if not plan.matches_fully(ent["_doc"], None, TERM):
            continue
        direct = ent["canonical_key"] in wanted or ent["display_name"].lower() in wanted
        scored.append(
            ((not direct, not ent["spans_both_volumes"], -ent["chapter_count"], -ent["card_count"], ent["display_name"]), ent)
        )
    scored.sort(key=lambda pair: pair[0])
    return [ent for _key, ent in scored]


def match_entity_ids(kb: sqlite3.Connection, q: str) -> list[int]:
    """Ids of Correlator entities matching a query, best first."""
    return [int(ent["entity_id"]) for ent in _match_entities(kb, make_plan(kb, q))]


def _snippet(text: str, *patterns: re.Pattern[str] | None, width: int = 150) -> str:
    """Plain-text excerpt around the first match of the first pattern that matches, with the match in [brackets]."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return ""
    m = None
    for rx in patterns:
        m = rx.search(clean) if rx else None
        if m:
            break
    if not m:
        return clean[:width] + ("..." if len(clean) > width else "")
    lo = max(0, m.start() - 55)
    hi = min(len(clean), m.end() + 95)
    return f"{'...' if lo > 0 else ''}{clean[lo:m.start()]}[{m.group(0)}]{clean[m.end():hi]}{'...' if hi < len(clean) else ''}"


def _fts_text_expr(kb: sqlite3.Connection, fts_table: str) -> str:
    cols = [r["name"] for r in kb.execute(f"PRAGMA table_info({fts_table})").fetchall() if r["name"] not in _ID_COLS]
    return " || ' \n ' || ".join(f"COALESCE({fts_table}.{c}, '')" for c in cols) or "''"


_SOURCE_OF_LAYER = {"cards": "card", "chunks": "source_prose", "figures": "figure", "tables": "table", "boxes": "box"}
_SOURCE_PRIORITY = {"cards": 0, "figures": 1, "tables": 1, "boxes": 1, "chunks": 2}
_ITEM_REF_KEYS = ("card_id", "chapter_id", "chapter_title", "volume", "tier", "topic_title", "is_raw_fallback")
_CORRELATOR_PREVIEW = 12
# A row whose index text has the words of a term close together is a hit only if they are close together inside
# one paragraph, bullet, cell or caption (the index joins those without a break).
_PIECEWISE_TERM_CHECK = True
_CLOSENESS = {NEARBY: "nearby", APART: "apart", DOUBT: "other_sense"}


def _layer_specs(kb: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """How each of the six searchable layers is stored: FTS table, base table and the columns a result needs."""

    def packet_col(alias: str, table: str) -> str:
        return f"{alias}.packet_id" if "packet_id" in _table_cols(kb, table) else "NULL AS packet_id"

    chapter_cols = "ch.volume, ch.tier, ch.title AS chapter_title, ch.chapter_num"
    return {
        "cards": {
            "fts_table": "cards_fts", "fts_id": "card_id", "base_table": "cards", "alias": "c", "tier_col": "c.tier",
            "columns": "c.card_id, c.chapter_id, c.volume, c.tier, c.topic_title, c.dedup_role, c.card_order, ch.title AS chapter_title, ch.chapter_num",
            "snippet": True, "with_text": False, "like_cols": ["c.topic_title", "c.card_json"],
        },
        "chunks": {
            "fts_table": "chunks_fts", "fts_id": "chunk_id", "base_table": "chunks", "alias": "ck", "tier_col": "ch.tier",
            "columns": f"ck.chunk_id, ck.chapter_id, {packet_col('ck', 'chunks')}, ck.heading_path_json, {chapter_cols}",
            "snippet": True, "with_text": False, "like_cols": ["ck.plain_text", "ck.heading_path_json"],
        },
        "figures": {
            "fts_table": "figures_fts", "fts_id": "figure_id", "base_table": "figures", "alias": "f", "tier_col": "ch.tier",
            "columns": f"f.figure_id, f.chapter_id, f.card_id, {packet_col('f', 'figures')}, f.label, f.caption, f.media_rel, f.is_flowchart, f.linked_signs, {chapter_cols}",
            "snippet": False, "with_text": False, "like_cols": ["f.label", "f.caption", "f.linked_signs"],
        },
        "tables": {
            "fts_table": "tables_fts", "fts_id": "table_id", "base_table": "tables_data", "alias": "t", "tier_col": "ch.tier",
            "columns": f"t.table_id, t.chapter_id, t.card_id, {packet_col('t', 'tables_data')}, t.caption, {chapter_cols}",
            "snippet": False, "with_text": True, "like_cols": ["t.caption", "t.plain_text"],
        },
        "boxes": {
            "fts_table": "boxes_fts", "fts_id": "box_id", "base_table": "boxes_data", "alias": "b", "tier_col": "ch.tier",
            "columns": f"b.box_id, b.chapter_id, b.card_id, {packet_col('b', 'boxes_data')}, b.label, b.title, {chapter_cols}",
            "snippet": False, "with_text": True, "like_cols": ["b.plain_text"],
        },
        "flowcharts": {
            "fts_table": "flowcharts_fts", "fts_id": "figure_id", "base_table": "flowcharts", "alias": "fc", "tier_col": "ch.tier",
            "columns": f"fc.figure_id, fc.chapter_id, fc.label, fc.caption, fc.entry_node, fc.media_rel, {chapter_cols}",
            "snippet": False, "with_text": False, "like_cols": ["fc.caption", "fc.entry_node", "fc.rules_json", "fc.key_cutoffs_json"],
        },
    }


def _layer_rowids(kb: sqlite3.Connection, fts_table: str, fts_query: str) -> set[int] | None:
    """Row ids an FTS expression matches in one layer; None when FTS cannot answer."""
    if not fts_query or not _has_table(kb, fts_table):
        return None
    try:
        return {r[0] for r in kb.execute(f"SELECT rowid FROM {fts_table} WHERE {fts_table} MATCH ?", (fts_query,))}
    except sqlite3.OperationalError:
        return None


def _card_parts(card: dict[str, Any], title: str = "") -> list[tuple[str, str]]:
    """Every separate piece of text of a study card that the search index holds, with the kind of each piece:
    t the title, x the core pattern, a finding or a cutoff, d a differential, p a pitfall, m the modality of
    choice, n the next best step, v the viva script, f a flashcard, g an entity tag, q a bullet and its quoted
    sentence in the source."""
    out: list[tuple[str, str]] = [("t", title or card.get("topic_title") or "")]
    for kind, key in (("x", "core_pattern"), ("m", "modality_of_choice"), ("n", "next_best_step"), ("v", "toacs_viva_script")):
        out.append((kind, str(card.get(key) or "")))
    for kind, key in (("x", "key_imaging_findings"), ("d", "top_differentials"), ("x", "cutoffs_and_staging"), ("p", "pitfalls_and_contraindications")):
        out.extend((kind, str(x)) for x in card.get(key) or [])
    for values in (card.get("entities") or {}).values():
        out.extend(("g", str(x)) for x in values or [])
    for b in card.get("bullets_with_provenance") or []:
        out.extend([("q", str(b.get("bullet") or "")), ("q", str(b.get("supporting_quote") or ""))])
    for fc in card.get("flashcards") or []:
        out.extend([("f", str(fc.get("front") or "")), ("f", str(fc.get("back") or ""))])
    return [(kind, t) for kind, t in out if t]


def _card_pieces(card: dict[str, Any], title: str = "") -> list[str]:
    return [t for _kind, t in _card_parts(card, title)]


def _cell_texts(rows: Any) -> list[str]:
    return [str(cell.get("text") or "") if isinstance(cell, dict) else str(cell or "") for row in rows or [] for cell in row or []]


_ROW_TEXT_CACHE: "OrderedDict[tuple[Any, ...], tuple[str, str]]" = OrderedDict()
_ROW_TEXT_CACHE_MAX = 40000
_ROW_ID_COL = {"cards": "card_id", "chunks": "chunk_id", "figures": "figure_id", "tables": "table_id", "boxes": "box_id", "flowcharts": "figure_id"}


def _row_entry(kb: sqlite3.Connection, ident: Any, name: str, r: sqlite3.Row) -> tuple[str, str]:
    """One row of a search layer as its separate pieces, one per line, and the kind of each line (see _row_parts).

    The search index joins the bullets, tags, cells and paragraphs of a row with a blank, so 'CT' at the end of
    one tag and 'angiography' at the start of the next look like the term to it. Read line by line they do not."""
    key = (ident, name, r[_ROW_ID_COL[name]])
    if ident is not None:
        with _CACHE_LOCK:
            hit = _ROW_TEXT_CACHE.get(key)
            if hit is not None:
                _ROW_TEXT_CACHE.move_to_end(key)
                return hit
    parts = [(kind, p) for kind, p in _row_parts(kb, name, r) if p]
    entry = ("\n".join(p.replace("\r", " ").replace("\n", " ") for _kind, p in parts), "".join(kind for kind, _p in parts))
    if ident is not None:
        with _CACHE_LOCK:
            _ROW_TEXT_CACHE[key] = entry
            while len(_ROW_TEXT_CACHE) > _ROW_TEXT_CACHE_MAX:
                _ROW_TEXT_CACHE.popitem(last=False)
    return entry


def _row_text(kb: sqlite3.Connection, ident: Any, name: str, r: sqlite3.Row) -> str:
    return _row_entry(kb, ident, name, r)[0]


def _row_entry_by_id(kb: sqlite3.Connection, ident: Any, name: str, row_id: str) -> tuple[str, str] | None:
    """_row_entry for a row known only by its id (the texts of all rows are normally in memory already)."""
    if ident is not None:
        with _CACHE_LOCK:
            hit = _ROW_TEXT_CACHE.get((ident, name, row_id))
            if hit is not None:
                return hit
    spec = _layer_specs(kb)[name]
    alias = spec["alias"]
    r = kb.execute(
        f"SELECT {spec['columns']} FROM {spec['base_table']} {alias} JOIN chapters ch ON ch.chapter_id = {alias}.chapter_id "
        f"WHERE {alias}.{spec['fts_id']} = ?",
        (row_id,),
    ).fetchone()
    return _row_entry(kb, ident, name, r) if r else None


def _row_parts(kb: sqlite3.Connection, name: str, r: sqlite3.Row) -> list[tuple[str, str]]:
    """The separate pieces of text behind one row of a search layer, each with its kind: t title, h heading,
    l label, c caption (of a box: its title), x text (paragraph, bullet, cell, list item), g tag, q quoted source."""
    if name == "cards":
        row = kb.execute("SELECT card_json FROM cards WHERE card_id = ?", (r["card_id"],)).fetchone()
        return _card_parts(json.loads(row["card_json"]).get("card") or {}, r["topic_title"]) if row else []
    if name == "chunks":
        row = kb.execute("SELECT paragraphs_json FROM chunks WHERE chunk_id = ?", (r["chunk_id"],)).fetchone()
        paragraphs = json.loads(row["paragraphs_json"]) if row else []
        return [*(("h", str(h)) for h in json.loads(r["heading_path_json"])), *(("x", str(p.get("text") or "")) for p in paragraphs)]
    if name == "figures":
        row = kb.execute("SELECT modalities_json FROM figures WHERE figure_id = ?", (r["figure_id"],)).fetchone()
        tags = [*(row and json.loads(row["modalities_json"]) or []), *(r["linked_signs"] or "").split("; ")]
        return [("l", r["label"] or ""), ("c", r["caption"] or ""), *(("g", str(x)) for x in tags)]
    if name == "tables":
        row = kb.execute("SELECT headers_json, rows_json FROM tables_data WHERE table_id = ?", (r["table_id"],)).fetchone()
        cells = [*_cell_texts(json.loads(row["headers_json"])), *_cell_texts(json.loads(row["rows_json"]))] if row else []
        return [("c", r["caption"] or ""), *(("x", cell) for cell in cells)]
    if name == "boxes":
        row = kb.execute("SELECT items_json FROM boxes_data WHERE box_id = ?", (r["box_id"],)).fetchone()
        return [("l", r["label"] or ""), ("c", r["title"] or ""), *(("x", str(x)) for x in (json.loads(row["items_json"]) if row else []))]
    if name == "flowcharts":
        row = kb.execute("SELECT rules_json, key_cutoffs_json, summary_bullets_json FROM flowcharts WHERE figure_id = ?", (r["figure_id"],)).fetchone()
        out = [("l", r["label"] or ""), ("c", r["caption"] or ""), ("x", r["entry_node"] or "")]
        if row:
            out.extend(("x", f"{rule.get('condition_path', '')} {rule.get('action_or_diagnosis', '')}") for rule in json.loads(row["rules_json"]))
            out.extend(("x", str(x)) for x in json.loads(row["key_cutoffs_json"]))
            out.extend(("x", str(x)) for x in json.loads(row["summary_bullets_json"]))
        return out
    return []


def _row_pieces(kb: sqlite3.Connection, name: str, r: sqlite3.Row) -> list[str]:
    return [p for _kind, p in _row_parts(kb, name, r)]


# What a result row shows of its item is cut at the match itself (see _excerpt). The index's own excerpt picks
# the passage with the most searched words in it, which is often not where the term is printed.
_PRECISE_EXCERPTS = True
# When several pieces of a row print the term, the excerpt is cut from the one a reader meets first on the card:
# its main text (core pattern, findings, differentials, cutoffs, pitfalls, a paragraph, a cell, a caption), then
# the next step and the modality, the viva script and the flashcards, a quoted source sentence, the title,
# heading or label (the row shows that already), and last what is only attached as a tag.
_EXCERPT_RANK = {"x": 0, "c": 0, "d": 0, "p": 0, "n": 1, "m": 1, "v": 2, "f": 2, "q": 3, "t": 4, "h": 4, "l": 4, "g": 5}
_CARD_LABELS = {
    "d": "Differential: ", "p": "Pitfall: ", "m": "Modality of choice: ", "n": "Next best step: ",
    "q": "In the source: ", "g": "Tag: ",
}
_CITATION_RX = re.compile(r"\s*\[\d+(?:\s*[,\u2013-]\s*\d+)*\]")  # '[8]', '[24,25]', '[81-83]': reference numbers
_NEWLINE_RX = re.compile("\n")
# characters shown before and after a match, by the number of separate places an excerpt has to show
_CUT_SIZES = {1: (55, 95), 2: (35, 60)}
_CUT_SIZE_MANY = (25, 45)
_MAX_CUTS = 3


def _clip(text: str, width: int) -> str:
    text = re.sub(r"\s+", " ", _CITATION_RX.sub("", text)).strip()
    if len(text) <= width:
        return text
    return text[:width].rsplit(" ", 1)[0].rstrip(" ,;:([") + "..."


def _cut(line: str, spans: list[tuple[int, int]], lo: int, hi: int, keep: tuple[int, int]) -> str:
    """`line` from about `lo` to about `hi`, with every span inside that stretch in [brackets]. The ends move to
    the nearest blank, but never into `keep` or into another span that lies inside the stretch.

    Reference numbers in the text around the spans are left out: the book prints them in square brackets too."""
    inside = [(a, b) for a, b in spans if lo <= a and b <= hi]
    keep_lo = min([keep[0], *(a for a, _b in inside)])
    keep_hi = max([keep[1], *(b for _a, b in inside)])
    if lo:
        space = line.find(" ", lo, keep_lo)
        lo = space + 1 if space != -1 else lo  # not from the middle of a word
    if hi < len(line):
        space = line.rfind(" ", keep_hi, hi)
        hi = space if space != -1 else hi
    out: list[str] = []
    pos = lo
    for a, b in spans:
        if a < pos:
            continue
        if b > hi:
            break
        out.append(_CITATION_RX.sub("", line[pos:a]))
        out.append(f"[{line[a:b]}]")
        pos = b
    out.append(_CITATION_RX.sub("", line[pos:hi]))
    body = re.sub(r"\s+", " ", "".join(out)).strip()
    return ("..." if lo else "") + body + ("..." if hi < len(line) else "")


def _join_cuts(cuts: list[str]) -> str:
    """Several cuts of one text, read as one line: 'a [x] b ... c [y] d'."""
    out = cuts[0]
    for nxt in cuts[1:]:
        out = out.removesuffix("...").rstrip() + " ... " + nxt.removeprefix("...").lstrip()
    return out


# pieces of one row an excerpt reads at most when the search has several separate terms
_EXCERPT_MAX_PIECES = 60


def _slot_spans(plan: SearchPlan, text: str, kinds: str, chapter_id: str | None) -> list[list[tuple[int, int]]]:
    """SearchPlan.spans_by_slot of a row, as far as its excerpt needs it.

    A row can be twenty thousand characters long and print the term fifty times, and the excerpt shows one
    place. So the row is read piece by piece, the pieces an excerpt prefers first (see _EXCERPT_RANK), and only
    pieces in which a printing of the term could begin. One term: reading stops at the first piece that prints
    it. Several separate terms: reading stops at a piece that prints them all, or after _EXCERPT_MAX_PIECES."""
    rx = plan.first_word_regex()
    doc = Doc(text)
    if rx is None or len(doc.low) != len(text):
        return plan.spans_by_slot(text, chapter_id, TERM)  # folding moved the characters: read it in one go
    breaks = [m.start() for m in _NEWLINE_RX.finditer(text)]
    lines = sorted({bisect.bisect_left(breaks, m.start()) for m in rx.finditer(doc.low)}, key=lambda no: (_EXCERPT_RANK.get(kinds[no], 1), no))
    out: list[list[tuple[int, int]]] = [[] for _slot in plan.slots]
    for line_no in lines[:_EXCERPT_MAX_PIECES]:
        lo = breaks[line_no - 1] + 1 if line_no else 0
        hi = breaks[line_no] if line_no < len(breaks) else len(text)
        found = plan.spans_by_slot(text[lo:hi], chapter_id, TERM)
        for slot, spans in enumerate(found):
            out[slot].extend((a + lo, b + lo) for a, b in spans)
        if found and all(found) or (len(out) == 1 and out[0]):
            break
    return [sorted(spans) for spans in out]


def _row_cuts(
    text: str,
    kinds: str,
    groups: list[list[tuple[int, int]]],
    brackets_of: Callable[[str], list[tuple[int, int]]] | None = None,
) -> list[tuple[str, str]]:
    """The places of a row that show why it is listed, as (kind of the piece, cut), best first.

    `groups` holds, for each thing the excerpt should show, where the row prints it. One place is enough when
    it shows them all; a search for several separate terms may need one place for each ('WHO classification':
    'WHO grade 4' in one bullet, 'classified as' in another). `brackets_of` says what is put in brackets in a
    piece that is shown; by default the places themselves."""
    marks = sorted((a, b, group) for group, spans in enumerate(groups) for a, b in spans)
    if not marks:
        return []
    breaks = [m.start() for m in _NEWLINE_RX.finditer(text)]
    in_line: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for mark in marks:
        in_line[bisect.bisect_left(breaks, mark[0])].append(mark)

    def bounds(line_no: int) -> tuple[int, int]:
        return (breaks[line_no - 1] + 1 if line_no else 0, breaks[line_no] if line_no < len(breaks) else len(text))

    def best_window(need: set[int], lead: int, tail: int) -> tuple[int, int, int, int, int, set[int]] | None:
        """(line, window start, window end, match start, match end, what the window shows)"""
        best: tuple[tuple[int, int, int], tuple[int, int, int, int, int, set[int]]] | None = None
        for line_no, line_marks in in_line.items():
            line_lo, line_hi = bounds(line_no)
            rank = _EXCERPT_RANK.get(kinds[line_no], 1)
            tried: set[int] = set()
            for a, b, group in line_marks:
                if group not in need or group in tried:
                    continue
                tried.add(group)  # the first printing of each in the piece is where a reader starts
                lo, hi = max(line_lo, a - lead), min(line_hi, b + tail)
                shown = {g for x, y, g in line_marks if g in need and lo <= x and y <= hi} | {group}
                key = (-len(shown), rank, a)
                if best is None or key < best[0]:
                    best = (key, (line_no, lo, hi, a, min(b, line_hi), shown))
        return best[1] if best else None

    need = {group for _a, _b, group in marks}
    windows = [best_window(need, *_CUT_SIZES[1])]
    if windows[0] is not None and windows[0][5] != need:
        sizes = _CUT_SIZES.get(len(need), _CUT_SIZE_MANY)
        windows = []
        left = set(need)
        while left and len(windows) < _MAX_CUTS:
            window = best_window(left, *sizes)
            if window is None:
                break
            windows.append(window)
            left -= window[5]
    # two windows that run into each other in the same piece are one cut
    merged: list[list[int]] = []
    for line_no, lo, hi, a, b, _shown in sorted((w[:5] + (0,) for w in windows if w is not None)):
        if merged and merged[-1][0] == line_no and lo <= merged[-1][2] + 15:
            merged[-1][2] = max(merged[-1][2], hi)
            merged[-1][4] = max(merged[-1][4], b)
        else:
            merged.append([line_no, lo, hi, a, b])
    cuts: list[tuple[int, int, str, str]] = []
    for line_no, lo, hi, a, b in merged:
        line_lo, line_hi = bounds(line_no)
        line = text[line_lo:line_hi]
        if brackets_of is not None:
            spans = brackets_of(line)
        else:
            spans = []
            for x, y, _group in in_line[line_no]:
                if spans and x < spans[-1][1] + line_lo:
                    spans[-1] = (spans[-1][0], max(spans[-1][1], y - line_lo))
                elif y <= line_hi:
                    spans.append((x - line_lo, y - line_lo))
        cut = _cut(line, spans, lo - line_lo, hi - line_lo, (a - line_lo, b - line_lo))
        cuts.append((_EXCERPT_RANK.get(kinds[line_no], 1), lo, kinds[line_no], cut))
    return [(kind, cut) for _rank, _lo, kind, cut in sorted(cuts)]


def _excerpt(
    kb: sqlite3.Connection, ident: Any, plan: SearchPlan, src: tuple[str, str, str], labelled: bool, level: int = TERM
) -> str | None:
    """What a result row shows of its item: the place that put it in the list, with the term in [brackets].

    The place is found by the rules of the search in the row's own pieces, so a row never shows words that
    merely stand near each other while the term itself is printed further on, and never brackets an acronym
    that is an ordinary word there. A looser mention (`level` above TERM) shows the words of the term that it
    does print, where they stand closest. `labelled` is for the row of a study item, which does not say by
    itself that the text is from a table, a box or a figure of the item."""
    name, row_id, chapter_id = src
    entry = _row_entry_by_id(kb, ident, name, row_id)
    if entry is None:
        return None
    text, kinds = entry
    if level == TERM:
        cuts = _row_cuts(text, kinds, _slot_spans(plan, text, kinds, chapter_id))
    else:
        # what the reader marks in an item that is only a looser mention: the single words of the term, and the
        # acronym in a chapter that seems to mean something else by it
        def marked(piece: str) -> list[tuple[int, int]]:
            return plan.spans(piece, chapter_id, TERM, words=True, doubtful=True)

        groups = [] if level == DOUBT else plan.loose_groups(text)
        cuts = _row_cuts(text, kinds, groups or [marked(text)], brackets_of=marked)
    if not cuts:
        return None

    def first(wanted: str) -> str:
        at = kinds.find(wanted)
        return text.split("\n", at + 1)[at] if at != -1 else ""

    def of(*wanted: str) -> str:
        found = [cut for kind, cut in cuts if kind in wanted]
        return _join_cuts(found) if found else ""

    if name == "cards":
        return _join_cuts([_CARD_LABELS.get(kind, "") + cut for kind, cut in cuts])
    if name == "chunks":
        heading, body = of("h"), of("x")
        if not heading:
            return body
        body = body or _clip(first("x"), 110)
        return f"Under the heading {heading}: {body}" if body else f"Heading: {heading}"
    if not labelled:
        return _join_cuts([cut for _kind, cut in cuts])
    caption, label = first("c"), first("l")
    in_label, in_caption, in_text, in_tags = of("l"), of("c"), of("x"), of("g")
    if name == "tables":
        head = in_caption or _clip(caption, 70)
        return "Table: " + " \u2014 ".join(part for part in (head, in_text) if part)
    if name == "boxes":
        title = in_caption or _clip(caption, 60 if in_text else 110)
        head = ": ".join(part for part in (in_label or label or "Box", title) if part)
        return f"{head} \u2014 {in_text}" if in_text else head
    if name == "figures":
        rest = caption[len(label) :].lstrip(" :.-") if label and caption.startswith(label) else caption
        if in_caption and not in_label and not in_tags:
            return f"{label}: {in_caption}" if label and in_caption.startswith("...") else in_caption
        head = in_label or label or "Figure"
        if in_tags:
            head = f"{head}, tagged {in_tags}"
        about = in_caption or _clip(rest, 100)
        return f"{head}: {about}" if about else head
    return _join_cuts([cut for _kind, cut in cuts])


def _fill_excerpt(kb: sqlite3.Connection, ident: Any, plan: SearchPlan, item: dict[str, Any], labelled: bool) -> None:
    """Give a listed item its excerpt the first time its row is returned (most rows of a broad search never are)."""
    src = item.get("_src")
    if src is None or item.get("_cut"):
        return
    try:
        excerpt = _excerpt(kb, ident, plan, src, labelled, item.get("_level", TERM))
    except sqlite3.Error:
        excerpt = None
    if excerpt:
        item["snippet_text"] = excerpt
    item["_cut"] = True


def _layer_rows(
    kb: sqlite3.Connection,
    plan: SearchPlan,
    spec: dict[str, Any],
    *,
    fts_query: str,
    filter_sql: str,
    filter_params: list[Any],
    with_text: bool,
    rowids: set[int] | None = None,
    narrow: bool = False,
) -> list[sqlite3.Row]:
    """All rows of one layer that match. FTS5 first; LIKE only if FTS itself is unavailable.

    `verify_text` is the text FTS indexed for the row; it is only fetched when a precision check or a
    snippet needs it, because for broad topics it is by far the largest part of the result.
    `rowids` narrows the result to those FTS rows (used for the few "words apart" rows).
    `narrow` lets SQLite discard rows that cannot pass the acronym check (an acronym that is also an
    everyday word, like AS or OR, otherwise drags thousands of rows into Python).
    """
    fts_table, fts_id, base_table, alias = spec["fts_table"], spec["fts_id"], spec["base_table"], spec["alias"]
    columns = spec["columns"]
    if fts_query and _has_table(kb, fts_table):
        snip = f", snippet({fts_table}, -1, '[', ']', '...', 18) AS snippet_text" if spec["snippet"] else ", '' AS snippet_text"
        text_expr = _fts_text_expr(kb, fts_table) if with_text else "''"
        sql = f"""
            SELECT {columns}{snip}, bm25({fts_table}) AS rank_score, {text_expr} AS verify_text, {fts_table}.rowid AS fts_rowid
            FROM {fts_table}
            JOIN {base_table} {alias} ON {alias}.{fts_id} = {fts_table}.{fts_id}
            JOIN chapters ch ON ch.chapter_id = {alias}.chapter_id
            WHERE {fts_table} MATCH ? {filter_sql}
        """
        try:
            if rowids is None:
                params = [fts_query, *filter_params]
                if narrow and plan.cased_globs:
                    conds = [f"({text_expr}) GLOB ?" for _ in plan.cased_globs]
                    if plan.sure_fts_query:
                        conds.insert(0, f"{fts_table}.rowid IN (SELECT rowid FROM {fts_table} WHERE {fts_table} MATCH ?)")
                        params.append(plan.sure_fts_query)
                    params.extend(plan.cased_globs)
                    sql += " AND (" + " OR ".join(conds) + ")"
                return kb.execute(sql, params).fetchall()
            out: list[sqlite3.Row] = []
            ordered = sorted(rowids)
            # The rows are already known, so nothing has to be matched again: asking FTS for a snippet and a
            # rank of every row is by far the slowest part when a thousand blocks print the words apart.
            by_id = f"""
                SELECT {columns}, '' AS snippet_text, 0.0 AS rank_score, {text_expr} AS verify_text, {fts_table}.rowid AS fts_rowid
                FROM {fts_table}
                JOIN {base_table} {alias} ON {alias}.{fts_id} = {fts_table}.{fts_id}
                JOIN chapters ch ON ch.chapter_id = {alias}.chapter_id
                WHERE {fts_table}.rowid IN
            """
            for start in range(0, len(ordered), 800):
                batch = ",".join(str(int(x)) for x in ordered[start : start + 800])
                out.extend(kb.execute(f"{by_id} ({batch}) {filter_sql}", filter_params).fetchall())
            return out
        except sqlite3.OperationalError:
            pass
    if rowids is not None:
        return []
    like_cols = spec["like_cols"]
    terms = [t for t in plan.like_terms if t]
    if not terms or not like_cols:
        return []
    text_expr = " || ' \n ' || ".join(f"COALESCE({c}, '')" for c in like_cols)
    like_sql = " OR ".join(f"{c} LIKE ?" for _ in terms for c in like_cols)
    like_params = [f"%{t}%" for t in terms for _ in like_cols]
    rows = kb.execute(
        f"""
        SELECT {columns}, '' AS snippet_text, 0.0 AS rank_score, {text_expr} AS verify_text, -1 AS fts_rowid
        FROM {base_table} {alias}
        JOIN chapters ch ON ch.chapter_id = {alias}.chapter_id
        WHERE ({like_sql}) {filter_sql}
        """,
        [*like_params, *filter_params],
    ).fetchall()
    return [r for r in rows if plan.matches_fully(r["verify_text"], r["chapter_id"])]


def _search_core(
    kb: sqlite3.Connection,
    q: str,
    exact: bool,
    tier: int | None,
    volume: int | None,
    chapter_id: str | None,
) -> dict[str, Any]:
    """Every hit in every layer for a query (no row caps), rolled up into study items.

    A hit prints the searched term itself. Blocks that only print the words of a multi-word term near
    each other, or further apart, are not hits (read in the book they are mostly about something
    else), but the study items they belong to are returned separately as `loose`, so that nothing
    the words could lead to is dropped without a trace.
    """
    plan = make_plan(kb, q, exact)
    meta = _kb_meta(kb)
    ident = kb_identity(kb)
    specs = _layer_specs(kb)
    hl_rx = plan.highlight_regex()
    words_rx = plan.words_regex()
    graded = plan.max_level >= NEARBY

    def filters(tier_col: str) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tier in (1, 2, 3):
            clauses.append(f"{tier_col} = ?")
            params.append(tier)
        if volume in (1, 2):
            clauses.append("ch.volume = ?")
            params.append(volume)
        if chapter_id:
            clauses.append("ch.chapter_id = ?")
            params.append(chapter_id)
        return (" AND " + " AND ".join(clauses)) if clauses else "", params

    kept: dict[str, set[int]] = {name: set() for name in specs}
    loose: dict[str, dict[str, Any]] = {}

    def owner_of(name: str, r: sqlite3.Row) -> str | None:
        """The study item (card or uncarded packet) a row belongs to."""
        if name == "cards":
            return r["card_id"]
        if name == "chunks":
            return r["packet_id"] if r["packet_id"] in meta.items else meta.cited_chunk_card.get(r["chunk_id"])
        if name == "flowcharts":
            return None
        return r["card_id"] or r["packet_id"]

    def note_loose(name: str, r: sqlite3.Row, level: int) -> None:
        """Remember the study item of a row that prints the words only near each other or apart, or that prints
        only an acronym in a chapter which seems to use it for something else."""
        info = meta.items.get(owner_of(name, r) or "")
        if info is None:
            return
        source = _SOURCE_OF_LAYER[name]
        key = (level, _SOURCE_PRIORITY[name] + (1 if info["is_raw_fallback"] else 0), float(r["rank_score"]))
        cur = loose.get(info["card_id"])
        sources = cur["match_sources"] if cur else []
        if source not in sources:
            sources.append(source)
        if cur is not None and cur["_key"] <= key:
            return
        if name == "figures":
            excerpt = f"{r['label']}: {(r['caption'] or '')[:140]}"
        elif name == "boxes":
            excerpt = f"{r['label']}: {r['title']}"
        elif level == DOUBT:
            excerpt = _snippet(r["verify_text"], hl_rx, words_rx)
        else:
            excerpt = r["snippet_text"] or _snippet(r["verify_text"], words_rx)
        loose[info["card_id"]] = {
            **{k: info[k] for k in _ITEM_REF_KEYS},
            "closeness": _CLOSENESS[level],
            "match_sources": sources,
            "snippet_text": excerpt,
            "_key": key,
            "_book": (info["volume"], info["chapter_num"], info["item_order"], info["card_id"]),
            "_src": (name, r[_ROW_ID_COL[name]], r["chapter_id"]),
            "_level": level,
            "_cut": False,
        }

    def hits(name: str) -> list[sqlite3.Row]:
        """Rows of a layer that print the term (and pass the acronym check)."""
        spec = specs[name]
        f_sql, f_params = filters(spec["tier_col"])
        rows = _layer_rows(
            kb, plan, spec,
            fts_query=plan.fts_query, filter_sql=f_sql, filter_params=f_params,
            with_text=spec["with_text"] or plan.needs_verify,
            narrow=plan.needs_verify,
        )
        term_ids = _layer_rowids(kb, spec["fts_table"], plan.term_fts_query) if (graded and rows) else None
        out: list[sqlite3.Row] = []
        for r in rows:
            from_fts = r["fts_rowid"] >= 0
            by_piece = _PIECEWISE_TERM_CHECK and from_fts
            candidate = graded and from_fts and term_ids is not None and r["fts_rowid"] in term_ids
            doc: Doc | None = None
            if plan.needs_verify or (by_piece and candidate):
                # One reading of the row serves every check. A row of the index is read as its separate pieces,
                # one per line: there a term cannot run from the end of one bullet, tag or cell into the next.
                doc = Doc(_row_text(kb, ident, name, r) if by_piece else r["verify_text"])
            if plan.needs_verify and doc is not None and not plan.matches_text(doc, r["chapter_id"], NEARBY):
                if plan.has_doubt and plan.matches_text(doc, r["chapter_id"], DOUBT):
                    note_loose(name, r, DOUBT)
                continue
            level = TERM
            if graded:
                if term_ids is None or not from_fts:
                    if not plan.matches_fully(doc or r["verify_text"] or _row_text(kb, ident, name, r), r["chapter_id"], TERM):
                        level = NEARBY
                elif not candidate:
                    level = NEARBY
                elif by_piece:
                    if not plan.matches_fully(doc, r["chapter_id"], TERM):
                        # the words of the term stand together in the index, but not in one sentence of one
                        # paragraph, bullet, tag or cell: mostly the end of one piece and the start of the next
                        level = NEARBY
                elif doc is not None and not plan.matches_text(doc, r["chapter_id"], TERM):
                    level = NEARBY
            kept[name].add(r["fts_rowid"])
            if level == TERM:
                out.append(r)
            else:
                note_loose(name, r, NEARBY)
        return out

    study: dict[str, dict[str, Any]] = {}
    quotes: dict[str, list[str]] = defaultdict(list)

    def source_row(name: str, r: sqlite3.Row) -> tuple[str, str, str]:
        """The row an excerpt is cut from, the first time it is shown (see _fill_excerpt)."""
        return (name, r[_ROW_ID_COL[name]], r["chapter_id"])

    def register(item_id: str | None, name: str, snippet_text: str, r: sqlite3.Row) -> str | None:
        info = meta.items.get(item_id) if item_id else None
        if info is None:
            return None
        rank = float(r["rank_score"])
        priority = _SOURCE_PRIORITY[name] + (1 if info["is_raw_fallback"] else 0)
        source = _SOURCE_OF_LAYER[name]
        cur = study.get(info["card_id"])
        if cur is None:
            study[info["card_id"]] = {
                **info,
                "match_sources": [source],
                "snippet_text": snippet_text,
                "_rank": rank,
                "_priority": priority,
                "_src": source_row(name, r),
                "_cut": False,
            }
        else:
            if source not in cur["match_sources"]:
                cur["match_sources"].append(source)
            if (priority, rank) < (cur["_priority"], cur["_rank"]):
                cur["_priority"] = priority
                cur["_rank"] = rank
                cur["_src"] = source_row(name, r)
                if snippet_text:
                    cur["snippet_text"] = snippet_text
        return info["card_id"]

    def book_key(row: sqlite3.Row, target_id: str | None, own_id: str) -> tuple[Any, ...]:
        info = meta.items.get(target_id) if target_id else None
        return (int(row["volume"]), int(row["chapter_num"]), info["item_order"] if info else 0, own_id)

    def common(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "chapter_id": r["chapter_id"],
            "chapter_title": r["chapter_title"],
            "volume": r["volume"],
            "tier": r["tier"],
            "_rank": float(r["rank_score"]),
        }

    layers: dict[str, list[dict[str, Any]]] = {name: [] for name in specs}

    # 1. Synthesized cards
    for r in hits("cards"):
        snip = r["snippet_text"] or _snippet(r["verify_text"], hl_rx, words_rx)
        register(r["card_id"], "cards", snip, r)
        layers["cards"].append(
            {
                "card_id": r["card_id"],
                **common(r),
                "topic_title": r["topic_title"],
                "dedup_role": r["dedup_role"],
                "snippet_text": snip,
                "_src": source_row("cards", r),
                "_cut": False,
                "_book": (int(r["volume"]), int(r["chapter_num"]), int(r["card_order"]), r["card_id"]),
            }
        )

    # 2. Verbatim source prose (also covers topics not yet synthesized and details a card summary left out)
    heading_about: dict[tuple[str, str], bool] = {}
    under_heading: set[str] = set()
    for r in hits("chunks"):
        snip = r["snippet_text"] or _snippet(r["verify_text"], hl_rx, words_rx)
        target = register(owner_of("chunks", r), "chunks", snip, r)
        if target and len(quotes[target]) < 3:
            quotes[target].append(re.sub(r"[\[\]]", "", snip).strip(". ")[:160])
        open_id = target or meta.first_item.get(r["chapter_id"])
        heading = json.loads(r["heading_path_json"])
        key = (r["chapter_id"], r["heading_path_json"])
        about = heading_about.get(key)
        if about is None:
            about = heading_about[key] = plan.matches_fully(" / ".join(str(h) for h in heading), r["chapter_id"], TERM)
        if about and target:
            under_heading.add(target)
        layers["chunks"].append(
            {
                "chunk_id": r["chunk_id"],
                **common(r),
                "card_id": open_id,
                # False for the few lines that belong to no study item (chapter title, authors): `card_id` is then
                # only the nearest place to open, and that item's source does not contain this text
                "owned": target is not None,
                "is_raw_fallback": bool(open_id and meta.items[open_id]["is_raw_fallback"]),
                "heading_path": heading,
                "snippet_text": snip,
                "_src": source_row("chunks", r),
                "_cut": False,
                "_focus": 1 if about else 2,
                "_book": book_key(r, open_id, r["chunk_id"]),
            }
        )

    # 3-5. Figures, tables, boxes
    for r in hits("figures"):
        target = register(owner_of("figures", r), "figures", f"{r['label']}: {(r['caption'] or '')[:140]}", r)
        layers["figures"].append(
            {
                "figure_id": r["figure_id"],
                **common(r),
                "card_id": target,
                "is_raw_fallback": bool(target and meta.items[target]["is_raw_fallback"]),
                "label": r["label"],
                "caption": r["caption"],
                "media_rel": r["media_rel"],
                "is_flowchart": r["is_flowchart"],
                "linked_signs": r["linked_signs"],
                "_book": book_key(r, target, r["figure_id"]),
            }
        )

    for r in hits("tables"):
        excerpt = _snippet(r["verify_text"], hl_rx, words_rx)
        target = register(owner_of("tables", r), "tables", r["caption"] or excerpt, r)
        layers["tables"].append(
            {
                "table_id": r["table_id"],
                **common(r),
                "card_id": target,
                "is_raw_fallback": bool(target and meta.items[target]["is_raw_fallback"]),
                "caption": r["caption"],
                "snippet_text": excerpt,
                "_src": source_row("tables", r),
                "_cut": False,
                "_book": book_key(r, target, r["table_id"]),
            }
        )

    for r in hits("boxes"):
        target = register(owner_of("boxes", r), "boxes", f"{r['label']}: {r['title']}", r)
        layers["boxes"].append(
            {
                "box_id": r["box_id"],
                **common(r),
                "card_id": target,
                "is_raw_fallback": bool(target and meta.items[target]["is_raw_fallback"]),
                "label": r["label"],
                "title": r["title"],
                "snippet_text": _snippet(r["verify_text"], hl_rx, words_rx),
                "_src": source_row("boxes", r),
                "_cut": False,
                "_book": book_key(r, target, r["box_id"]),
            }
        )

    # 6. Flowcharts
    for r in hits("flowcharts"):
        layers["flowcharts"].append(
            {
                "figure_id": r["figure_id"],
                **common(r),
                "label": r["label"],
                "caption": r["caption"],
                "entry_node": r["entry_node"],
                "media_rel": r["media_rel"],
                "_book": (int(r["volume"]), int(r["chapter_num"]), 0, r["figure_id"]),
            }
        )

    # What a hit is about comes before how often it repeats the term: its own title, then its section or chapter
    for it in study.values():
        it["_book"] = (it["volume"], it["chapter_num"], it["item_order"], it["card_id"])
        cid = it["chapter_id"]
        if plan.matches_fully(meta.title_doc(it["card_id"], it["topic_title"]), cid, TERM):
            it["_focus"] = 0
        elif it["card_id"] in under_heading or plan.matches_fully(meta.title_doc(cid, it["chapter_title"]), cid, TERM):
            it["_focus"] = 1
        else:
            it["_focus"] = 2
    for row in layers["cards"]:
        row["_focus"] = study[row["card_id"]]["_focus"] if row["card_id"] in study else 2

    # Blocks that print every word of a multi-word term, but too far apart even to be "nearby"
    if plan.apart_fts_query and not plan.exact:
        for name in ("cards", "chunks", "figures", "tables", "boxes"):
            spec = specs[name]
            extra = (_layer_rowids(kb, spec["fts_table"], plan.apart_fts_query) or set()) - kept[name]
            if not extra:
                continue
            f_sql, f_params = filters(spec["tier_col"])
            for r in _layer_rows(
                kb, plan, spec,
                fts_query=plan.apart_fts_query, filter_sql=f_sql, filter_params=f_params, with_text=True, rowids=extra,
            ):
                info = meta.items.get(owner_of(name, r) or "")
                if info is None or info["card_id"] in study:
                    continue  # an item that is already a hit is never listed as a looser mention
                if not plan.needs_verify or plan.matches_text(r["verify_text"], r["chapter_id"], APART):
                    note_loose(name, r, APART)
    for item_id in [i for i in loose if i in study]:
        del loose[item_id]

    # Layer 2: the rest of a chapter that is largely about this topic, and linked Correlator entities
    related: list[dict[str, Any]] = []
    correlator: list[dict[str, Any]] = []
    correlator_total = 0
    if not plan.exact and study:
        per_chapter: dict[str, int] = defaultdict(int)
        for it in study.values():
            per_chapter[it["chapter_id"]] += 1
        dense = [
            cid
            for cid, n in sorted(per_chapter.items(), key=lambda kv: -kv[1])
            if n >= 2 and (n >= 8 or n * 5 >= len(meta.chapter_items.get(cid, ())))
        ][:4]
        for cid in dense:
            for item_id in meta.chapter_items.get(cid, ()):
                if item_id in study or item_id in loose:
                    continue
                info = meta.items[item_id]
                if tier in (1, 2, 3) and info["tier"] != tier:
                    continue
                related.append({k: info[k] for k in _ITEM_REF_KEYS})
    if not plan.exact and plan.slots:
        # a preview of the first few; the Correlator lists them all for the same query (`correlator_total` says how many)
        matched = _match_entities(kb, plan)
        correlator_total = len(matched)
        correlator = [{k: v for k, v in ent.items() if not k.startswith("_")} for ent in matched[:_CORRELATOR_PREVIEW]]

    # Nothing found for several words together: say which word is the problem instead of an empty page
    hints: list[str] = []
    if not study and not plan.exact and len(plan.slots) >= 2:
        counts: list[tuple[str, int]] = []
        for slot in plan.slots:
            label = next(iter(slot.leaves())).display
            expr = slot.fts(NEARBY)
            counts.append((label, sum(len(_layer_rowids(kb, t, expr) or ()) for t in ("chunks_fts", "cards_fts"))))
        absent = [label for label, count in counts if not count]
        if absent:
            hints.append("Not printed anywhere in Sutton: " + ", ".join(f"'{label}'" for label in absent) + ". Check the spelling or leave it out.")
        else:
            hints.append(
                "No single section has all of these together: "
                + ", ".join(f"'{label}' ({count} passages)" for label, count in counts)
                + ". Try fewer words."
            )

    return {
        "plan": plan,
        "hints": hints,
        "study": list(study.values()),
        "layers": layers,
        "related": related,
        "loose": sorted(loose.values(), key=lambda x: (x["_key"], x["_book"])),
        "correlator": correlator,
        "correlator_total": correlator_total,
        "quotes": dict(quotes),
    }


def _cached_core(
    kb: sqlite3.Connection,
    q: str,
    exact: bool,
    tier: int | None,
    volume: int | None,
    chapter_id: str | None,
) -> dict[str, Any]:
    ident = kb_identity(kb)
    key = (ident, re.sub(r"\s+", " ", q.strip()), bool(exact), tier, volume, chapter_id)
    if ident is not None:
        with _CACHE_LOCK:
            hit = _SEARCH_CACHE.get(key)
            if hit is not None:
                _SEARCH_CACHE.move_to_end(key)
                return hit
    core = _search_core(kb, q, exact, tier, volume, chapter_id)
    if ident is not None:
        core["_weight"] = len(core["study"]) + len(core["loose"]) + sum(len(v) for v in core["layers"].values())
        with _CACHE_LOCK:
            _SEARCH_CACHE[key] = core
            _SEARCH_CACHE.move_to_end(key)
            total = sum(c.get("_weight", 0) for c in _SEARCH_CACHE.values())
            while len(_SEARCH_CACHE) > 1 and (len(_SEARCH_CACHE) > _SEARCH_CACHE_MAX_ENTRIES or total > _SEARCH_CACHE_MAX_ROWS):
                _old_key, old = _SEARCH_CACHE.popitem(last=False)
                total -= old.get("_weight", 0)
    return core


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def search_kb(
    kb: sqlite3.Connection,
    *,
    q: str,
    exact: bool = False,
    scope: str = "all",
    tier: int | None = None,
    volume: int | None = None,
    chapter_id: str | None = None,
    sort: str = "relevance",
    limit: int = 50,
    offset: int = 0,
    excerpts: bool = True,
) -> dict[str, Any]:
    """Full-recall search across all 6 Sutton layers. Totals are exact; `scope` only selects which layers are returned.

    `excerpts=False` is for callers that only want the ids: the returned rows then keep the index's own excerpt."""
    core = _cached_core(kb, q, exact, tier, volume, chapter_id)
    plan: SearchPlan = core["plan"]
    by_book = sort == "book_order"
    ident = kb_identity(kb)

    def ordered(items: list[dict[str, Any]], study: bool = False) -> list[dict[str, Any]]:
        if by_book:
            return sorted(items, key=lambda x: x["_book"])
        if study:
            return sorted(items, key=lambda x: (x["_focus"], x["_priority"], x["_rank"], x["_book"]))
        return sorted(items, key=lambda x: (x.get("_focus", 2), x["_rank"], x["_book"]))

    def page(items: list[dict[str, Any]], labelled: bool = False) -> list[dict[str, Any]]:
        chunk = items[offset:] if limit <= 0 else items[offset : offset + limit]
        if excerpts and _PRECISE_EXCERPTS:
            for x in chunk:
                _fill_excerpt(kb, ident, plan, x, labelled)
        return [_public(x) for x in chunk]

    study_all = ordered(core["study"], study=True)
    layers = core["layers"]
    if excerpts and _PRECISE_EXCERPTS:
        for x in core["loose"]:
            _fill_excerpt(kb, ident, plan, x, True)
    wanted = set(layers) if scope == "all" else ({scope} & set(layers))
    return {
        "query": q,
        "exact": plan.exact,
        "expanded_terms": list(plan.expanded_terms),
        "highlight_terms": list(plan.highlight_terms),
        "expansion_notes": [*plan.notes, *core["hints"]],
        "word_terms": list(plan.word_terms),
        "match_summary": {
            "term": len(study_all),
            "nearby": sum(1 for it in core["loose"] if it["closeness"] == "nearby"),
            "apart": sum(1 for it in core["loose"] if it["closeness"] == "apart"),
            "other_sense": sum(1 for it in core["loose"] if it["closeness"] == "other_sense"),
        },
        "totals": {"study_items": len(study_all), **{name: len(rows) for name, rows in layers.items()}},
        "study_items": page(study_all, labelled=True),
        "all_study_item_ids": [it["card_id"] for it in study_all],
        "results": {name: (page(ordered(rows)) if name in wanted else []) for name, rows in layers.items()},
        "related_context": {
            "correlator_entities": core["correlator"],
            "correlator_total": core["correlator_total"],
            "related_chapter_cards": core["related"],
            "related_total": len(core["related"]),
            "loose_matches": [_public(x) for x in core["loose"]],
        },
        "matched_quotes_by_item": core["quotes"],
    }


def resolve_target_card_ids(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    uid: int,
    *,
    q: str = "",
    exact: bool = False,
    study_set_id: int | None = None,
    folder_id: int | None = None,
    bookmarked_only: bool = False,
    chapter_id: str | None = None,
    tier: int | None = None,
    volume: int | None = None,
) -> tuple[list[str] | None, dict[str, int]]:
    """Resolve an ordered list of card/packet IDs matching topic/study-set/folder/bookmark filters."""
    sets_to_intersect: list[list[str]] = []

    if q.strip():
        res = search_kb(
            kb, q=q.strip(), exact=exact, scope="cards", tier=tier, volume=volume, chapter_id=chapter_id, sort="book_order", limit=1, excerpts=False
        )
        sets_to_intersect.append(res["all_study_item_ids"])

    if study_set_id is not None and _has_table(udb, "user_study_sets"):
        own = udb.execute(
            "SELECT study_set_id FROM user_study_sets WHERE study_set_id = ? AND user_id = ?",
            (study_set_id, uid),
        ).fetchone()
        if not own:
            return [], {"total_items": 0, "synthesized_cards": 0, "raw_only_items": 0}
        rows = udb.execute(
            "SELECT item_id FROM user_study_set_items WHERE study_set_id = ? ORDER BY item_order ASC, added_at ASC",
            (study_set_id,),
        ).fetchall()
        sets_to_intersect.append([r["item_id"] for r in rows])

    if folder_id is not None:
        ids: list[str] = []
        seen: set[str] = set()
        for tbl in ("user_highlights", "user_card_notes", "user_custom_flashcards"):
            for r in udb.execute(f"SELECT DISTINCT card_id FROM {tbl} WHERE user_id = ? AND folder_id = ?", (uid, folder_id)).fetchall():
                if r["card_id"] not in seen:
                    seen.add(r["card_id"])
                    ids.append(r["card_id"])
        sets_to_intersect.append(ids)

    if bookmarked_only:
        rows = udb.execute(
            "SELECT card_id FROM user_card_progress WHERE user_id = ? AND bookmarked = 1 ORDER BY last_viewed_at DESC",
            (uid,),
        ).fetchall()
        sets_to_intersect.append([r["card_id"] for r in rows])

    if not sets_to_intersect:
        return None, {"total_items": 0, "synthesized_cards": 0, "raw_only_items": 0}

    ordered = sets_to_intersect[0]
    for nxt in sets_to_intersect[1:]:
        nxt_set = set(nxt)
        ordered = [x for x in ordered if x in nxt_set]

    meta = _kb_meta(kb)
    ordered = [x for x in ordered if x in meta.items and (volume not in (1, 2) or meta.items[x]["volume"] == volume)]
    if not ordered:
        return [], {"total_items": 0, "synthesized_cards": 0, "raw_only_items": 0}

    synthesized = sum(1 for x in ordered if not meta.items[x]["is_raw_fallback"])
    return ordered, {
        "total_items": len(ordered),
        "synthesized_cards": synthesized,
        "raw_only_items": len(ordered) - synthesized,
    }


# --------------------------------------------------------------------------------------------
# Topic dossier (Markdown download and printable HTML sheet)
# --------------------------------------------------------------------------------------------

_CARD_SECTIONS = (
    ("Key Imaging Findings", "key_imaging_findings"),
    ("Top Differentials", "top_differentials"),
    ("Cutoffs & Staging", "cutoffs_and_staging"),
    ("Pitfalls & Contraindications", "pitfalls_and_contraindications"),
)


def _cell_text(cell: Any) -> str:
    return str(cell.get("text", "") if isinstance(cell, dict) else cell).strip()


def _dossier_items(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    user: dict[str, Any],
    *,
    q: str,
    exact: bool,
    study_set_id: int | None,
    tier: int | None,
    volume: int | None,
    chapter_id: str | None,
) -> tuple[str, list[dict[str, Any]]]:
    """Collect every matching card / verbatim packet with its tables, boxes, figure captions and the user's notes."""
    uid = user["user_id"]
    label = q.strip() or "Study Set"
    item_ids: list[str] = []
    if study_set_id is not None and _has_table(udb, "user_study_sets"):
        s_row = udb.execute(
            "SELECT name FROM user_study_sets WHERE study_set_id = ? AND user_id = ?", (study_set_id, uid)
        ).fetchone()
        if s_row:
            label = s_row["name"]
            item_ids = [
                r["item_id"]
                for r in udb.execute(
                    "SELECT item_id FROM user_study_set_items WHERE study_set_id = ? ORDER BY item_order ASC, added_at ASC",
                    (study_set_id,),
                ).fetchall()
            ]
    elif q.strip():
        item_ids = search_kb(
            kb, q=q.strip(), exact=exact, scope="cards", tier=tier, volume=volume, chapter_id=chapter_id, sort="book_order", limit=1, excerpts=False
        )["all_study_item_ids"]

    meta = _kb_meta(kb)
    item_ids = [i for i in item_ids if i in meta.items]
    if study_set_id is not None:
        item_ids = [
            i
            for i in item_ids
            if (tier not in (1, 2, 3) or meta.items[i]["tier"] == tier)
            and (volume not in (1, 2) or meta.items[i]["volume"] == volume)
            and (not chapter_id or meta.items[i]["chapter_id"] == chapter_id)
        ]
    if not item_ids:
        return label, []

    highlights: dict[str, list[dict[str, Any]]] = defaultdict(list)
    notes: dict[str, list[str]] = defaultdict(list)
    personal: dict[str, str] = {}
    for start in range(0, len(item_ids), 900):
        batch = item_ids[start : start + 900]
        ph = ",".join("?" for _ in batch)
        for h in udb.execute(
            f"SELECT card_id, quote_text, note FROM user_highlights WHERE user_id = ? AND card_id IN ({ph}) ORDER BY highlight_id",
            [uid, *batch],
        ).fetchall():
            highlights[h["card_id"]].append({"quote": h["quote_text"], "note": h["note"]})
        for n in udb.execute(
            f"SELECT card_id, body FROM user_card_notes WHERE user_id = ? AND card_id IN ({ph}) ORDER BY note_id", [uid, *batch]
        ).fetchall():
            notes[n["card_id"]].append(n["body"])
        for p in udb.execute(
            f"SELECT card_id, personal_note FROM user_card_progress WHERE user_id = ? AND card_id IN ({ph})", [uid, *batch]
        ).fetchall():
            if (p["personal_note"] or "").strip():
                personal[p["card_id"]] = p["personal_note"].strip()

    out: list[dict[str, Any]] = []
    for iid in item_ids:
        info = meta.items[iid]
        entry: dict[str, Any] = {**info, "card": None, "prose": []}
        doc: dict[str, Any] | None = None
        if not info["is_raw_fallback"]:
            row = kb.execute("SELECT card_json FROM cards WHERE card_id = ?", (iid,)).fetchone()
            if row:
                doc = json.loads(row["card_json"])
                entry["card"] = doc.get("card", {})
        else:
            pkt = kb.execute("SELECT chunk_ids_json FROM packets WHERE packet_id = ?", (iid,)).fetchone()
            for chunk in _ordered_chunks(kb, json.loads(pkt["chunk_ids_json"]) if pkt else []):
                entry["prose"].append(
                    {
                        "heading": " / ".join(str(h) for h in chunk["heading_path"][1:]),
                        "paragraphs": [p.get("text", "") for p in chunk["paragraphs"] if p.get("text")],
                    }
                )
        tables, boxes, figures, _flow = _item_attachments(kb, iid, doc)
        entry["tables"] = tables
        entry["boxes"] = boxes
        entry["figures"] = [{"label": f["label"], "caption": f["caption"]} for f in figures]
        entry["highlights"] = highlights.get(iid, [])
        entry["notes"] = notes.get(iid, [])
        entry["personal_note"] = personal.get(iid, "")
        out.append(entry)
    return label, out


def build_topic_dossier_markdown(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    user: dict[str, Any],
    *,
    q: str = "",
    exact: bool = False,
    study_set_id: int | None = None,
    tier: int | None = None,
    volume: int | None = None,
    chapter_id: str | None = None,
) -> tuple[str, str]:
    """Generate a complete Markdown study & revision dossier across Vol 1 and Vol 2."""
    label, items = _dossier_items(
        kb, udb, user, q=q, exact=exact, study_set_id=study_set_id, tier=tier, volume=volume, chapter_id=chapter_id
    )
    lines: list[str] = [
        f"# Sutton 8e Complete Topic Dossier — {label}",
        f"Prepared for: {user['full_name']} · Total matched topics: {len(items)}",
        "",
    ]
    if not items:
        lines.append("_No matching items found._")
        return "\n".join(lines), label

    for idx, it in enumerate(items, 1):
        tag = " · Verbatim Source" if it["is_raw_fallback"] else ""
        lines.append(f"## {idx}. {it['topic_title']} (Vol {it['volume']} · {it['chapter_id']} · T{it['tier']}{tag})")
        body = it["card"]
        if body:
            lines.append(f"**Core Pattern:** {body.get('core_pattern', '')}")
            lines.append(f"**Modality of Choice:** {body.get('modality_of_choice', '')}")
            for sec_title, key in _CARD_SECTIONS:
                arr = body.get(key, []) or []
                if arr:
                    lines.append(f"### {sec_title}")
                    lines.extend(f"- {bullet}" for bullet in arr)
            if body.get("next_best_step"):
                lines.append(f"**Next Best Step:** {body['next_best_step']}")
            if body.get("toacs_viva_script"):
                lines.append(f"**TOACS Viva:** {body['toacs_viva_script']}")
        for block in it["prose"]:
            if block["heading"]:
                lines.append(f"### {block['heading']}")
            for para in block["paragraphs"]:
                lines.append(para)
                lines.append("")
        for t in it["tables"]:
            lines.append(f"#### Table: {t['caption']}")
            for row in (t.get("headers") or []) + (t.get("rows") or []):
                lines.append("- " + " | ".join(_cell_text(c) for c in row))
        for b in it["boxes"]:
            lines.append(f"#### {b['label']}: {b['title']}")
            lines.extend(f"- {item}" for item in b["items"])
        if it["figures"]:
            lines.append("#### Figures")
            lines.extend(f"- **{f['label']}** {f['caption']}" for f in it["figures"])
        for h in it["highlights"]:
            lines.append(f"- **Highlight:** \"{h['quote']}\"" + (f" _(Note: {h['note']})_" if h["note"] else ""))
        for n in it["notes"]:
            lines.append(f"- **Note:** {n}")
        if it["personal_note"]:
            lines.append(f"- **Personal note:** {it['personal_note']}")
        lines.append("")
    return "\n".join(lines), label


_PRINT_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { font: 13px/1.5 system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; color: #111; margin: 0 auto; max-width: 860px; padding: 24px 20px 60px; }
h1 { font-size: 22px; margin: 0 0 4px; }
.meta { color: #555; margin: 0 0 20px; }
.bar { position: sticky; top: 0; background: #fff; padding: 10px 0; border-bottom: 1px solid #ddd; margin-bottom: 18px; }
.bar button { font: inherit; font-weight: 600; padding: 8px 16px; border: 1px solid #1d4ed8; background: #1d4ed8; color: #fff; border-radius: 8px; cursor: pointer; }
.bar button:focus-visible { outline: 3px solid #93c5fd; outline-offset: 2px; }
section { break-inside: avoid-page; border-top: 2px solid #111; padding-top: 10px; margin-top: 22px; }
h2 { font-size: 16px; margin: 0 0 2px; }
.where { color: #555; font-size: 12px; margin: 0 0 8px; }
h3 { font-size: 13px; margin: 12px 0 4px; text-transform: uppercase; letter-spacing: .04em; color: #333; }
ul { margin: 4px 0 8px; padding-left: 20px; }
li { margin: 2px 0; }
p { margin: 4px 0 8px; }
table { border-collapse: collapse; width: 100%; margin: 6px 0 10px; font-size: 12px; break-inside: avoid; }
th, td { border: 1px solid #999; padding: 4px 6px; vertical-align: top; text-align: left; }
th { background: #eee; }
caption { text-align: left; font-weight: 600; margin-bottom: 4px; }
.mine { background: #fff7d6; border-left: 3px solid #d97706; padding: 6px 10px; margin: 8px 0; }
.tag { display: inline-block; border: 1px solid #999; border-radius: 6px; padding: 0 6px; font-size: 11px; margin-left: 6px; }
@media print { .bar { display: none; } body { max-width: none; padding: 0; font-size: 11px; } a { color: inherit; text-decoration: none; } }
"""


def build_topic_dossier_html(
    kb: sqlite3.Connection,
    udb: sqlite3.Connection,
    user: dict[str, Any],
    *,
    q: str = "",
    exact: bool = False,
    study_set_id: int | None = None,
    tier: int | None = None,
    volume: int | None = None,
    chapter_id: str | None = None,
) -> tuple[str, str]:
    """Standalone printable sheet (same content as the Markdown dossier)."""
    label, items = _dossier_items(
        kb, udb, user, q=q, exact=exact, study_set_id=study_set_id, tier=tier, volume=volume, chapter_id=chapter_id
    )
    e = html.escape
    parts: list[str] = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
        "<meta name=\"robots\" content=\"noindex, nofollow\">",
        f"<title>Sutton 8e dossier - {e(label)}</title><style>{_PRINT_CSS}</style></head><body>",
        "<div class=\"bar\"><button type=\"button\" onclick=\"window.print()\">Print / Save as PDF</button></div>",
        f"<h1>Sutton 8e Complete Topic Dossier: {e(label)}</h1>",
        f"<p class=\"meta\">Prepared for {e(str(user['full_name']))} &middot; {len(items)} topics across both volumes</p>",
    ]
    if not items:
        parts.append("<p>No matching items found.</p>")
    for idx, it in enumerate(items, 1):
        tag = "<span class=\"tag\">Verbatim Source</span>" if it["is_raw_fallback"] else ""
        parts.append(f"<section><h2>{idx}. {e(it['topic_title'])}{tag}</h2>")
        parts.append(f"<p class=\"where\">Vol {it['volume']} &middot; {e(it['chapter_title'])} ({e(it['chapter_id'])}) &middot; Tier {it['tier']}</p>")
        body = it["card"]
        if body:
            parts.append(f"<p><strong>Core pattern:</strong> {e(str(body.get('core_pattern', '')))}</p>")
            parts.append(f"<p><strong>Modality of choice:</strong> {e(str(body.get('modality_of_choice', '')))}</p>")
            for sec_title, key in _CARD_SECTIONS:
                arr = body.get(key, []) or []
                if arr:
                    parts.append(f"<h3>{e(sec_title)}</h3><ul>" + "".join(f"<li>{e(str(x))}</li>" for x in arr) + "</ul>")
            if body.get("next_best_step"):
                parts.append(f"<p><strong>Next best step:</strong> {e(str(body['next_best_step']))}</p>")
            if body.get("toacs_viva_script"):
                parts.append(f"<p><strong>TOACS viva:</strong> {e(str(body['toacs_viva_script']))}</p>")
        for block in it["prose"]:
            if block["heading"]:
                parts.append(f"<h3>{e(block['heading'])}</h3>")
            parts.extend(f"<p>{e(para)}</p>" for para in block["paragraphs"])
        for t in it["tables"]:
            parts.append(f"<table><caption>{e(str(t['caption']))}</caption>")
            for row in t.get("headers") or []:
                parts.append("<tr>" + "".join(f"<th scope=\"col\">{e(_cell_text(c))}</th>" for c in row) + "</tr>")
            for row in t.get("rows") or []:
                parts.append("<tr>" + "".join(f"<td>{e(_cell_text(c))}</td>" for c in row) + "</tr>")
            parts.append("</table>")
        for b in it["boxes"]:
            parts.append(f"<h3>{e(str(b['label']))}: {e(str(b['title']))}</h3><ul>" + "".join(f"<li>{e(str(x))}</li>" for x in b["items"]) + "</ul>")
        if it["figures"]:
            parts.append("<h3>Figures</h3><ul>" + "".join(f"<li><strong>{e(str(f['label']))}</strong> {e(str(f['caption']))}</li>" for f in it["figures"]) + "</ul>")
        mine: list[str] = []
        for h in it["highlights"]:
            mine.append(f"<li><strong>Highlight:</strong> &ldquo;{e(str(h['quote']))}&rdquo;" + (f" <em>({e(str(h['note']))})</em>" if h["note"] else "") + "</li>")
        mine.extend(f"<li><strong>Note:</strong> {e(str(n))}</li>" for n in it["notes"])
        if it["personal_note"]:
            mine.append(f"<li><strong>Personal note:</strong> {e(it['personal_note'])}</li>")
        if mine:
            parts.append("<div class=\"mine\"><ul>" + "".join(mine) + "</ul></div>")
        parts.append("</section>")
    parts.append("</body></html>")
    return "".join(parts), label
