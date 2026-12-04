"""Phase 3B: Cross-volume entity correlator, Ch 91-92 dedup, and SQLite FTS5 Knowledge Base builder."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

_APP_DIR = str(Path(__file__).resolve().parents[1] / "app")
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from backend.aliases import ENTITY_ALIAS_MAP as ALIAS_MAP, UK_TO_US_REPLACEMENTS, norm_spelling as _norm_spelling

DEFAULT_PARSED_DIR = Path(r"c:\Users\Admin\Desktop\Sutton\data\parsed")
DEFAULT_VERIFIED_DIR = Path(r"c:\Users\Admin\Desktop\Sutton\data\phase3\verified")
DEFAULT_PACKETS_DIR = Path(r"c:\Users\Admin\Desktop\Sutton\data\phase3\packets")
DEFAULT_FLOWCHARTS_DIR = Path(r"c:\Users\Admin\Desktop\Sutton\data\pilot\flowcharts")
DEFAULT_OUTPUT_DB = Path(r"c:\Users\Admin\Desktop\Sutton\data\sutton_kb.db")
DEFAULT_REPORT_PATH = Path(r"c:\Users\Admin\Desktop\Sutton\data\correlator_report.json")

NOISE_ENTITIES = {
    "",
    "none",
    "n/a",
    "na",
    "not specified",
    "not specified in this section",
    "ct",
    "mri",
    "mr",
    "us",
    "ultrasound",
    "sonography",
    "x-ray",
    "xray",
    "radiograph",
    "radiographs",
    "plain radiograph",
    "plain film",
    "chest radiograph",
    "cxr",
    "axr",
    "imaging",
    "contrast",
    "contrast-enhanced ct",
    "cect",
    "non-contrast ct",
    "ncct",
    "fluoroscopy",
    "angiography",
    "pet",
    "pain",
    "lesion",
    "lesions",
    "mass",
    "masses",
    "tumor",
    "tumour",
    "tumors",
    "normal",
    "edema",
    "oedema",
    "inflammation",
    "infection",
    "hemorrhage",
    "haemorrhage",
    "bleeding",
    "cyst",
    "nodule",
    "calcification",
    "fibrosis",
    "necrosis",
    "stenosis",
    "obstruction",
    "effusion",
    "swelling",
    "fever",
}

PAREN_ACRONYM_RE = re.compile(r"\s*\(([A-Za-z0-9\-/]{2,12})\)\s*$")
GENERIC_CH91_92_SKIP = {
    "radiological techniques",
    "summary",
    "conclusion",
    "acute abdomen",
    "nontraumatic chest emergencies",
    "chest and abdominal x-rays (cxr and axr)",
}


def canonicalize_entity(raw: str) -> tuple[str | None, str]:
    """Normalize an entity/sign/lexicon string to a canonical key and display label."""
    display = re.sub(r"\s+", " ", (raw or "").strip())
    if not display:
        return None, ""
    lowered = _norm_spelling(display)
    if lowered in NOISE_ENTITIES or len(lowered) < 2:
        return None, display

    # Strip trailing acronym like "Hepatocellular carcinoma (HCC)"
    m = PAREN_ACRONYM_RE.search(lowered)
    if m:
        acronym = m.group(1).strip().lower()
        base = lowered[: m.start()].strip()
        if acronym in ALIAS_MAP:
            canon = ALIAS_MAP[acronym]
        elif base in ALIAS_MAP:
            canon = ALIAS_MAP[base]
        else:
            canon = base or acronym
    else:
        canon = ALIAS_MAP.get(lowered, lowered)

    canon = re.sub(r"\s+", " ", canon).strip(" .,:;")
    if not canon or canon in NOISE_ENTITIES or len(canon) < 2:
        return None, display
    return canon, display


def _study_word_count(card_body: dict[str, Any]) -> int:
    parts: list[str] = [
        card_body.get("core_pattern", ""),
        card_body.get("modality_of_choice", ""),
        card_body.get("next_best_step", ""),
        card_body.get("toacs_viva_script", ""),
    ]
    for k in (
        "key_imaging_findings",
        "top_differentials",
        "cutoffs_and_staging",
        "pitfalls_and_contraindications",
    ):
        parts.extend(card_body.get(k, []) or [])
    for fc in card_body.get("flashcards", []) or []:
        parts.append(fc.get("front", ""))
        parts.append(fc.get("back", ""))
    return sum(len(str(p).split()) for p in parts if p)


def _cell_rows_text(caption: str, headers: list[Any], rows: list[Any]) -> str:
    lines = [caption] if caption else []
    for row in (headers or []) + (rows or []):
        cells = [str(c.get("text", "") if isinstance(c, dict) else c).strip() for c in row]
        lines.append(" | ".join(cells))
    return "\n".join(lines)


def _token_set(text: str) -> set[str]:
    norm = _norm_spelling(text)
    toks = {t for t in re.findall(r"[a-z0-9≥≤<>%.-]{3,}", norm) if t not in NOISE_ENTITIES}
    stop = {"with", "from", "that", "this", "into", "when", "than", "then", "also", "most", "more", "may", "can", "are", "for", "and", "the", "acute", "imaging", "features", "tract", "use", "of", "in"}
    return {t for t in toks if t not in stop}


def _dedup_ch91_92(
    cards_meta: list[dict[str, Any]],
    card_entities_map: dict[str, set[str]],
) -> dict[str, tuple[str, str | None, float]]:
    """Detect overlap between Section K emergency chapters (V2_Ch91, V2_Ch92) and Vol 1 primary chapters."""
    # Pool primary organ-system cards from Vol 1 Chest/CVS (Ch11-Ch26) and Abdomen/GI/GU (Ch27-Ch40)
    chest_pool: list[dict[str, Any]] = []
    abd_pool: list[dict[str, Any]] = []
    for cm in cards_meta:
        cid = cm["chapter_id"]
        if cid.startswith("V1_Ch"):
            try:
                num = int(cid.split("Ch")[-1])
            except ValueError:
                continue
            if 11 <= num <= 26:
                chest_pool.append(cm)
            elif 27 <= num <= 40:
                abd_pool.append(cm)

    results: dict[str, tuple[str, str | None, float]] = {}
    for cm in cards_meta:
        card_id = cm["card_id"]
        cid = cm["chapter_id"]
        if cid not in ("V2_Ch91", "V2_Ch92"):
            results[card_id] = ("unique", None, 0.0)
            continue

        t_lower = _norm_spelling(cm["topic_title"])
        if t_lower in GENERIC_CH91_92_SKIP:
            results[card_id] = ("unique", None, 0.0)
            continue

        pool = chest_pool if cid == "V2_Ch91" else abd_pool
        e_ents = card_entities_map.get(card_id, set())
        e_title_tail = _norm_spelling(cm["topic_title"].split("/")[-1])
        e_title_toks = _token_set(e_title_tail)

        best_score = 0.0
        best_target: dict[str, Any] | None = None

        for p in pool:
            p_id = p["card_id"]
            p_ents = card_entities_map.get(p_id, set())
            p_title = _norm_spelling(p["topic_title"].split("/")[-1])
            p_title_toks = _token_set(p_title)

            shared_ents = e_ents & p_ents
            shared_title = e_title_toks & p_title_toks

            title_sim = (len(shared_title) / max(1, min(len(e_title_toks), len(p_title_toks)))) if shared_title else 0.0
            ent_sim = (len(shared_ents) / max(1, min(len(e_ents), len(p_ents)))) if shared_ents else 0.0
            exact_title_hit = 1.0 if (e_title_tail and (e_title_tail in p_title or p_title in e_title_tail or e_title_tail in {k.split(":")[-1] for k in p_ents})) else 0.0

            score = max(exact_title_hit * 0.9 + ent_sim * 0.1, 0.55 * title_sim + 0.45 * ent_sim)
            if score > best_score:
                best_score = score
                best_target = p

        if best_target and best_score >= 0.45:
            # Measure novel acute/cutoffs/next-step content not already in canonical Vol 1 card
            e_novel_pool = _token_set(cm["novelty_text"])
            p_all_pool = _token_set(best_target["full_text"])
            novel_ratio = len(e_novel_pool - p_all_pool) / max(1, len(e_novel_pool))
            role = "emergency_delta" if novel_ratio >= 0.35 else "redundant_overview"
            results[card_id] = (role, best_target["card_id"], round(best_score, 3))
        else:
            results[card_id] = ("unique", None, 0.0)

    return results


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;

        CREATE TABLE chapters (
            chapter_id TEXT PRIMARY KEY,
            volume INTEGER NOT NULL,
            chapter_num INTEGER NOT NULL,
            title TEXT NOT NULL,
            section_id TEXT,
            section_title TEXT,
            tier INTEGER NOT NULL,
            prose_words INTEGER DEFAULT 0,
            card_count INTEGER DEFAULT 0,
            table_count INTEGER DEFAULT 0,
            figure_count INTEGER DEFAULT 0,
            flowchart_count INTEGER DEFAULT 0,
            box_count INTEGER DEFAULT 0
        );

        CREATE TABLE cards (
            card_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            volume INTEGER NOT NULL,
            tier INTEGER NOT NULL,
            topic_title TEXT NOT NULL,
            card_order INTEGER NOT NULL,
            writer_model TEXT,
            gate2_model TEXT,
            word_count_source INTEGER DEFAULT 0,
            word_count_study INTEGER DEFAULT 0,
            dedup_role TEXT NOT NULL DEFAULT 'unique',
            overlap_primary_card_id TEXT,
            overlap_score REAL DEFAULT 0.0,
            has_tables INTEGER DEFAULT 0,
            has_figures INTEGER DEFAULT 0,
            has_flowcharts INTEGER DEFAULT 0,
            has_boxes INTEGER DEFAULT 0,
            chunk_ids_json TEXT NOT NULL,
            card_json TEXT NOT NULL
        );

        CREATE TABLE packets (
            packet_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            volume INTEGER NOT NULL,
            tier INTEGER NOT NULL,
            topic_title TEXT NOT NULL,
            packet_order INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            is_synthesized INTEGER DEFAULT 0,
            chunk_ids_json TEXT NOT NULL,
            table_ids_json TEXT NOT NULL,
            box_ids_json TEXT NOT NULL,
            figure_ids_json TEXT NOT NULL
        );

        CREATE TABLE chunks (
            chunk_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            packet_id TEXT,
            heading_path_json TEXT NOT NULL,
            word_count INTEGER DEFAULT 0,
            paragraphs_json TEXT NOT NULL,
            plain_text TEXT NOT NULL
        );

        CREATE TABLE tables_data (
            table_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            card_id TEXT,
            packet_id TEXT,
            caption TEXT NOT NULL,
            heading_path_json TEXT NOT NULL,
            headers_json TEXT NOT NULL,
            rows_json TEXT NOT NULL,
            raw_word_count INTEGER DEFAULT 0,
            plain_text TEXT NOT NULL
        );

        CREATE TABLE boxes_data (
            box_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            card_id TEXT,
            packet_id TEXT,
            label TEXT NOT NULL,
            title TEXT NOT NULL,
            heading_path_json TEXT NOT NULL,
            items_json TEXT NOT NULL,
            plain_text TEXT NOT NULL
        );

        CREATE TABLE figures (
            figure_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            card_id TEXT,
            packet_id TEXT,
            label TEXT NOT NULL,
            caption TEXT NOT NULL,
            heading_path_json TEXT NOT NULL,
            modalities_json TEXT NOT NULL,
            media_rel TEXT NOT NULL,
            images_json TEXT NOT NULL,
            is_flowchart INTEGER DEFAULT 0,
            linked_signs TEXT DEFAULT ''
        );

        CREATE TABLE flowcharts (
            figure_id TEXT PRIMARY KEY,
            chapter_id TEXT NOT NULL,
            label TEXT NOT NULL,
            caption TEXT NOT NULL,
            media_rel TEXT NOT NULL,
            entry_node TEXT NOT NULL,
            rules_json TEXT NOT NULL,
            key_cutoffs_json TEXT NOT NULL,
            summary_bullets_json TEXT NOT NULL,
            verified_status TEXT NOT NULL
        );

        CREATE TABLE correlator_entities (
            entity_id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_key TEXT NOT NULL,
            category TEXT NOT NULL,
            display_name TEXT NOT NULL,
            card_count INTEGER NOT NULL,
            chapter_count INTEGER NOT NULL,
            spans_both_volumes INTEGER NOT NULL,
            vol1_count INTEGER NOT NULL,
            vol2_count INTEGER NOT NULL,
            chapters_json TEXT NOT NULL,
            UNIQUE(canonical_key, category)
        );

        CREATE TABLE card_entity_links (
            card_id TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            raw_label TEXT NOT NULL,
            PRIMARY KEY (card_id, entity_id)
        );

        CREATE TABLE card_relations (
            card_id TEXT NOT NULL,
            related_card_id TEXT NOT NULL,
            score REAL NOT NULL,
            cross_volume INTEGER NOT NULL,
            shared_entities_json TEXT NOT NULL,
            PRIMARY KEY (card_id, related_card_id)
        );

        CREATE TABLE flashcards_bank (
            flashcard_id TEXT PRIMARY KEY,
            card_id TEXT NOT NULL,
            chapter_id TEXT NOT NULL,
            tier INTEGER NOT NULL,
            card_type TEXT NOT NULL,
            front TEXT NOT NULL,
            back TEXT NOT NULL,
            source_chunk_ids_json TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE cards_fts USING fts5(
            card_id UNINDEXED,
            chapter_id UNINDEXED,
            topic_title,
            core_pattern,
            modality_of_choice,
            findings_text,
            differentials_text,
            cutoffs_text,
            pitfalls_text,
            next_best_step,
            viva_text,
            entities_text,
            provenance_text,
            flashcards_text,
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            chunk_id UNINDEXED,
            chapter_id UNINDEXED,
            packet_id UNINDEXED,
            heading_path_text,
            plain_text,
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE boxes_fts USING fts5(
            box_id UNINDEXED,
            chapter_id UNINDEXED,
            label,
            title,
            plain_text,
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE figures_fts USING fts5(
            figure_id UNINDEXED,
            chapter_id UNINDEXED,
            label,
            caption,
            modalities,
            linked_signs,
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE tables_fts USING fts5(
            table_id UNINDEXED,
            chapter_id UNINDEXED,
            caption,
            plain_text,
            tokenize='unicode61'
        );

        CREATE VIRTUAL TABLE flowcharts_fts USING fts5(
            figure_id UNINDEXED,
            chapter_id UNINDEXED,
            label,
            entry_node,
            plain_text,
            tokenize='unicode61'
        );

        CREATE INDEX idx_packets_chapter ON packets(chapter_id, packet_order);
        CREATE INDEX idx_cards_chapter ON cards(chapter_id, card_order);
        CREATE INDEX idx_cards_tier ON cards(tier, volume);
        CREATE INDEX idx_chunks_chapter ON chunks(chapter_id);
        CREATE INDEX idx_chunks_packet ON chunks(packet_id);
        CREATE INDEX idx_tables_card ON tables_data(card_id);
        CREATE INDEX idx_tables_packet ON tables_data(packet_id);
        CREATE INDEX idx_figures_card ON figures(card_id);
        CREATE INDEX idx_figures_packet ON figures(packet_id);
        CREATE INDEX idx_figures_chapter ON figures(chapter_id);
        CREATE INDEX idx_boxes_card ON boxes_data(card_id);
        CREATE INDEX idx_boxes_packet ON boxes_data(packet_id);
        CREATE INDEX idx_fc_bank_card ON flashcards_bank(card_id);
        CREATE INDEX idx_corr_cross ON correlator_entities(spans_both_volumes, card_count DESC);
        """
    )


