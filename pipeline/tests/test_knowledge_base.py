"""Tests for Phase 3B cross-volume correlator, Ch 91-92 dedup, and SQLite FTS5 knowledge base builder."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_knowledge_base import build_knowledge_base, canonicalize_entity


def _make_verified_card(
    packet_id: str,
    chapter_id: str,
    topic_title: str,
    diseases: list[str],
    signs: list[str],
    cutoffs: list[str],
    next_step: str,
    tier: int = 1,
    chunk_ids: list[str] | None = None,
    quote: str = "Acute pancreatitis causes peripancreatic fat stranding on CT.",
    tables: list[dict] | None = None,
    figures: list[dict] | None = None,
) -> dict:
    cids = chunk_ids or [f"{chapter_id}_C0001"]
    return {
        "packet_id": packet_id,
        "chapter_id": chapter_id,
        "topic_title": topic_title,
        "writer_model": "claude-sonnet-5-5#xhigh",
        "gate2_model": "opencode-go/deepseek-v4.1-flash#max",
        "card": {
            "topic_title": topic_title,
            "exam_tier": tier,
            "core_pattern": f"{topic_title} core radiographic pattern.",
            "modality_of_choice": "Contrast-enhanced CT",
            "key_imaging_findings": signs[:2] or ["Diffuse enlargement"],
            "top_differentials": ["Alternative diagnosis"],
            "cutoffs_and_staging": cutoffs or ["Threshold >5 cm"],
            "pitfalls_and_contraindications": ["Avoid premature CT <48h"],
            "next_best_step": next_step,
            "toacs_viva_script": "Examiner: Modality? Candidate: CECT at 48-72h.",
            "bullets_with_provenance": [
                {
                    "section": "finding",
                    "bullet": signs[0] if signs else "Diffuse enlargement",
                    "source_chunk_ids": cids,
                    "supporting_quote": quote,
                }
            ],
            "flashcards": [
                {
                    "card_type": "cutoff",
                    "front": f"{topic_title}: timing of CECT?",
                    "back": "48-72 hours after onset.",
                    "source_chunk_ids": cids,
                }
            ],
            "entities": {
                "diseases": diseases,
                "signs": signs,
                "modalities": ["CT", "Contrast-enhanced CT"],
                "lexicons_staging": ["Revised Atlanta", "CT severity index"],
            },
            "skipped_fluff_summary": "Skipped epidemiology details.",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": tables or [],
        "attached_boxes": [],
        "attached_figures": figures or [],
    }


def test_canonicalize_entity_unifies_spelling_acronyms_and_drops_noise() -> None:
    assert canonicalize_entity("Haemoptysis") == ("hemoptysis", "Haemoptysis")
    assert canonicalize_entity("Oesophageal varices") == ("esophageal varices", "Oesophageal varices")
    assert canonicalize_entity("Hepatocellular carcinoma (HCC)")[0] == "hepatocellular carcinoma"
    assert canonicalize_entity("HCC")[0] == "hepatocellular carcinoma"
    assert canonicalize_entity("TB")[0] == "tuberculosis"
    assert canonicalize_entity("Tuberculosis")[0] == "tuberculosis"
    assert canonicalize_entity("CT")[0] is None
    assert canonicalize_entity("Pain")[0] is None
    assert canonicalize_entity("Not specified in this section")[0] is None


def test_build_knowledge_base_correlator_dedup_and_fts5(tmp_path: Path) -> None:
    parsed_dir = tmp_path / "parsed"
    chapters_dir = parsed_dir / "chapters"
    chapters_dir.mkdir(parents=True)
    verified_dir = tmp_path / "verified"
    verified_dir.mkdir()
    packets_dir = tmp_path / "packets"
    packets_dir.mkdir()
    flowcharts_dir = tmp_path / "flowcharts"
    flowcharts_dir.mkdir()

    # Chapters index: Vol 1 Ch34 (Pancreas), Vol 2 Ch78 (CNS TB), Vol 2 Ch92 (Acute Abdomen)
    chapters_index = [
        {
            "chapter_id": "V1_Ch34",
            "volume": 1,
            "chapter_num": 34,
            "title": "The Pancreas",
            "section_id": "Section D",
            "section_title": "Abdomen and Gastrointestinal Tract",
            "tier": 1,
            "stats": {"prose_words": 5000, "table_count": 1, "figure_count": 1, "flowchart_count": 0, "box_count": 0},
        },
        {
            "chapter_id": "V2_Ch78",
            "volume": 2,
            "chapter_num": 78,
            "title": "CNS Infections",
            "section_id": "Section I",
            "section_title": "Central Nervous System and Spine",
            "tier": 1,
            "stats": {"prose_words": 4000, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        },
        {
            "chapter_id": "V2_Ch92",
            "volume": 2,
            "chapter_num": 92,
            "title": "Acute Abdomen",
            "section_id": "Section K",
            "section_title": "Emergency and Trauma Radiology",
            "tier": 3,
            "stats": {"prose_words": 6000, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        },
        {
            "chapter_id": "V2_App_Ossification",
            "volume": 2,
            "chapter_num": None,
            "title": "Centres of Ossification",
            "section_id": "Appendix",
            "section_title": "Centres of Ossification",
            "tier": 1,
            "stats": {"prose_words": 735, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        },
    ]
    (parsed_dir / "chapters_index.json").write_text(json.dumps(chapters_index), encoding="utf-8")

    # Chapters raw JSON
    (chapters_dir / "V1_Ch34.json").write_text(
        json.dumps(
            {
                "chapter_id": "V1_Ch34",
                "volume": 1,
                "chapter_num": 34,
                "title": "The Pancreas",
                "section_id": "Section D",
                "section_title": "Abdomen and Gastrointestinal Tract",
                "tier": 1,
                "chunks": [
                    {
                        "chunk_id": "V1_Ch34_C0001",
                        "chapter_id": "V1_Ch34",
                        "heading_path": ["The Pancreas", "Acute Pancreatitis"],
                        "word_count": 180,
                        "paragraphs": [{"text": "Acute pancreatitis causes peripancreatic fat stranding on CT."}],
                    }
                ],
                "tables": [],
                "figures": [],
                "boxes": [],
            }
        ),
        encoding="utf-8",
    )
    (chapters_dir / "V2_Ch78.json").write_text(
        json.dumps(
            {
                "chapter_id": "V2_Ch78",
                "volume": 2,
                "chapter_num": 78,
                "title": "CNS Infections",
                "section_id": "Section I",
                "section_title": "Central Nervous System and Spine",
                "tier": 1,
                "chunks": [
                    {
                        "chunk_id": "V2_Ch78_C0001",
                        "chapter_id": "V2_Ch78",
                        "heading_path": ["CNS Infections", "Tuberculosis"],
                        "word_count": 140,
                        "paragraphs": [{"text": "CNS tuberculosis shows basal meningeal exudates."}],
                    }
                ],
                "tables": [],
                "figures": [],
                "boxes": [],
            }
        ),
        encoding="utf-8",
    )
    (chapters_dir / "V2_Ch92.json").write_text(
        json.dumps(
            {
                "chapter_id": "V2_Ch92",
                "volume": 2,
                "chapter_num": 92,
                "title": "Acute Abdomen",
                "section_id": "Section K",
                "section_title": "Emergency and Trauma Radiology",
                "tier": 3,
                "chunks": [
                    {
                        "chunk_id": "V2_Ch92_C0001",
                        "chapter_id": "V2_Ch92",
                        "heading_path": ["Acute Abdomen", "Acute Pancreatitis"],
                        "word_count": 220,
                        "paragraphs": [{"text": "Emergency CECT excludes pancreatic necrosis and infected fluid."}],
                    },
                    {
                        "chunk_id": "V2_Ch92_C0002",
                        "chapter_id": "V2_Ch92",
                        "heading_path": ["Acute Abdomen", "Sigmoid Volvulus"],
                        "word_count": 190,
                        "paragraphs": [{"text": "Coffee bean sign indicates sigmoid volvulus."}],
                    },
                ],
                "tables": [],
                "figures": [],
                "boxes": [],
            }
        ),
        encoding="utf-8",
    )

    table_sample = {
        "table_id": "V1_Ch34_T001",
        "chapter_id": "V1_Ch34",
        "caption": "Revised Atlanta Classification",
        "heading_path": ["The Pancreas", "Acute Pancreatitis"],
        "headers": [[{"text": "Severity", "images": []}, {"text": "Criteria", "images": []}]],
        "rows": [[{"text": "Severe", "images": []}, {"text": "Persistent organ failure >48h", "images": []}]],
        "raw_word_count": 12,
    }
    fig_sample = {
        "figure_id": "V1_Ch34_F001",
        "chapter_id": "V1_Ch34",
        "label": "Figure 34.1",
        "is_flowchart": False,
        "caption": "CECT demonstrating necrotizing pancreatitis.",
        "heading_path": ["The Pancreas", "Acute Pancreatitis"],
        "modalities": ["CT"],
        "images": [
            {"media_rel": "vol1/fig34_1a.webp", "width": 500, "height": 400},
            {"media_rel": "vol1/fig34_1b.webp", "width": 500, "height": 400},
        ],
    }
    (parsed_dir / "figures_manifest.json").write_text(json.dumps([fig_sample]), encoding="utf-8")
    (parsed_dir / "tables_manifest.json").write_text(json.dumps([table_sample]), encoding="utf-8")
    (parsed_dir / "boxes_manifest.json").write_text(json.dumps([]), encoding="utf-8")

    # Flowchart JSON
    (flowcharts_dir / "V1_Ch34_F002.json").write_text(
        json.dumps(
            {
                "figure_id": "V1_Ch34_F002",
                "chapter_id": "V1_Ch34",
                "label": "Flowchart 34.1",
                "caption": "Flowchart 34.1 Acute pancreatitis triage.",
                "media_rel": "vol1/fc34_1.webp",
                "audit": {"overall_status": "PASS"},
                "ocr": {
                    "figure_id": "V1_Ch34_F002",
                    "label": "Flowchart 34.1",
                    "entry_node": "Suspected acute pancreatitis",
                    "decision_rules": [{"condition_path": "SIRS >48h", "action_or_diagnosis": "Urgent CECT"}],
                    "key_cutoffs": ["48-72h", ">48h"],
                    "summary_bullets": ["Obtain CECT at 48-72h if non-resolving."],
                },
            }
        ),
        encoding="utf-8",
    )

    # Verified cards: V1_Ch34_P001 (Pancreatitis + Tuberculosis incidental), V2_Ch78_P001 (CNS TB), V2_Ch92_P001 (Acute Pancreatitis overlap), V2_Ch92_P002 (Volvulus unique)
    c1 = _make_verified_card(
        "V1_Ch34_P001",
        "V1_Ch34",
        "Acute Pancreatitis",
        ["Acute pancreatitis", "Tuberculosis"],
        ["Peripancreatic fat stranding", "Sentinel loop"],
        ["CT severity index >=7 indicates severe disease"],
        "Perform CECT at 48-72 hours.",
        tier=1,
        chunk_ids=["V1_Ch34_C0001"],
        tables=[table_sample],
        figures=[fig_sample],
    )
    c2 = _make_verified_card(
        "V2_Ch78_P001",
        "V2_Ch78",
        "CNS Tuberculosis",
        ["Tuberculosis", "Tuberculoma"],
        ["Basal meningeal exudates", "Ring-enhancing lesions"],
        ["CSF lymphocytes elevated"],
        "Obtain MRI brain with gadolinium.",
        tier=1,
        chunk_ids=["V2_Ch78_C0001"],
        quote="CNS tuberculosis shows basal meningeal exudates.",
    )
    # Emergency delta card in V2_Ch92 overlapping Acute Pancreatitis with extra acute triage wording
    c3 = _make_verified_card(
        "V2_Ch92_P001",
        "V2_Ch92",
        "Pancreas / Acute Pancreatitis",
        ["Acute pancreatitis"],
        ["Peripancreatic fat stranding", "Free intraperitoneal fluid", "Pseudoaneurysm rupture"],
        ["Emergency angiography if active arterial extravasation"],
        "Urgent catheter embolization if pseudoaneurysm bleeds.",
        tier=3,
        chunk_ids=["V2_Ch92_C0001"],
        quote="Emergency CECT excludes pancreatic necrosis and infected fluid.",
    )
    c4 = _make_verified_card(
        "V2_Ch92_P002",
        "V2_Ch92",
        "Sigmoid Volvulus",
        ["Sigmoid volvulus"],
        ["Coffee bean sign"],
        ["Cecum >9 cm high perforation risk"],
        "Perform water-soluble contrast enema or endoscopic decompression.",
        tier=3,
        chunk_ids=["V2_Ch92_C0002"],
        quote="Coffee bean sign indicates sigmoid volvulus.",
    )

    for cid, obj in [("V1_Ch34_P001", c1), ("V2_Ch78_P001", c2), ("V2_Ch92_P001", c3), ("V2_Ch92_P002", c4)]:
        (verified_dir / f"{cid}.json").write_text(json.dumps(obj), encoding="utf-8")

    out_db = tmp_path / "sutton_kb.db"
    report_path = tmp_path / "correlator_report.json"
    summary = build_knowledge_base(
        parsed_dir=parsed_dir,
        verified_dir=verified_dir,
        packets_dir=packets_dir,
        flowcharts_dir=flowcharts_dir,
        output_db=out_db,
        report_path=report_path,
    )

    assert out_db.exists()
    assert summary["total_cards"] == 4
    assert summary["cross_volume_entities"] >= 1

    conn = sqlite3.connect(out_db)
    conn.row_factory = sqlite3.Row

    # Cross-volume TB check
    tb_row = conn.execute(
        "SELECT * FROM correlator_entities WHERE canonical_key = 'tuberculosis'"
    ).fetchone()
    assert tb_row is not None
    assert tb_row["spans_both_volumes"] == 1
    assert tb_row["vol1_count"] == 1
    assert tb_row["vol2_count"] == 1

    # Ch 92 dedup check: Pancreatitis linked to V1_Ch34_P001, Sigmoid Volvulus stays unique
    pan_row = conn.execute("SELECT * FROM cards WHERE card_id = 'V2_Ch92_P001'").fetchone()
    assert pan_row["overlap_primary_card_id"] == "V1_Ch34_P001"
    assert pan_row["dedup_role"] in ("emergency_delta", "redundant_overview")
    vol_row = conn.execute("SELECT * FROM cards WHERE card_id = 'V2_Ch92_P002'").fetchone()
    assert vol_row["dedup_role"] == "unique"
    assert vol_row["overlap_primary_card_id"] is None

    # Multi-panel figure preservation + flowchart preservation
    fig_row = conn.execute("SELECT * FROM figures WHERE figure_id = 'V1_Ch34_F001'").fetchone()
    assert json.loads(fig_row["images_json"])[1]["media_rel"] == "vol1/fig34_1b.webp"
    fc_row = conn.execute("SELECT * FROM flowcharts WHERE figure_id = 'V1_Ch34_F002'").fetchone()
    assert fc_row["entry_node"] == "Suspected acute pancreatitis"

    # FTS5 search checks
    fts_hits = conn.execute("SELECT card_id FROM cards_fts WHERE cards_fts MATCH 'Coffee'").fetchall()
    assert [r["card_id"] for r in fts_hits] == ["V2_Ch92_P002"]
    tbl_hits = conn.execute("SELECT table_id FROM tables_fts WHERE tables_fts MATCH 'Atlanta'").fetchall()
    assert [r["table_id"] for r in tbl_hits] == ["V1_Ch34_T001"]
    fc_hits = conn.execute("SELECT figure_id FROM flowcharts_fts WHERE flowcharts_fts MATCH 'triage OR CECT'").fetchall()
    assert [r["figure_id"] for r in fc_hits] == ["V1_Ch34_F002"]
    chk_hits = conn.execute("SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH 'basal'").fetchall()
    assert [r["chunk_id"] for r in chk_hits] == ["V2_Ch78_C0001"]

    conn.close()


def test_aliases_hrct_unification_and_short_acronym_guard() -> None:
    app_dir = str(Path(__file__).resolve().parents[2] / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    from backend.search_plan import build_search_plan

    assert canonicalize_entity("HRCT")[0] == "high-resolution ct"
    assert canonicalize_entity("High-resolution CT")[0] == "high-resolution ct"

    plan_hrct = build_search_plan("HRCT")
    assert "high-resolution ct" in [x.lower() for x in plan_hrct.expanded_terms]
    assert plan_hrct.matches_text("High-resolution CT shows honeycombing.")

    plan_pe = build_search_plan("PE")
    assert plan_pe.matches_text("CTPA confirms acute PE.")
    assert plan_pe.matches_text("Suspected pulmonary embolism on CTPA.")
    assert not plan_pe.matches_text("Pediatric peripancreatic lesion without vascular defect.")

    plan_hem = build_search_plan("hemorrhage")
    assert "haemorrhage" in [x.lower() for x in plan_hem.expanded_terms]
