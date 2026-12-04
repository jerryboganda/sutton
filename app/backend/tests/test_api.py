"""Integration & unit tests for Sutton FCPS private backend API, auth, FSRS, TOACS, and private media."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from backend.auth import ensure_admin_user, purge_expired_sessions
from backend.db import AppSettings, init_users_db
from backend.fsrs import schedule_fsrs_review
from backend.main import create_app, local_day_bounds
from pipeline.build_knowledge_base import build_knowledge_base


def _seed_test_env(tmp_path: Path) -> tuple[AppSettings, TestClient]:
    parsed_dir = tmp_path / "parsed"
    chapters_dir = parsed_dir / "chapters"
    chapters_dir.mkdir(parents=True)
    verified_dir = tmp_path / "verified"
    verified_dir.mkdir()
    media_root = tmp_path / "media"
    (media_root / "vol1").mkdir(parents=True)
    img_path = media_root / "vol1" / "sample_pancreas.webp"
    img_path.write_bytes(b"RIFF\x00\x00\x00\x00WEBP")

    chapters_index = [
        {
            "chapter_id": "V1_Ch34",
            "volume": 1,
            "chapter_num": 34,
            "title": "The Pancreas",
            "section_id": "Section D",
            "section_title": "Abdomen and GI",
            "tier": 1,
            "stats": {"prose_words": 500, "table_count": 1, "figure_count": 1, "flowchart_count": 0, "box_count": 0},
        },
        {
            "chapter_id": "V2_Ch78",
            "volume": 2,
            "chapter_num": 78,
            "title": "CNS Infections",
            "section_id": "Section I",
            "section_title": "CNS",
            "tier": 1,
            "stats": {"prose_words": 400, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        },
    ]
    (parsed_dir / "chapters_index.json").write_text(json.dumps(chapters_index), encoding="utf-8")
    (chapters_dir / "V1_Ch34.json").write_text(
        json.dumps(
            {
                "chapter_id": "V1_Ch34",
                "chunks": [
                    {
                        "chunk_id": "V1_Ch34_C0001",
                        "heading_path": ["The Pancreas", "Acute Pancreatitis"],
                        "word_count": 40,
                        "paragraphs": [{"text": "CECT performed at 48-72h demonstrates pancreatic necrosis accurately."}],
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
        json.dumps({"chapter_id": "V2_Ch78", "chunks": [], "tables": [], "figures": [], "boxes": []}),
        encoding="utf-8",
    )
    fig = {
        "figure_id": "V1_Ch34_F001",
        "chapter_id": "V1_Ch34",
        "label": "Figure 34.1",
        "is_flowchart": False,
        "caption": "CECT showing non-enhancing pancreatic necrosis.",
        "heading_path": ["The Pancreas", "Acute Pancreatitis"],
        "modalities": ["CT"],
        "images": [{"media_rel": "vol1/sample_pancreas.webp", "width": 400, "height": 300}],
    }
    (parsed_dir / "figures_manifest.json").write_text(json.dumps([fig]), encoding="utf-8")
    (parsed_dir / "tables_manifest.json").write_text(json.dumps([]), encoding="utf-8")
    (parsed_dir / "boxes_manifest.json").write_text(json.dumps([]), encoding="utf-8")

    verified_doc = {
        "packet_id": "V1_Ch34_P001",
        "chapter_id": "V1_Ch34",
        "topic_title": "Acute Pancreatitis",
        "writer_model": "claude-sonnet-5-5#xhigh",
        "gate2_model": "opencode-go/deepseek-v4.1-flash#max",
        "card": {
            "topic_title": "Acute Pancreatitis",
            "exam_tier": 1,
            "core_pattern": "Peripancreatic stranding and non-enhancing necrosis on CECT.",
            "modality_of_choice": "CECT at 48-72h",
            "key_imaging_findings": ["Peripancreatic stranding", "Non-enhancing pancreatic parenchyma"],
            "top_differentials": ["Pancreatic adenocarcinoma"],
            "cutoffs_and_staging": ["CECT best performed at 48-72h"],
            "pitfalls_and_contraindications": ["Do not scan before 48h for necrosis"],
            "next_best_step": "Delay CECT to 48-72h unless diagnosis uncertain.",
            "toacs_viva_script": "Examiner: When to do CT? Candidate: 48-72 hours.",
            "bullets_with_provenance": [
                {
                    "section": "cutoff_staging",
                    "bullet": "Optimal CECT timing is 48-72h.",
                    "source_chunk_ids": ["V1_Ch34_C0001"],
                    "supporting_quote": "CECT performed at 48-72h demonstrates pancreatic necrosis",
                }
            ],
            "flashcards": [
                {
                    "card_type": "cutoff",
                    "front": "Optimal CECT timing in acute pancreatitis?",
                    "back": "48-72 hours.",
                    "source_chunk_ids": ["V1_Ch34_C0001"],
                }
            ],
            "entities": {
                "diseases": ["Acute pancreatitis"],
                "signs": ["Non-enhancing parenchyma"],
                "modalities": ["CT"],
                "lexicons_staging": ["Revised Atlanta"],
            },
            "skipped_fluff_summary": "Skipped minor history.",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": [],
        "attached_boxes": [],
        "attached_figures": [fig],
    }
    (verified_dir / "V1_Ch34_P001.json").write_text(json.dumps(verified_doc), encoding="utf-8")

    kb_db = tmp_path / "sutton_kb.db"
    build_knowledge_base(
        parsed_dir=parsed_dir,
        verified_dir=verified_dir,
        packets_dir=tmp_path / "packets",
        flowcharts_dir=tmp_path / "flowcharts",
        output_db=kb_db,
        report_path=tmp_path / "report.json",
    )

    settings = AppSettings(
        kb_db_path=kb_db,
        users_db_path=tmp_path / "sutton_users.db",
        media_root=media_root,
        secret_key="test-secret-key-unit",
        cookie_secure=False,
        x_accel_enabled=False,
    )
    init_users_db(settings)
    ensure_admin_user(settings, email="admin@sutton.local", password="StrongPassword123!", full_name="Dr Admin")
    app = create_app(settings)
    return settings, TestClient(app)


def test_fsrs_exam_date_compression() -> None:
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    exam_far = (now.date() + timedelta(days=180)).isoformat()
    exam_near = (now.date() + timedelta(days=10)).isoformat()

    far = schedule_fsrs_review(
        rating=4, prev_state="review", prev_stability=40.0, prev_difficulty=4.0,
        reps=5, lapses=0, last_reviewed_at=(now - timedelta(days=35)).isoformat(),
        exam_date=exam_far, now=now,
    )
    near = schedule_fsrs_review(
        rating=4, prev_state="review", prev_stability=40.0, prev_difficulty=4.0,
        reps=5, lapses=0, last_reviewed_at=(now - timedelta(days=35)).isoformat(),
        exam_date=exam_near, now=now,
    )
    assert far.scheduled_days > 10
    assert near.scheduled_days <= 4


def test_fail_closed_privacy_and_one_time_invite_flow(tmp_path: Path) -> None:
    _, client = _seed_test_env(tmp_path)

    # Unauthenticated access blocked across API & media & noindex header present
    r_dash = client.get("/api/dashboard")
    assert r_dash.status_code == 401
    assert r_dash.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert client.get("/media/vol1/sample_pancreas.webp").status_code == 401
    assert client.get("/robots.txt").text.strip().endswith("Disallow: /")
    assert client.post("/api/auth/register", json={"email": "x@y.com"}).status_code in (404, 405)

    # Admin logs in & creates a single-use invite link
    r_login = client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"})
    assert r_login.status_code == 200
    inv = client.post("/api/admin/invites", json={"email_hint": "fellow@hospital.org", "note": "FCPS trainee"}).json()
    token = inv["token"]

    # Resident signs up using invite token in fresh client
    res_client = TestClient(client.app)
    assert res_client.get(f"/api/auth/invite/{token}").status_code == 200
    r_accept = res_client.post(
        "/api/auth/accept-invite",
        json={
            "token": token,
            "email": "fellow@hospital.org",
            "full_name": "Dr Ayesha",
            "password": "FellowPassword123!",
            "exam_date": (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat(),
        },
    )
    assert r_accept.status_code == 200
    assert r_accept.json()["user"]["role"] == "resident"
    assert r_accept.json()["user"]["days_to_exam"] == 30

    # Single-use guarantee: second attempt with same invite token MUST fail
    r_reuse = TestClient(client.app).post(
        "/api/auth/accept-invite",
        json={"token": token, "email": "other@hospital.org", "full_name": "Attacker", "password": "Password123!"},
    )
    assert r_reuse.status_code == 403
    assert res_client.post("/api/admin/invites", json={}).status_code == 403


def test_reader_sources_search_toacs_fsrs_and_private_media(tmp_path: Path) -> None:
    _, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200

    # Card + provenance source chunks
    card = client.get("/api/cards/V1_Ch34_P001").json()
    assert card["card"]["topic_title"] == "Acute Pancreatitis"
    assert card["figures"][0]["media_rel"] == "vol1/sample_pancreas.webp"
    src = client.get("/api/cards/V1_Ch34_P001/sources").json()
    assert src["chunks"][0]["chunk_id"] == "V1_Ch34_C0001"
    assert "48-72h" in src["chunks"][0]["paragraphs"][0]["text"]

    # Private media works when authenticated & blocks path traversal
    assert client.get("/media/vol1/sample_pancreas.webp").status_code == 200
    assert client.get("/media/..%2F..%2Fsutton_users.db").status_code in (403, 404)

    # Search handles hyphens cleanly (e.g. 48-72h)
    sr = client.get("/api/search", params={"q": "48-72h"}).json()
    assert sr["results"]["cards"][0]["card_id"] == "V1_Ch34_P001"

    # Blind TOACS masks topic_title and captions
    toacs = client.get("/api/toacs/next").json()
    assert toacs["card_id"] == "V1_Ch34_P001"
    assert "topic_title" not in toacs
    assert "caption" not in toacs["images"][0]
    # The viva asks the examinee to name the modality, so the blind payload must not hand it over.
    assert all(set(im) == {"figure_id", "media_rel"} for im in toacs["images"])
    assert client.post("/api/toacs/attempt", json={"card_id": "V1_Ch34_P001", "grade": "pass", "elapsed_sec": 75}).status_code == 200

    # FSRS due + review persists updated interval
    due = client.get("/api/fsrs/due").json()
    assert due["count"] == 1
    fc_id = due["items"][0]["flashcard_id"]
    rev = client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 3}).json()
    assert rev["scheduled_days"] >= 1
    assert client.get("/api/fsrs/due").json()["count"] == 0


def test_folders_highlights_notes_notebook_export_and_fsrs_promotion(tmp_path: Path) -> None:
    _, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200

    # Create resident user B to test strict per-user annotation isolation
    inv = client.post("/api/admin/invites", json={"email_hint": "other@sutton.local"}).json()
    client_b = TestClient(client.app)
    assert client_b.post(
        "/api/auth/accept-invite",
        json={"token": inv["token"], "email": "other@sutton.local", "full_name": "Dr B", "password": "Password123!"},
    ).status_code == 200

    # 1. Create custom folder
    folder = client.post("/api/folders", json={"name": "Hepatobiliary Viva", "color": "cyan"}).json()["folder"]
    assert folder["name"] == "Hepatobiliary Viva"
    folder_id = folder["folder_id"]

    # 2. Create highlight on card section + verify card reload persistence
    hl = client.post(
        "/api/cards/V1_Ch34_P001/highlights",
        json={
            "section_key": "core_pattern",
            "item_index": 0,
            "start_offset": 0,
            "end_offset": 23,
            "quote_text": "Peripancreatic stranding",
            "color": "cyan",
            "folder_id": folder_id,
            "custom_tag": "CT Sign",
            "note": "Key acute inflammation marker",
        },
    ).json()["highlight"]
    assert hl["folder_name"] == "Hepatobiliary Viva"

    # Create categorized note via sticky header note endpoint
    note = client.post(
        "/api/cards/V1_Ch34_P001/notes",
        json={"body": "Always ask for serum amylase & wait 48h before CECT.", "color": "rose", "folder_id": folder_id},
    ).json()["note"]
    assert note["color"] == "rose"

    # Revisit card -> annotations rehydrate cleanly for User A, NOT leaked to User B
    reloaded = client.get("/api/cards/V1_Ch34_P001").json()
    assert len(reloaded["highlights"]) == 1
    assert len(reloaded["notes"]) == 1
    assert len(reloaded["folders"]) == 1
    reloaded_b = client_b.get("/api/cards/V1_Ch34_P001").json()
    assert len(reloaded_b["highlights"]) == 0
    assert len(reloaded_b["notes"]) == 0
    assert client_b.delete(f"/api/highlights/{hl['highlight_id']}").status_code == 404

    # 3. Reclassify highlight + filter Notebook + export Markdown
    patched = client.patch(
        f"/api/highlights/{hl['highlight_id']}",
        json={"color": "rose", "custom_tag": "Exam Trap"},
    ).json()["highlight"]
    assert patched["color"] == "rose"

    nb = client.get("/api/notebook", params={"folder_id": folder_id, "color": "rose", "q": "stranding"}).json()
    assert len(nb["highlights"]) == 1
    assert nb["highlights"][0]["topic_title"] == "Acute Pancreatitis"
    md = client.get("/api/notebook/export", params={"folder_id": folder_id})
    assert md.status_code == 200
    assert "Peripancreatic stranding" in md.text
    assert "Hepatobiliary Viva" in md.text

    # 4. Promote highlight to custom FSRS flashcard & review it
    # First complete existing KB card so custom flashcard is the sole due item
    due0 = client.get("/api/fsrs/due").json()
    client.post("/api/fsrs/review", json={"flashcard_id": due0["items"][0]["flashcard_id"], "rating": 3})

    promoted = client.post(
        f"/api/highlights/{hl['highlight_id']}/to-flashcard",
        json={"front": "CT sign in early acute pancreatitis?", "back": "Peripancreatic stranding"},
    ).json()
    assert promoted["flashcard_id"].startswith("CUST_")
    due_custom = client.get("/api/fsrs/due").json()
    assert due_custom["count"] == 1
    assert due_custom["items"][0]["flashcard_id"] == promoted["flashcard_id"]
    rev_c = client.post("/api/fsrs/review", json={"flashcard_id": promoted["flashcard_id"], "rating": 3})
    assert rev_c.status_code == 200 and rev_c.json()["scheduled_days"] >= 1


def test_failproof_cross_volume_search_raw_fallback_sets_cram_toacs_and_dossier(tmp_path: Path) -> None:
    parsed_dir = tmp_path / "parsed"
    chapters_dir = parsed_dir / "chapters"
    chapters_dir.mkdir(parents=True)
    verified_dir = tmp_path / "verified"
    verified_dir.mkdir()
    packets_dir = tmp_path / "packets"
    packets_dir.mkdir()
    media_root = tmp_path / "media"
    (media_root / "vol2").mkdir(parents=True)
    (media_root / "vol2" / "ear_hrct.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")

    chapters_index = [
        {
            "chapter_id": "V1_Ch16",
            "volume": 1,
            "chapter_num": 16,
            "title": "Lung Tumors",
            "section_id": "Section B",
            "section_title": "Thorax",
            "tier": 1,
            "stats": {"prose_words": 600, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        },
        {
            "chapter_id": "V2_Ch81",
            "volume": 2,
            "chapter_num": 81,
            "title": "Pediatric Head and Neck",
            "section_id": "Section J",
            "section_title": "Head and Neck",
            "tier": 2,
            "stats": {"prose_words": 500, "table_count": 0, "figure_count": 1, "flowchart_count": 0, "box_count": 1},
        },
    ]
    (parsed_dir / "chapters_index.json").write_text(json.dumps(chapters_index), encoding="utf-8")

    (chapters_dir / "V1_Ch16.json").write_text(
        json.dumps(
            {
                "chapter_id": "V1_Ch16",
                "chunks": [
                    {
                        "chunk_id": "V1_Ch16_C0001",
                        "heading_path": ["Lung Tumors", "Lymphangitic Carcinomatosis"],
                        "word_count": 50,
                        "paragraphs": [{"text": "HRCT shows beaded septal thickening; pediatric mimics are absent. Haemorrhage is rare."}],
                    },
                    {
                        "chunk_id": "V1_Ch16_C0002",
                        "heading_path": ["Lung Tumors", "Hamartoma"],
                        "word_count": 30,
                        "paragraphs": [{"text": "Pediatric and peripancreatic mimics noted on routine CT without vascular defect."}],
                    },
                ],
                "tables": [],
                "figures": [],
                "boxes": [],
            }
        ),
        encoding="utf-8",
    )

    v2_box = {
        "box_id": "V2_Ch81_B001",
        "chapter_id": "V2_Ch81",
        "label": "Box 81.1",
        "title": "Temporal Bone HRCT Pearls",
        "heading_path": ["Pediatric Head and Neck", "Pediatric Skull Base"],
        "items": ["High-resolution CT evaluates cochlear aperture stenosis."],
    }
    v2_fig = {
        "figure_id": "V2_Ch81_F001",
        "chapter_id": "V2_Ch81",
        "label": "Figure 81.3",
        "is_flowchart": False,
        "caption": "Axial HRCT temporal bone showing facial canal erosion.",
        "heading_path": ["Pediatric Head and Neck", "Pediatric Skull Base"],
        "modalities": ["CT"],
        "images": [{"media_rel": "vol2/ear_hrct.webp", "width": 400, "height": 300}],
    }
    v2_chunk = {
        "chunk_id": "V2_Ch81_C0001",
        "heading_path": ["Pediatric Head and Neck", "Pediatric Skull Base"],
        "word_count": 40,
        "paragraphs": [{"text": "High-resolution CT temporal bone detects ossicular dysplasia and pulmonary embolism is unrelated."}],
    }
    (chapters_dir / "V2_Ch81.json").write_text(
        json.dumps(
            {
                "chapter_id": "V2_Ch81",
                "chunks": [v2_chunk],
                "tables": [],
                "figures": [v2_fig],
                "boxes": [v2_box],
            }
        ),
        encoding="utf-8",
    )
    (parsed_dir / "figures_manifest.json").write_text(json.dumps([v2_fig]), encoding="utf-8")
    (parsed_dir / "tables_manifest.json").write_text(json.dumps([]), encoding="utf-8")
    (parsed_dir / "boxes_manifest.json").write_text(json.dumps([v2_box]), encoding="utf-8")

    # Packets for both chapters; ONLY V1_Ch16_P001 & P002 are synthesized, V2_Ch81_P001 remains raw fallback
    (packets_dir / "V1_Ch16_packets.json").write_text(
        json.dumps(
            [
                {
                    "packet_id": "V1_Ch16_P001",
                    "chapter_id": "V1_Ch16",
                    "tier": 1,
                    "topic_title": "Lymphangitic Carcinomatosis",
                    "word_count": 50,
                    "chunk_ids": ["V1_Ch16_C0001"],
                    "attached_tables": [],
                    "attached_boxes": [],
                    "attached_figures": [],
                },
                {
                    "packet_id": "V1_Ch16_P002",
                    "chapter_id": "V1_Ch16",
                    "tier": 1,
                    "topic_title": "Pulmonary Hamartoma",
                    "word_count": 30,
                    "chunk_ids": ["V1_Ch16_C0002"],
                    "attached_tables": [],
                    "attached_boxes": [],
                    "attached_figures": [],
                },
            ]
        ),
        encoding="utf-8",
    )
    (packets_dir / "V2_Ch81_packets.json").write_text(
        json.dumps(
            [
                {
                    "packet_id": "V2_Ch81_P001",
                    "chapter_id": "V2_Ch81",
                    "tier": 2,
                    "topic_title": "Pediatric Skull Base",
                    "word_count": 40,
                    "chunk_ids": ["V2_Ch81_C0001"],
                    "attached_tables": [],
                    "attached_boxes": [v2_box],
                    "attached_figures": [v2_fig],
                }
            ]
        ),
        encoding="utf-8",
    )

    # Notice: V1_Ch16_P001 omits HRCT from summary fields and ONLY has HRCT in bullets_with_provenance
    c1 = {
        "packet_id": "V1_Ch16_P001",
        "chapter_id": "V1_Ch16",
        "topic_title": "Lymphangitic Carcinomatosis",
        "writer_model": "sonnet",
        "gate2_model": "deepseek",
        "card": {
            "topic_title": "Lymphangitic Carcinomatosis",
            "exam_tier": 1,
            "core_pattern": "Nodular interlobular septal thickening.",
            "modality_of_choice": "Thin-section chest CT",
            "key_imaging_findings": ["Beaded interlobular septa"],
            "top_differentials": ["Pulmonary edema"],
            "cutoffs_and_staging": ["Not specified in this section"],
            "pitfalls_and_contraindications": ["Hemorrhage is uncommon"],
            "next_best_step": "Correlate with primary malignancy.",
            "toacs_viva_script": "Examiner: Key finding? Candidate: Beaded septa.",
            "bullets_with_provenance": [
                {
                    "section": "modality",
                    "bullet": "HRCT demonstrates beaded septal thickening.",
                    "source_chunk_ids": ["V1_Ch16_C0001"],
                    "supporting_quote": "HRCT shows beaded septal thickening",
                }
            ],
            "flashcards": [
                {
                    "card_type": "sign",
                    "front": "Classic septal pattern in lymphangitic spread?",
                    "back": "Beaded interlobular septal thickening.",
                    "source_chunk_ids": ["V1_Ch16_C0001"],
                }
            ],
            "entities": {
                "diseases": ["Lymphangitic carcinomatosis"],
                "signs": ["Beaded septa"],
                "modalities": ["HRCT"],
                "lexicons_staging": [],
            },
            "skipped_fluff_summary": "None",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": [],
        "attached_boxes": [],
        "attached_figures": [],
    }
    c2 = {
        "packet_id": "V1_Ch16_P002",
        "chapter_id": "V1_Ch16",
        "topic_title": "Pulmonary Hamartoma",
        "writer_model": "sonnet",
        "gate2_model": "deepseek",
        "card": {
            "topic_title": "Pulmonary Hamartoma",
            "exam_tier": 1,
            "core_pattern": "Popcorn calcification and fat on routine CT.",
            "modality_of_choice": "Routine CT chest",
            "key_imaging_findings": ["Intralesional fat"],
            "top_differentials": ["Granuloma"],
            "cutoffs_and_staging": ["Not specified in this section"],
            "pitfalls_and_contraindications": ["Pediatric mimics exist"],
            "next_best_step": "Follow-up if benign features classic.",
            "toacs_viva_script": "Examiner: Diagnostic sign? Candidate: Fat and popcorn calcium.",
            "bullets_with_provenance": [
                {
                    "section": "finding",
                    "bullet": "Routine CT shows fat and calcification.",
                    "source_chunk_ids": ["V1_Ch16_C0002"],
                    "supporting_quote": "Pediatric and peripancreatic mimics noted",
                }
            ],
            "flashcards": [
                {
                    "card_type": "sign",
                    "front": "Pathognomonic hamartoma CT composition?",
                    "back": "Fat plus popcorn calcification.",
                    "source_chunk_ids": ["V1_Ch16_C0002"],
                }
            ],
            "entities": {
                "diseases": ["Pulmonary hamartoma"],
                "signs": ["Popcorn calcification"],
                "modalities": ["Routine CT"],
                "lexicons_staging": [],
            },
            "skipped_fluff_summary": "None",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": [],
        "attached_boxes": [],
        "attached_figures": [],
    }
    (verified_dir / "V1_Ch16_P001.json").write_text(json.dumps(c1), encoding="utf-8")
    (verified_dir / "V1_Ch16_P002.json").write_text(json.dumps(c2), encoding="utf-8")

    kb_db = tmp_path / "sutton_kb.db"
    build_knowledge_base(
        parsed_dir=parsed_dir,
        verified_dir=verified_dir,
        packets_dir=packets_dir,
        flowcharts_dir=tmp_path / "flowcharts",
        output_db=kb_db,
        report_path=tmp_path / "report.json",
    )

    settings = AppSettings(
        kb_db_path=kb_db,
        users_db_path=tmp_path / "sutton_users.db",
        media_root=media_root,
        secret_key="test-secret-key-unit",
        cookie_secure=False,
        x_accel_enabled=False,
    )
    init_users_db(settings)
    ensure_admin_user(settings, email="admin@sutton.local", password="StrongPassword123!", full_name="Dr Admin")
    client = TestClient(create_app(settings))
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200

    # 1. Alias search: HRCT matches BOTH provenance-only V1_Ch16_P001 AND uncarded V2_Ch81_P001 (which wrote High-resolution CT)
    sr_hrct = client.get("/api/search", params={"q": "HRCT", "sort": "book_order", "limit": 0}).json()
    assert sr_hrct["all_study_item_ids"] == ["V1_Ch16_P001", "V2_Ch81_P001"]
    assert sr_hrct["totals"]["boxes"] == 1
    assert sr_hrct["totals"]["figures"] == 1
    assert sr_hrct["results"]["figures"][0]["card_id"] == "V2_Ch81_P001"

    # UK/US variant search: haemorrhage finds Hemorrhage in V1_Ch16_P001
    sr_uk = client.get("/api/search", params={"q": "haemorrhage"}).json()
    assert "V1_Ch16_P001" in sr_uk["all_study_item_ids"]

    # Short ambiguous acronym guard: PE matches pulmonary embolism (V2_Ch81_P001), NOT pediatric/peripancreatic (V1_Ch16_P002)
    sr_pe = client.get("/api/search", params={"q": "PE"}).json()
    assert "V2_Ch81_P001" in sr_pe["all_study_item_ids"]
    assert "V1_Ch16_P002" not in sr_pe["all_study_item_ids"]

    # 2. Uncarded Verbatim Source Packet works in chapters, reader, sources, highlights & bookmarks
    ch81 = client.get("/api/chapters/V2_Ch81").json()
    assert len(ch81["cards"]) == 1
    assert ch81["cards"][0]["is_raw_fallback"] is True
    raw_detail = client.get("/api/cards/V2_Ch81_P001").json()
    assert raw_detail["is_raw_fallback"] is True
    assert len(raw_detail["raw_chunks"]) == 1
    assert len(raw_detail["boxes"]) == 1
    assert client.get("/api/cards/V2_Ch81_P001/sources").status_code == 200
    hl_raw = client.post(
        "/api/cards/V2_Ch81_P001/highlights",
        json={"section_key": "raw_chunk", "quote_text": "High-resolution CT temporal bone", "color": "cyan"},
    )
    assert hl_raw.status_code == 200
    assert client.post("/api/cards/V2_Ch81_P001/progress", json={"bookmarked": True}).status_code == 200
    bms = client.get("/api/bookmarks").json()
    assert bms["count"] == 1 and bms["bookmarks"][0]["card_id"] == "V2_Ch81_P001"

    # 3. Correlator modality search finds unified high-resolution ct when searching HRCT
    corr = client.get("/api/correlator", params={"cross_volume_only": False, "category": "modality", "q": "HRCT"}).json()
    assert any(e["canonical_key"] == "high-resolution ct" for e in corr["entities"])

    # 4. Study Sets + Topic FSRS Due & Non-Destructive Cram Mode
    ss = client.post(
        "/api/study-sets",
        json={"name": "HRCT Master", "query": "HRCT", "item_ids": sr_hrct["all_study_item_ids"]},
    ).json()["study_set"]
    assert ss["item_count"] == 2
    sid = ss["study_set_id"]

    # FSRS due filtered by q="HRCT" finds V1_Ch16_P001 flashcard even though flashcard text didn't say "HRCT"
    fsrs_hrct = client.get("/api/fsrs/due", params={"q": "HRCT"}).json()
    assert fsrs_hrct["count"] == 1
    assert fsrs_hrct["items"][0]["card_id"] == "V1_Ch16_P001"
    # Review it in real FSRS -> Due queue becomes 0, while Cram mode STILL returns all matching flashcards
    fc_id = fsrs_hrct["items"][0]["flashcard_id"]
    assert client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 3}).status_code == 200
    assert client.get("/api/fsrs/due", params={"q": "HRCT"}).json()["count"] == 0
    cram = client.get("/api/fsrs/cram", params={"study_set_id": sid}).json()
    assert cram["count"] == 1 and cram["cram_mode"] is True

    # 5. Non-repeating TOACS coverage & Topic Dossier export
    t1 = client.get("/api/toacs/next", params={"q": "HRCT"}).json()
    assert t1["card_id"] == "V1_Ch16_P001"
    assert t1["pool_total"] == 1 and t1["covered_count"] == 1
    dossier = client.get("/api/topic-dossier/export", params={"study_set_id": sid})
    assert dossier.status_code == 200
    assert "Lymphangitic Carcinomatosis" in dossier.text
    assert "Pediatric Skull Base" in dossier.text


def test_fsrs_rating_buttons_do_what_their_labels_say() -> None:
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    # A brand-new card: Again 10m / Hard 1d / Good 3d / Easy 6d, exactly what the buttons show.
    def first(rating: int):
        return schedule_fsrs_review(
            rating=rating, prev_state="new", prev_stability=0.0, prev_difficulty=5.0,
            reps=0, lapses=0, last_reviewed_at=None, now=now,
        )

    again, hard, good, easy = (first(r) for r in (1, 2, 3, 4))
    # (Again on a never-learned card is the first lesson, not a lapse; a lapse is forgetting a learned card.)
    assert again.state == "learning" and again.lapses == 0 and again.scheduled_days == 0
    assert datetime.fromisoformat(again.due_at) - now == timedelta(minutes=10)
    for upd, days in ((hard, 1), (good, 3), (easy, 6)):
        assert upd.state == "review" and upd.lapses == 0
        assert upd.scheduled_days == days
        assert datetime.fromisoformat(upd.due_at) - now == timedelta(days=days)

    # A card already in review: Again drops memory strength and is a lapse; Hard < Good < Easy in strength and interval.
    seen = dict(
        prev_state="review", prev_stability=10.0, prev_difficulty=5.0, reps=4, lapses=0,
        last_reviewed_at=(now - timedelta(days=10)).isoformat(), now=now,
    )
    a, h, g, e = (schedule_fsrs_review(rating=r, **seen) for r in (1, 2, 3, 4))
    assert a.state == "relearning" and a.lapses == 1 and a.reps == 5
    assert datetime.fromisoformat(a.due_at) - now == timedelta(minutes=10)
    assert (h.state, g.state, e.state) == ("review", "review", "review")
    assert (h.lapses, g.lapses, e.lapses) == (0, 0, 0)
    assert a.stability < h.stability < g.stability < e.stability
    assert 1 <= h.scheduled_days < g.scheduled_days < e.scheduled_days

    # Only 1-4 are FSRS ratings: "Never" is not a rating and cannot reach the scheduler.
    with pytest.raises(ValueError):
        schedule_fsrs_review(rating=5, **seen)


def test_fsrs_button_previews_match_recorded_reviews_and_again_returns_after_ten_minutes(tmp_path: Path) -> None:
    settings, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    fc_id = client.get("/api/fsrs/cram").json()["items"][0]["flashcard_id"]

    # The interval printed on each button is the interval the review then records (new card, then reviewed card).
    for rating, name in ((3, "good"), (2, "hard"), (4, "easy"), (1, "again")):
        item = client.get("/api/fsrs/cram").json()["items"][0]
        rev = client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": rating}).json()
        assert rev["scheduled_days"] == item["interval_previews"][name], name
        assert rev["state"] == ("relearning" if rating == 1 else "review")

    # After Again the card is not due right now (10 minutes), then comes back in the Due queue.
    rev = client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 1}).json()
    wait = datetime.fromisoformat(rev["due_at"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=9) < wait <= timedelta(minutes=10)
    assert client.get("/api/fsrs/due").json()["count"] == 0
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute(
            "UPDATE fsrs_states SET due_at = ? WHERE flashcard_id = ?",
            ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), fc_id),
        )
    assert [i["flashcard_id"] for i in client.get("/api/fsrs/due").json()["items"]] == [fc_id]

    # A good review takes the card out of the Due queue; 0 and 5 are not ratings.
    assert client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 3}).status_code == 200
    assert client.get("/api/fsrs/due").json()["count"] == 0
    assert client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 5}).status_code == 422
    assert client.post("/api/fsrs/review", json={"flashcard_id": fc_id, "rating": 0}).status_code == 422


def test_fsrs_save_for_later_and_never(tmp_path: Path) -> None:
    settings, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    inv = client.post("/api/admin/invites", json={"email_hint": "other@sutton.local"}).json()
    client_b = TestClient(client.app)
    assert client_b.post(
        "/api/auth/accept-invite",
        json={"token": inv["token"], "email": "other@sutton.local", "full_name": "Dr B", "password": "Password123!"},
    ).status_code == 200

    # A second flashcard (the user's own, promoted from a highlight) so there are two to tell apart.
    hl = client.post(
        "/api/cards/V1_Ch34_P001/highlights",
        json={"section_key": "core_pattern", "item_index": 0, "start_offset": 0, "end_offset": 23,
              "quote_text": "Peripancreatic stranding", "color": "cyan"},
    ).json()["highlight"]
    cust = client.post(
        f"/api/highlights/{hl['highlight_id']}/to-flashcard",
        json={"front": "CT sign in early acute pancreatitis?", "back": "Peripancreatic stranding"},
    ).json()["flashcard_id"]
    due = client.get("/api/fsrs/due").json()
    assert due["count"] == 2
    bank = next(i["flashcard_id"] for i in due["items"] if i["flashcard_id"] != cust)
    assert all(i["saved"] is False for i in due["items"])
    previews_before = {i["flashcard_id"]: i["interval_previews"] for i in due["items"]}

    def ids(path: str, **params: object) -> set[str]:
        return {i["flashcard_id"] for i in client.get(path, params=params).json()["items"]}

    # --- Save for later: a flag that narrows a deck and changes nothing else.
    assert client.post("/api/fsrs/flag", json={"flashcard_id": bank, "saved": True}).json() == {
        "flashcard_id": bank, "saved": True, "hidden": False,
    }
    after = client.get("/api/fsrs/due").json()
    assert {i["flashcard_id"]: i["saved"] for i in after["items"]} == {bank: True, cust: False}
    assert {i["flashcard_id"]: i["interval_previews"] for i in after["items"]} == previews_before
    assert ids("/api/fsrs/due", saved_only="true") == {bank}
    assert ids("/api/fsrs/cram", saved_only="true") == {bank}
    with sqlite3.connect(settings.users_db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_states").fetchone()[0] == 0
    assert client.post("/api/fsrs/flag", json={"flashcard_id": bank, "saved": False}).json()["saved"] is False
    assert ids("/api/fsrs/due", saved_only="true") == set()

    # --- Never: gone from Due and from Cram, listed for restoring, schedule untouched, restorable.
    assert client.post("/api/fsrs/flag", json={"flashcard_id": cust, "hidden": True}).json()["hidden"] is True
    assert ids("/api/fsrs/due") == {bank}
    assert ids("/api/fsrs/cram") == {bank}
    hidden = client.get("/api/fsrs/hidden").json()
    assert hidden["count"] == 1
    assert hidden["items"][0]["flashcard_id"] == cust
    assert hidden["items"][0]["front"] == "CT sign in early acute pancreatitis?"
    assert hidden["items"][0]["topic_title"] == "Acute Pancreatitis"
    with sqlite3.connect(settings.users_db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_states").fetchone()[0] == 0

    # Another user keeps seeing the card; nobody can flag a flashcard that is not theirs.
    assert {i["flashcard_id"] for i in client_b.get("/api/fsrs/due").json()["items"]} == {bank}
    assert client_b.get("/api/fsrs/hidden").json()["count"] == 0
    assert client_b.post("/api/fsrs/flag", json={"flashcard_id": cust, "hidden": True}).status_code == 404
    assert client_b.post("/api/fsrs/flag", json={"flashcard_id": bank, "hidden": True}).status_code == 200
    assert ids("/api/fsrs/due") == {bank}
    assert client_b.post("/api/fsrs/flag", json={"flashcard_id": bank, "hidden": False}).status_code == 200

    # A hidden flashcard that was already reviewed no longer counts as due on the dashboard.
    assert client.post("/api/fsrs/review", json={"flashcard_id": bank, "rating": 1}).status_code == 200
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE fsrs_states SET due_at = ? WHERE flashcard_id = ?", ("2000-01-01T00:00:00+00:00", bank))
    def dashboard_due() -> int:
        return client.get("/api/dashboard").json()["user_progress"]["fsrs_due_count"]
    assert dashboard_due() == 1
    assert client.post("/api/fsrs/flag", json={"flashcard_id": bank, "saved": True, "hidden": True}).status_code == 200
    assert dashboard_due() == 0
    assert ids("/api/fsrs/due", saved_only="true") == set()  # saved but hidden: still out of every deck

    # Restore: back in the decks with its schedule and its saved flag intact.
    for fid in (bank, cust):
        assert client.post("/api/fsrs/flag", json={"flashcard_id": fid, "hidden": False}).json()["hidden"] is False
    assert client.get("/api/fsrs/hidden").json()["count"] == 0
    assert dashboard_due() == 1
    assert ids("/api/fsrs/due") == {bank, cust}
    assert ids("/api/fsrs/cram", saved_only="true") == {bank}

    # Bad requests.
    assert client.post("/api/fsrs/flag", json={"flashcard_id": "NOPE_F999", "hidden": True}).status_code == 404
    assert client.post("/api/fsrs/flag", json={"flashcard_id": bank}).status_code == 422
    assert TestClient(client.app).post("/api/fsrs/flag", json={"flashcard_id": bank, "hidden": True}).status_code == 401


def test_input_validation_and_admin_guards(tmp_path: Path) -> None:
    """Bad input is refused with a 4xx (never a 500), and the admin cannot lock the app out of its own admin role."""
    _, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    admin_id = client.get("/api/auth/me").json()["user"]["user_id"]

    # Ids past SQLite's 64-bit range cannot match anything: 422, not a crash.
    huge = "-999999999999999999999"
    for path in ("/api/notebook", "/api/notebook/export", "/api/fsrs/due", "/api/fsrs/cram"):
        assert client.get(path, params={"folder_id": huge}).status_code in (404, 422), path
    assert client.get("/api/fsrs/due", params={"study_set_id": huge}).status_code in (404, 422)
    assert client.get("/api/topic-dossier/export", params={"study_set_id": huge}).status_code in (404, 422)
    assert client.post("/api/toacs/next", json={"folder_id": 10**30}).status_code in (404, 422)

    # Progress and TOACS attempts only exist for real cards.
    assert client.post("/api/cards/NO_SUCH_CARD/progress", json={"mastered": True}).status_code == 404
    assert client.post("/api/toacs/attempt", json={"card_id": "NO_SUCH_CARD", "grade": "pass", "elapsed_sec": 5}).status_code == 404
    assert client.post("/api/cards/V1_Ch34_P001/progress", json={"personal_note": "x" * 4001}).status_code == 422
    assert client.post("/api/cards/V1_Ch34_P001/progress", json={"personal_note": "x" * 4000}).status_code == 200

    # A highlight cannot end before it starts.
    bad_hl = {"section_key": "core_pattern", "start_offset": 30, "end_offset": 10, "quote_text": "Peripancreatic"}
    assert client.post("/api/cards/V1_Ch34_P001/highlights", json=bad_hl).status_code == 422

    # Exam date must be a real date; blank clears it.
    assert client.patch("/api/auth/profile", json={"exam_date": "next spring"}).status_code == 422
    assert client.patch("/api/auth/profile", json={"exam_date": "2026-02-31"}).status_code == 422
    assert client.patch("/api/auth/profile", json={"exam_date": "2099-05-17"}).json()["user"]["exam_date"] == "2099-05-17"
    assert client.patch("/api/auth/profile", json={"exam_date": ""}).json()["user"]["exam_date"] is None
    assert client.patch("/api/auth/profile", json={"full_name": "   "}).status_code == 422
    assert client.patch("/api/auth/profile", json={"daily_goal": 4}).status_code == 422
    assert client.patch("/api/auth/profile", json={"daily_goal": 40}).json()["user"]["daily_goal"] == 40

    # Invites: only real roles; a bad role is a 422, not a 500.
    assert client.post("/api/admin/invites", json={"role": "superuser"}).status_code == 422
    inv = client.post("/api/admin/invites", json={"email_hint": "dr.c@hospital.org", "role": "resident"}).json()
    signup = TestClient(client.app)
    for body in (
        {"email": "not-an-email", "exam_date": None},
        {"email": "dr.c@hospital.org", "exam_date": "31/12/2099"},
    ):
        r = signup.post(
            "/api/auth/accept-invite",
            json={"token": inv["token"], "full_name": "Dr C", "password": "Password123!", **body},
        )
        assert r.status_code in (400, 422), body
    # none of the failed attempts used up the invite
    ok = signup.post(
        "/api/auth/accept-invite",
        json={"token": inv["token"], "email": "dr.c@hospital.org", "full_name": "Dr C", "password": "Password123!",
              "exam_date": "2099-12-31"},
    )
    assert ok.status_code == 200 and ok.json()["user"]["exam_date"] == "2099-12-31"
    resident_id = ok.json()["user"]["user_id"]

    # Admin user management.
    assert client.patch(f"/api/admin/users/{resident_id}", json={"role": "superuser"}).status_code == 422
    assert client.patch("/api/admin/users/987654", json={"is_active": False}).status_code == 404
    assert client.patch(f"/api/admin/users/{admin_id}", json={"role": "resident"}).status_code == 400
    assert client.patch(f"/api/admin/users/{admin_id}", json={"is_active": False}).status_code == 400
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin"
    promoted = client.patch(f"/api/admin/users/{resident_id}", json={"role": "admin"}).json()["user"]
    assert promoted["role"] == "admin"
    assert client.patch(f"/api/admin/users/{resident_id}", json={"role": "resident"}).json()["user"]["role"] == "resident"
    # Deactivating signs that user out everywhere and blocks log-in until reactivated.
    assert signup.get("/api/auth/me").status_code == 200
    assert client.patch(f"/api/admin/users/{resident_id}", json={"is_active": False}).json()["user"]["is_active"] is False
    assert signup.get("/api/auth/me").status_code == 401
    assert TestClient(client.app).post(
        "/api/auth/login", json={"email": "dr.c@hospital.org", "password": "Password123!"}
    ).status_code == 401
    assert client.patch(f"/api/admin/users/{resident_id}", json={"is_active": True}).json()["user"]["is_active"] is True
    assert TestClient(client.app).post(
        "/api/auth/login", json={"email": "dr.c@hospital.org", "password": "Password123!"}
    ).status_code == 200


def test_login_throttle_password_change_and_session_purge(tmp_path: Path) -> None:
    settings, client = _seed_test_env(tmp_path)
    good = {"email": "admin@sutton.local", "password": "StrongPassword123!"}
    bad = {"email": "admin@sutton.local", "password": "wrong-password"}

    # Five wrong passwords lock the email for a while, even for the right password; other emails are unaffected.
    for _ in range(5):
        assert TestClient(client.app).post("/api/auth/login", json=bad).status_code == 401
    locked = TestClient(client.app).post("/api/auth/login", json=good)
    assert locked.status_code == 429 and "Too many failed attempts" in locked.json()["detail"]
    assert 1 <= int(locked.headers["Retry-After"]) <= 15 * 60
    assert TestClient(client.app).post("/api/auth/login", json={"email": "nobody@sutton.local", "password": "x" * 8}).status_code == 401
    # Unknown emails are throttled the same way, so the response never says whether an account exists.
    for _ in range(5):
        TestClient(client.app).post("/api/auth/login", json={"email": "ghost@sutton.local", "password": "nope-nope"})
    assert TestClient(client.app).post("/api/auth/login", json={"email": "ghost@sutton.local", "password": "nope-nope"}).status_code == 429

    # Failures older than the window stop counting.
    old = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE login_failures SET failed_at = ?", (old,))
    assert client.post("/api/auth/login", json=good).status_code == 200
    # A successful sign-in wipes the count: four failures, a success, four more failures are still not a lock-out.
    for _ in range(4):
        TestClient(client.app).post("/api/auth/login", json=bad)
    assert TestClient(client.app).post("/api/auth/login", json=good).status_code == 200
    for _ in range(4):
        TestClient(client.app).post("/api/auth/login", json=bad)
    assert TestClient(client.app).post("/api/auth/login", json=good).status_code == 200

    # Expired sessions are removed at sign-in and by the start-up purge.
    with sqlite3.connect(settings.users_db_path) as conn:
        uid = conn.execute("SELECT user_id FROM users LIMIT 1").fetchone()[0]
        conn.executemany(
            "INSERT INTO user_sessions (session_hash, user_id, expires_at) VALUES (?, ?, ?)",
            [("dead1", uid, "2020-01-01T00:00:00+00:00"), ("dead2", uid, "2020-01-02T00:00:00+00:00")],
        )
    assert purge_expired_sessions(settings) == 2
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("INSERT INTO user_sessions (session_hash, user_id, expires_at) VALUES ('dead3', ?, '2020-01-03T00:00:00+00:00')", (uid,))
    assert TestClient(client.app).post("/api/auth/login", json=good).status_code == 200
    with sqlite3.connect(settings.users_db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_sessions WHERE session_hash LIKE 'dead%'").fetchone()[0] == 0

    # --- Change password.
    this = TestClient(client.app)
    other = TestClient(client.app)
    assert this.post("/api/auth/login", json=good).status_code == 200
    assert other.post("/api/auth/login", json=good).status_code == 200
    url = "/api/auth/change-password"
    assert TestClient(client.app).post(url, json={"current_password": "a", "new_password": "NewPassword456!"}).status_code == 401
    assert this.post(url, json={"current_password": "StrongPassword123!", "new_password": "short"}).status_code == 422
    assert this.post(url, json={"current_password": "StrongPassword123!", "new_password": "StrongPassword123!"}).status_code == 400
    wrong = this.post(url, json={"current_password": "not-my-password", "new_password": "NewPassword456!"})
    assert wrong.status_code == 400 and "incorrect" in wrong.json()["detail"]
    assert this.get("/api/auth/me").status_code == 200  # a wrong current password is not "signed out"
    assert this.post(url, json={"current_password": "StrongPassword123!", "new_password": "NewPassword456!"}).json() == {"ok": True}
    assert this.get("/api/auth/me").status_code == 200  # this device stays signed in
    assert other.get("/api/auth/me").status_code == 401  # every other one is signed out
    assert TestClient(client.app).post("/api/auth/login", json=good).status_code == 401
    assert TestClient(client.app).post(
        "/api/auth/login", json={"email": "admin@sutton.local", "password": "NewPassword456!"}
    ).status_code == 200

    # Guessing the current password from an open session is throttled like sign-in.
    for _ in range(5):
        this.post(url, json={"current_password": "guess-guess", "new_password": "AnotherOne789!"})
    blocked = this.post(url, json={"current_password": "NewPassword456!", "new_password": "AnotherOne789!"})
    assert blocked.status_code == 429


def test_local_day_bounds_follow_the_readers_clock() -> None:
    # 21:00 UTC is already 02:00 the next day in Pakistan (UTC+5, JavaScript offset -300).
    now = datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc)
    assert local_day_bounds(now, 0) == (datetime(2026, 12, 4, tzinfo=timezone.utc), datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert local_day_bounds(now, -300) == (
        datetime(2026, 12, 4, 19, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 5, 19, 0, tzinfo=timezone.utc),
    )
    # 03:00 UTC is still the evening before in New York (UTC-5, offset +300).
    early = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
    assert local_day_bounds(early, 300) == (
        datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc),
    )


def test_dashboard_counts_new_cards_and_todays_reviews(tmp_path: Path) -> None:
    settings, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    base = client.get("/api/dashboard").json()
    total = base["kb"]["total_flashcards"]
    assert total >= 1
    assert base["user_progress"]["fsrs_new_count"] == total and base["user_progress"]["fsrs_due_count"] == 0

    fc = client.get("/api/fsrs/due").json()["items"][0]["flashcard_id"]
    assert client.post("/api/fsrs/review", json={"flashcard_id": fc, "rating": 3}).status_code == 200
    after = client.get("/api/dashboard").json()["user_progress"]
    assert after["fsrs_new_count"] == total - 1 and after["reviewed_today"] == 1
    # A review "now" is today for a reader anywhere on Earth; one from 30 hours ago is today for nobody.
    for offset in (-840, -300, 0, 300, 840):
        assert client.get("/api/dashboard", params={"tz_offset": offset}).json()["user_progress"]["reviewed_today"] == 1
    long_ago = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
    with sqlite3.connect(settings.users_db_path) as conn:
        conn.execute("UPDATE fsrs_states SET last_reviewed_at = ?", (long_ago,))
    for offset in (-840, 0, 840):
        assert client.get("/api/dashboard", params={"tz_offset": offset}).json()["user_progress"]["reviewed_today"] == 0
    assert client.get("/api/dashboard", params={"tz_offset": 5000}).status_code == 422

    # A card hidden with "Never" is neither due nor new.
    assert client.post("/api/fsrs/flag", json={"flashcard_id": fc, "hidden": True}).status_code == 200
    assert client.get("/api/dashboard").json()["user_progress"]["fsrs_new_count"] == total - 1


def test_toacs_case_does_not_reveal_the_modality_and_dedup_toggle_reports_what_it_hides(tmp_path: Path) -> None:
    settings, client = _seed_test_env(tmp_path)
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    case = client.get("/api/toacs/next").json()
    assert case["images"] and all("modalities" not in im for im in case["images"])
    # Chapters other than Ch 91-92 have nothing for the toggle to hide.
    ch = client.get("/api/chapters/V1_Ch34").json()
    assert ch["dedup_redundant_total"] == 0 and ch["dedup_hidden"] == 0

    # In an emergency chapter that does hold a repeated overview, the toggle hides exactly that card and says so.
    with sqlite3.connect(settings.kb_db_path) as kb:
        kb.execute("INSERT INTO chapters (chapter_id, volume, chapter_num, title, tier) VALUES ('V2_Ch91', 2, 91, 'Acute Chest', 1)")
        cols = [r[1] for r in kb.execute("PRAGMA table_info(cards)")]
        for n, role in ((1, "unique"), (2, "redundant_overview")):
            row = dict(zip(cols, kb.execute("SELECT * FROM cards WHERE card_id = 'V1_Ch34_P001'").fetchone()))
            row.update(card_id=f"V2_Ch91_P00{n}", chapter_id="V2_Ch91", volume=2, card_order=n, dedup_role=role)
            kb.execute(f"INSERT INTO cards ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", [row[c] for c in cols])
    shown = client.get("/api/chapters/V2_Ch91", params={"dedup": "false"}).json()
    hidden = client.get("/api/chapters/V2_Ch91", params={"dedup": "true"}).json()
    assert [c["card_id"] for c in shown["cards"]] == ["V2_Ch91_P001", "V2_Ch91_P002"]
    assert [c["card_id"] for c in hidden["cards"]] == ["V2_Ch91_P001"]
    assert (shown["dedup_redundant_total"], shown["dedup_hidden"]) == (1, 0)
    assert (hidden["dedup_redundant_total"], hidden["dedup_hidden"]) == (1, 1)
