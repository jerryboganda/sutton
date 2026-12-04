"""Integration & unit tests for Sutton FCPS private backend API, auth, FSRS, TOACS, and private media."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from backend.auth import ensure_admin_user
from backend.db import AppSettings, init_users_db
from backend.fsrs import schedule_fsrs_review
from backend.main import create_app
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