def build_knowledge_base(
    parsed_dir: Path = DEFAULT_PARSED_DIR,
    verified_dir: Path = DEFAULT_VERIFIED_DIR,
    packets_dir: Path = DEFAULT_PACKETS_DIR,
    flowcharts_dir: Path = DEFAULT_FLOWCHARTS_DIR,
    output_db: Path = DEFAULT_OUTPUT_DB,
    report_path: Path = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Compile verified Phase 3 cards, raw EPUB chunks/tables/figures, flowcharts, and correlations into SQLite FTS5."""
    chapters_index = json.loads((parsed_dir / "chapters_index.json").read_text(encoding="utf-8"))
    chap_meta_by_id = {c["chapter_id"]: c for c in chapters_index}

    # Load packet metadata (word_count, chunk_ids, attached IDs) if present
    packet_meta: dict[str, dict[str, Any]] = {}
    chunk_to_packet: dict[str, str] = {}
    table_to_packet: dict[str, str] = {}
    box_to_packet: dict[str, str] = {}
    figure_to_packet: dict[str, str] = {}
    packets_by_chapter: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if packets_dir.exists():
        for pf in sorted(packets_dir.glob("*_packets.json")):
            for pkt in json.loads(pf.read_text(encoding="utf-8")):
                pid = pkt["packet_id"]
                packet_meta[pid] = pkt
                packets_by_chapter[pkt["chapter_id"]].append(pkt)
                for chk_id in pkt.get("chunk_ids", []):
                    chunk_to_packet.setdefault(chk_id, pid)
                for t in pkt.get("attached_tables", []):
                    table_to_packet.setdefault(t["table_id"], pid)
                for b in pkt.get("attached_boxes", []):
                    box_to_packet.setdefault(b["box_id"], pid)
                for f in pkt.get("attached_figures", []):
                    figure_to_packet.setdefault(f["figure_id"], pid)

    # Load verified flowcharts
    flowcharts_by_id: dict[str, dict[str, Any]] = {}
    if flowcharts_dir.exists():
        for fp in sorted(flowcharts_dir.glob("V*_*.json")):
            obj = json.loads(fp.read_text(encoding="utf-8"))
            if "figure_id" in obj:
                flowcharts_by_id[obj["figure_id"]] = obj

    # Load verified cards
    verified_files = sorted(verified_dir.glob("V*_P*.json")) if verified_dir.exists() else []
    cards_raw: list[dict[str, Any]] = []
    verified_ids: set[str] = set()
    table_to_card: dict[str, str] = {}
    figure_to_card: dict[str, str] = {}
    box_to_card: dict[str, str] = {}
    figure_signs: dict[str, list[str]] = defaultdict(list)
    card_count_by_chapter: Counter[str] = Counter()

    for vf in verified_files:
        doc = json.loads(vf.read_text(encoding="utf-8"))
        card_id = doc["packet_id"]
        cid = doc["chapter_id"]
        cards_raw.append(doc)
        verified_ids.add(card_id)
        card_count_by_chapter[cid] += 1

        c_ents = doc.get("card", {}).get("entities", {})
        sign_list = list(c_ents.get("signs", []) or []) + [doc.get("topic_title", "")]
        for t in doc.get("attached_tables", []):
            table_to_card.setdefault(t["table_id"], card_id)
            table_to_packet.setdefault(t["table_id"], card_id)
        for f in doc.get("attached_figures", []):
            figure_to_card.setdefault(f["figure_id"], card_id)
            figure_to_packet.setdefault(f["figure_id"], card_id)
            figure_signs[f["figure_id"]].extend(sign_list)
        for b in doc.get("attached_boxes", []):
            box_to_card.setdefault(b["box_id"], card_id)
            box_to_packet.setdefault(b["box_id"], card_id)

    # Atomic write into temporary DB path
    output_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = output_db.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(tmp_db)
    _init_schema(conn)

    # 1. Insert chapters
    for c in chapters_index:
        cid = c["chapter_id"]
        st = c.get("stats", {})
        conn.execute(
            "INSERT INTO chapters VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                cid,
                int(c["volume"]),
                int(c["chapter_num"]) if c.get("chapter_num") is not None else 999,
                c["title"],
                c.get("section_id", ""),
                c.get("section_title", ""),
                int(c["tier"]),
                int(st.get("prose_words", 0)),
                int(card_count_by_chapter.get(cid, 0)),
                int(st.get("table_count", 0)),
                int(st.get("figure_count", 0)),
                int(st.get("flowchart_count", 0)),
                int(st.get("box_count", 0)),
            ),
        )

    # 1b. Insert all topic packets (covers both synthesized cards & raw uncarded fallback packets)
    for pid, pkt in packet_meta.items():
        cid = pkt["chapter_id"]
        ch_info = chap_meta_by_id.get(cid, {})
        vol = int(ch_info.get("volume", 1 if cid.startswith("V1_") else 2))
        try:
            order_num = int(pid.split("_P")[-1])
        except ValueError:
            order_num = 0
        conn.execute(
            "INSERT INTO packets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                cid,
                vol,
                int(pkt.get("tier", ch_info.get("tier", 1))),
                pkt.get("topic_title", ch_info.get("title", pid)),
                order_num,
                int(pkt.get("word_count", 0)),
                1 if pid in verified_ids else 0,
                json.dumps(pkt.get("chunk_ids", []), ensure_ascii=False),
                json.dumps([t["table_id"] for t in pkt.get("attached_tables", [])], ensure_ascii=False),
                json.dumps([b["box_id"] for b in pkt.get("attached_boxes", [])], ensure_ascii=False),
                json.dumps([f["figure_id"] for f in pkt.get("attached_figures", [])], ensure_ascii=False),
            ),
        )

    # 2. Insert all raw chunks + FTS5 index (powers [Source] drawer & 100% full-text search)
    chunks_dir = parsed_dir / "chapters"
    total_chunks = 0
    for ch_file in sorted(chunks_dir.glob("V*.json")):
        ch = json.loads(ch_file.read_text(encoding="utf-8"))
        cid = ch["chapter_id"]
        for chk in ch.get("chunks", []):
            total_chunks += 1
            chk_id = chk["chunk_id"]
            hp = chk.get("heading_path", [])
            paras = chk.get("paragraphs", [])
            plain = " ".join(p.get("text", "") for p in paras if p.get("text"))
            pid = chunk_to_packet.get(chk_id)
            conn.execute(
                "INSERT OR IGNORE INTO chunks VALUES (?,?,?,?,?,?,?)",
                (
                    chk_id,
                    cid,
                    pid,
                    json.dumps(hp, ensure_ascii=False),
                    int(chk.get("word_count", 0)),
                    json.dumps(paras, ensure_ascii=False),
                    plain,
                ),
            )
            conn.execute(
                "INSERT INTO chunks_fts VALUES (?,?,?,?,?)",
                (chk_id, cid, pid or "", " / ".join(str(h) for h in hp), plain),
            )

    # 3. Insert all tables, boxes, figures from manifests + verified flowcharts
    tables_manifest = json.loads((parsed_dir / "tables_manifest.json").read_text(encoding="utf-8")) if (parsed_dir / "tables_manifest.json").exists() else []
    # Merge full headers/rows from chapter files (manifest keeps compact metadata)
    tables_by_id: dict[str, dict[str, Any]] = {}
    boxes_by_id: dict[str, dict[str, Any]] = {}
    for ch_file in sorted(chunks_dir.glob("V*.json")):
        ch = json.loads(ch_file.read_text(encoding="utf-8"))
        for t in ch.get("tables", []):
            tables_by_id[t["table_id"]] = t
        for b in ch.get("boxes", []):
            boxes_by_id[b["box_id"]] = b
    for t in tables_manifest:
        tables_by_id.setdefault(t["table_id"], t)

    for tid, t in tables_by_id.items():
        plain = _cell_rows_text(t.get("caption", ""), t.get("headers", []), t.get("rows", []))
        cid = t["chapter_id"]
        conn.execute(
            "INSERT INTO tables_data VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                tid,
                cid,
                table_to_card.get(tid),
                table_to_packet.get(tid),
                t.get("caption", ""),
                json.dumps(t.get("heading_path", []), ensure_ascii=False),
                json.dumps(t.get("headers", []), ensure_ascii=False),
                json.dumps(t.get("rows", []), ensure_ascii=False),
                int(t.get("raw_word_count", 0)),
                plain,
            ),
        )
        conn.execute(
            "INSERT INTO tables_fts VALUES (?,?,?,?)",
            (tid, cid, t.get("caption", ""), plain),
        )

    def _fallback_packet_for_item(chapter_id: str, heading_path: list[str]) -> str | None:
        ch_pkts = packets_by_chapter.get(chapter_id, [])
        if not ch_pkts:
            return None
        hp_low = [h.lower() for h in heading_path]
        for pkt in ch_pkts:
            for chk in pkt.get("chunks", []):
                chp = [x.lower() for x in chk.get("heading_path", [])]
                if len(chp) >= 2 and len(hp_low) >= 2 and chp[1] == hp_low[1]:
                    return pkt["packet_id"]
        return ch_pkts[0]["packet_id"]

    boxes_manifest = json.loads((parsed_dir / "boxes_manifest.json").read_text(encoding="utf-8")) if (parsed_dir / "boxes_manifest.json").exists() else []
    for b in boxes_manifest:
        boxes_by_id.setdefault(b["box_id"], b)
    for bid, b in boxes_by_id.items():
        items = b.get("items", []) or []
        plain = " ".join([b.get("label", ""), b.get("title", "")] + [str(i) for i in items])
        cid = b["chapter_id"]
        pkt_id = box_to_packet.get(bid) or _fallback_packet_for_item(cid, b.get("heading_path", []))
        conn.execute(
            "INSERT INTO boxes_data VALUES (?,?,?,?,?,?,?,?,?)",
            (
                bid,
                cid,
                box_to_card.get(bid),
                pkt_id,
                b.get("label", ""),
                b.get("title", ""),
                json.dumps(b.get("heading_path", []), ensure_ascii=False),
                json.dumps(items, ensure_ascii=False),
                plain,
            ),
        )
        conn.execute(
            "INSERT INTO boxes_fts VALUES (?,?,?,?,?)",
            (bid, cid, b.get("label", ""), b.get("title", ""), plain),
        )

    figs_manifest = json.loads((parsed_dir / "figures_manifest.json").read_text(encoding="utf-8")) if (parsed_dir / "figures_manifest.json").exists() else []
    for f in figs_manifest:
        fid = f["figure_id"]
        cid = f["chapter_id"]
        imgs = f.get("images", []) or []
        primary_rel = imgs[0]["media_rel"] if imgs else ""
        signs_joined = "; ".join(dict.fromkeys(s for s in figure_signs.get(fid, []) if s))
        mods = f.get("modalities", []) or []
        is_fc = 1 if (f.get("is_flowchart") or fid in flowcharts_by_id) else 0
        conn.execute(
            "INSERT INTO figures VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fid,
                cid,
                figure_to_card.get(fid),
                figure_to_packet.get(fid),
                f.get("label", ""),
                f.get("caption", ""),
                json.dumps(f.get("heading_path", []), ensure_ascii=False),
                json.dumps(mods, ensure_ascii=False),
                primary_rel,
                json.dumps(imgs, ensure_ascii=False),
                is_fc,
                signs_joined,
            ),
        )
        conn.execute(
            "INSERT INTO figures_fts VALUES (?,?,?,?,?,?)",
            (fid, cid, f.get("label", ""), f.get("caption", ""), " ".join(mods), signs_joined),
        )

    for fid, fc in flowcharts_by_id.items():
        tree = fc.get("ocr_repaired") or fc.get("ocr") or {}
        rules = tree.get("decision_rules", []) or []
        cutoffs = tree.get("key_cutoffs", []) or []
        bullets = tree.get("summary_bullets", []) or []
        plain = " ".join(
            [fc.get("caption", ""), tree.get("entry_node", "")]
            + [f"{r.get('condition_path', '')} {r.get('action_or_diagnosis', '')}" for r in rules]
            + [str(c) for c in cutoffs]
            + [str(b) for b in bullets]
        )
        status = (
            (fc.get("audit_repaired") or {}).get("overall_status")
            or (fc.get("audit") or {}).get("overall_status")
            or "PASS"
        )
        conn.execute(
            "INSERT INTO flowcharts VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                fid,
                fc["chapter_id"],
                fc.get("label", ""),
                fc.get("caption", ""),
                fc.get("media_rel", ""),
                tree.get("entry_node", ""),
                json.dumps(rules, ensure_ascii=False),
                json.dumps(cutoffs, ensure_ascii=False),
                json.dumps(bullets, ensure_ascii=False),
                status,
            ),
        )
        conn.execute(
            "INSERT INTO flowcharts_fts VALUES (?,?,?,?,?)",
            (fid, fc["chapter_id"], fc.get("label", ""), tree.get("entry_node", ""), plain),
        )

    # 4. Build normalized entity index & metadata for Dedup + Correlator
    cards_meta: list[dict[str, Any]] = []
    card_entities_map: dict[str, set[str]] = defaultdict(set)
    # entity_key -> {display, chapters, cards: [(card_id, volume, category, raw_label)]}
    entity_registry: dict[tuple[str, str], dict[str, Any]] = {}

    for doc in cards_raw:
        card_id = doc["packet_id"]
        cid = doc["chapter_id"]
        ch_info = chap_meta_by_id.get(cid, {})
        vol = int(ch_info.get("volume", 1 if cid.startswith("V1_") else 2))
        body = doc.get("card", {})
        pkt = packet_meta.get(card_id, {})

        # Order parsed from V1_Ch05_P010 -> 10
        try:
            order_num = int(card_id.split("_P")[-1])
        except ValueError:
            order_num = 0

        # Collect chunk_ids cleanly
        cids: list[str] = list(pkt.get("chunk_ids", []))
        for b in body.get("bullets_with_provenance", []):
            for scid in b.get("source_chunk_ids", []):
                if "_C" in scid and scid not in cids:
                    cids.append(scid)

        fc_in_card = sum(1 for f in doc.get("attached_figures", []) if f.get("figure_id") in flowcharts_by_id or f.get("is_flowchart"))

        ents = body.get("entities", {}) or {}
        cat_sources = [
            ("disease", ents.get("diseases", []) or []),
            ("sign", ents.get("signs", []) or []),
            ("lexicon", ents.get("lexicons_staging", []) or []),
            ("modality", ents.get("modalities", []) or []),
        ]
        # Also include specific topic tail as a disease/concept signal for matching
        for cat, raw_vals in cat_sources:
            for rv in raw_vals:
                canon, disp = canonicalize_entity(str(rv))
                if not canon:
                    continue
                if cat != "modality":
                    card_entities_map[card_id].add(f"{cat}:{canon}")
                reg_key = (canon, cat)
                if reg_key not in entity_registry:
                    entity_registry[reg_key] = {
                        "canonical_key": canon,
                        "category": cat,
                        "display_name": disp,
                        "chapters": set(),
                        "links": [],
                    }
                entity_registry[reg_key]["chapters"].add(cid)
                entity_registry[reg_key]["links"].append((card_id, vol, cid, disp))

        novelty_text = " ".join(
            [body.get("next_best_step", ""), body.get("toacs_viva_script", "")]
            + list(body.get("cutoffs_and_staging", []) or [])
            + list(body.get("pitfalls_and_contraindications", []) or [])
        )
        full_text = " ".join(
            [body.get("core_pattern", ""), novelty_text]
            + list(body.get("key_imaging_findings", []) or [])
            + list(body.get("top_differentials", []) or [])
        )

        cards_meta.append(
            {
                "card_id": card_id,
                "chapter_id": cid,
                "volume": vol,
                "tier": int(body.get("exam_tier", ch_info.get("tier", 1))),
                "topic_title": body.get("topic_title") or doc.get("topic_title", ""),
                "card_order": order_num,
                "writer_model": doc.get("writer_model", ""),
                "gate2_model": doc.get("gate2_model", ""),
                "word_count_source": int(pkt.get("word_count", 0)),
                "word_count_study": _study_word_count(body),
                "has_tables": 1 if doc.get("attached_tables") else 0,
                "has_figures": 1 if doc.get("attached_figures") else 0,
                "has_flowcharts": 1 if fc_in_card else 0,
                "has_boxes": 1 if doc.get("attached_boxes") else 0,
                "chunk_ids": cids,
                "doc": doc,
                "novelty_text": novelty_text,
                "full_text": full_text,
            }
        )

    dedup_map = _dedup_ch91_92(cards_meta, card_entities_map)

    # 5. Insert cards, FTS5 rows, and flashcards bank
    dedup_counts: Counter[str] = Counter()
    for cm in cards_meta:
        card_id = cm["card_id"]
        role, primary_id, score = dedup_map[card_id]
        dedup_counts[role] += 1
        doc = cm["doc"]
        body = doc["card"]

        conn.execute(
            "INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                card_id,
                cm["chapter_id"],
                cm["volume"],
                cm["tier"],
                cm["topic_title"],
                cm["card_order"],
                cm["writer_model"],
                cm["gate2_model"],
                cm["word_count_source"],
                cm["word_count_study"],
                role,
                primary_id,
                score,
                cm["has_tables"],
                cm["has_figures"],
                cm["has_flowcharts"],
                cm["has_boxes"],
                json.dumps(cm["chunk_ids"], ensure_ascii=False),
                json.dumps(doc, ensure_ascii=False),
            ),
        )

        ents = body.get("entities", {}) or {}
        ents_flat = " ".join(
            str(x)
            for k in ("diseases", "signs", "modalities", "lexicons_staging")
            for x in (ents.get(k, []) or [])
        )
        prov_flat = " ".join(
            f"{b.get('bullet', '')} {b.get('supporting_quote', '')}"
            for b in (body.get("bullets_with_provenance", []) or [])
        )
        fc_flat = " ".join(
            f"{fc.get('front', '')} {fc.get('back', '')}"
            for fc in (body.get("flashcards", []) or [])
        )
        conn.execute(
            "INSERT INTO cards_fts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                card_id,
                cm["chapter_id"],
                cm["topic_title"],
                body.get("core_pattern", ""),
                body.get("modality_of_choice", ""),
                " ".join(body.get("key_imaging_findings", []) or []),
                " ".join(body.get("top_differentials", []) or []),
                " ".join(body.get("cutoffs_and_staging", []) or []),
                " ".join(body.get("pitfalls_and_contraindications", []) or []),
                body.get("next_best_step", ""),
                body.get("toacs_viva_script", ""),
                ents_flat,
                prov_flat,
                fc_flat,
            ),
        )

        for idx, fc in enumerate(body.get("flashcards", []) or [], 1):
            conn.execute(
                "INSERT INTO flashcards_bank VALUES (?,?,?,?,?,?,?,?)",
                (
                    f"{card_id}_FC{idx}",
                    card_id,
                    cm["chapter_id"],
                    cm["tier"],
                    fc.get("card_type", "general"),
                    fc.get("front", ""),
                    fc.get("back", ""),
                    json.dumps(fc.get("source_chunk_ids", []), ensure_ascii=False),
                ),
            )

    # 6. Insert Correlator entities & compute cross-chapter/cross-volume card relations
    cross_vol_count = 0
    entity_df: dict[str, float] = {}
    card_entity_rows: dict[str, list[tuple[str, str]]] = defaultdict(list)

    for (canon, cat), info in sorted(entity_registry.items()):
        seen_cards: dict[str, tuple[int, str, str]] = {}
        for card_id, vol, cid, disp in info["links"]:
            seen_cards.setdefault(card_id, (vol, cid, disp))
        vol1_c = sum(1 for v, _, _ in seen_cards.values() if v == 1)
        vol2_c = sum(1 for v, _, _ in seen_cards.values() if v == 2)
        spans_both = 1 if (vol1_c > 0 and vol2_c > 0) else 0
        if spans_both and cat != "modality":
            cross_vol_count += 1

        cur = conn.execute(
            "INSERT INTO correlator_entities (canonical_key, category, display_name, card_count, chapter_count, spans_both_volumes, vol1_count, vol2_count, chapters_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                canon,
                cat,
                info["display_name"],
                len(seen_cards),
                len(info["chapters"]),
                spans_both,
                vol1_c,
                vol2_c,
                json.dumps(sorted(info["chapters"])),
            ),
        )
        eid = cur.lastrowid
        for card_id, (_, _, disp) in seen_cards.items():
            conn.execute(
                "INSERT INTO card_entity_links VALUES (?,?,?,?)",
                (card_id, eid, cat, disp),
            )
            if cat != "modality":
                card_entity_rows[card_id].append((f"{cat}:{canon}", info["display_name"]))
        if cat != "modality":
            entity_df[f"{cat}:{canon}"] = len(seen_cards)

    # Compute top cross-chapter related cards via IDF-weighted shared entities
    total_cards = max(1, len(cards_meta))
    posting: dict[str, list[tuple[str, int, str, str]]] = defaultdict(list)
    meta_by_id = {cm["card_id"]: cm for cm in cards_meta}
    for card_id, items in card_entity_rows.items():
        cm = meta_by_id[card_id]
        for key, disp in items:
            posting[key].append((card_id, cm["volume"], cm["chapter_id"], disp))

    for cm in cards_meta:
        src_id = cm["card_id"]
        src_vol = cm["volume"]
        src_cid = cm["chapter_id"]
        scores: Counter[str] = Counter()
        shared_labels: dict[str, list[str]] = defaultdict(list)

        for key, disp in card_entity_rows.get(src_id, []):
            df = entity_df.get(key, 1.0)
            if df < 2 or df > max(25.0, total_cards * 0.2):
                continue
            idf = math.log(1.0 + total_cards / df)
            weight = idf * (1.5 if key.startswith("disease:") else 1.2 if key.startswith("sign:") else 1.0)
            for tgt_id, tgt_vol, tgt_cid, _ in posting[key]:
                if tgt_id == src_id or tgt_cid == src_cid:
                    continue
                boost = 1.25 if tgt_vol != src_vol else 1.0
                scores[tgt_id] += weight * boost
                if disp not in shared_labels[tgt_id]:
                    shared_labels[tgt_id].append(disp)

        for tgt_id, sc in scores.most_common(8):
            cross = 1 if meta_by_id[tgt_id]["volume"] != src_vol else 0
            conn.execute(
                "INSERT INTO card_relations VALUES (?,?,?,?,?)",
                (src_id, tgt_id, round(sc, 3), cross, json.dumps(shared_labels[tgt_id][:6], ensure_ascii=False)),
            )

    conn.commit()
    conn.close()
    os.replace(tmp_db, output_db)

    summary = {
        "total_chapters": len(chapters_index),
        "total_packets": len(packet_meta),
        "total_cards": len(cards_meta),
        "total_chunks": total_chunks,
        "total_tables": len(tables_by_id),
        "total_boxes": len(boxes_by_id),
        "total_figures": len(figs_manifest),
        "total_flowcharts": len(flowcharts_by_id),
        "correlator_entities": len(entity_registry),
        "cross_volume_entities": cross_vol_count,
        "ch91_92_dedup": dict(dedup_counts),
        "output_db": str(output_db),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(build_knowledge_base(), indent=2))
