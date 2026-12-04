"""Unit tests for Gate-1 deterministic parity verifier and topic packet bundling."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from topic_bundler import build_topic_packets
from verifier import build_packet_source_map, verify_card_gate1


def _sample_chunks():
    return {
        "V1_Ch41_C0001": {
            "chunk_id": "V1_Ch41_C0001",
            "heading_path": ["Adrenals", "Adrenal Adenoma"],
            "paragraphs": [
                {
                    "text": "On noncontrast CT, an attenuation value <= 10 HU is diagnostic of lipid-rich adenoma. Absolute percentage washout >= 60% confirms adenoma. Biopsy is contraindicated if pheochromocytoma is not excluded."
                }
            ],
        }
    }


def test_gate1_passes_exact_grounded_card():
    chunks = _sample_chunks()
    card = {
        "bullets_with_provenance": [
            {
                "section": "cutoff_staging",
                "bullet": "NECT attenuation <= 10 HU or APW >= 60% diagnoses lipid-rich adrenal adenoma.",
                "source_chunk_ids": ["V1_Ch41_C0001"],
                "supporting_quote": "attenuation value <= 10 HU is diagnostic of lipid-rich adenoma",
            },
            {
                "section": "pitfall",
                "bullet": "Biopsy is contraindicated unless pheochromocytoma is excluded.",
                "source_chunk_ids": ["V1_Ch41_C0001"],
                "supporting_quote": "Biopsy is contraindicated if pheochromocytoma is not excluded",
            },
        ],
        "flashcards": [
            {
                "card_type": "cutoff",
                "front": "Adrenal adenoma NECT & APW cutoffs?",
                "back": "<= 10 HU on NECT; APW >= 60%",
                "source_chunk_ids": ["V1_Ch41_C0001"],
            }
        ],
    }
    res = verify_card_gate1(card, chunks, {"V1_Ch41_C0001"})
    assert res["status"] == "PASS", res["issues"]


def test_gate1_catches_comparator_flip_and_fake_number_and_quote():
    chunks = _sample_chunks()
    bad_card = {
        "bullets_with_provenance": [
            {
                "section": "cutoff_staging",
                "bullet": "NECT attenuation >= 10 HU and APW >= 75% diagnoses adenoma.",
                "source_chunk_ids": ["V1_Ch41_C0001"],
                "supporting_quote": "Completely fabricated quote not in book",
            }
        ],
        "flashcards": [],
    }
    res = verify_card_gate1(bad_card, chunks, {"V1_Ch41_C0001"})
    assert res["status"] == "FLAGGED"
    joined = " | ".join(res["issues"])
    assert "comparator flip" in joined
    assert "75" in joined
    assert "supporting_quote not found" in joined


def test_topic_bundler_pilot_chapters():
    ch40 = json.loads(Path(r"c:\Users\Admin\Desktop\Sutton\data\parsed\chapters\V1_Ch40.json").read_text(encoding="utf-8"))
    pkts = build_topic_packets(ch40)
    assert len(pkts) >= 8
    assert any("Angiomyolipoma" in p["topic_title"] for p in pkts)


def test_gate1_accepts_table_id_citations():
    pkt = {
        "chunks": [{"chunk_id": "V1_Ch12_C0005", "heading_path": ["Opacified Hemithorax"], "paragraphs": [{"text": "Frontal CXR"}]}],
        "attached_tables": [
            {
                "table_id": "V1_Ch12_T002",
                "caption": "Opacified Hemithorax",
                "headers": [[{"text": "Cause"}, {"text": "Findings"}]],
                "rows": [[{"text": "Atelectasis"}, {"text": "Ipsilateral mediastinal shift"}]],
            }
        ],
    }
    smap = build_packet_source_map(pkt)
    card = {
        "bullets_with_provenance": [
            {
                "section": "differential",
                "bullet": "Atelectasis shows ipsilateral mediastinal shift.",
                "source_chunk_ids": ["V1_Ch12_T002"],
                "supporting_quote": "Ipsilateral mediastinal shift",
            }
        ],
        "flashcards": [],
    }
    res = verify_card_gate1(card, smap, set(smap.keys()))
    assert res["status"] == "PASS", res["issues"]


def test_phase3_cross_family_and_one_screen_prompt():
    from prompts import build_synthesis_prompt
    from run_phase3 import DEEPSEEK_MODEL, SONNET_MODEL, assign_writer, audit_family_for_writer

    assert {assign_writer(0), assign_writer(1)} == {"deepseek", "sonnet"}
    assert audit_family_for_writer(DEEPSEEK_MODEL) == "sonnet"
    assert audit_family_for_writer(SONNET_MODEL) == "deepseek"
    p = build_synthesis_prompt(
        {
            "chapter_id": "V1_Ch05",
            "chapter_title": "Radiation",
            "tier": 1,
            "topic_title": "Test",
            "chunks": [{"chunk_id": "V1_Ch05_C0001", "heading_path": ["Radiation"], "paragraphs": [{"text": "Sample."}]}],
        }
    )
    assert "toacs_viva_script`: <= 60 words" in p
