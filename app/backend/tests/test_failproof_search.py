"""Regression tests for the cross-volume search core: nothing truncated, nothing silently missed, no acronym floods."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from backend.auth import ensure_admin_user
from backend.db import AppSettings, init_users_db
from backend.main import create_app
from backend.search_plan import build_search_plan
from pipeline.build_knowledge_base import build_knowledge_base

BULK = 520


def _card(packet_id: str, chapter_id: str, title: str, chunk_id: str, figures: list[dict[str, Any]], modalities: list[str]) -> dict[str, Any]:
    return {
        "packet_id": packet_id,
        "chapter_id": chapter_id,
        "topic_title": title,
        "writer_model": "writer",
        "gate2_model": "auditor",
        "card": {
            "topic_title": title,
            "exam_tier": 1,
            "core_pattern": f"{title} core pattern.",
            "modality_of_choice": "Radiograph",
            "key_imaging_findings": ["Finding one"],
            "top_differentials": ["Differential one"],
            "cutoffs_and_staging": ["Cutoff one"],
            "pitfalls_and_contraindications": ["Pitfall one"],
            "next_best_step": "Next step.",
            "toacs_viva_script": "Examiner: describe. Candidate: answer.",
            "bullets_with_provenance": [
                {"section": "finding", "bullet": "Finding one", "source_chunk_ids": [chunk_id], "supporting_quote": "quote"}
            ],
            "flashcards": [{"card_type": "sign", "front": f"{title}?", "back": "Answer.", "source_chunk_ids": [chunk_id]}],
            "entities": {"diseases": [title], "signs": [], "modalities": modalities, "lexicons_staging": []},
            "skipped_fluff_summary": "None",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": [],
        "attached_boxes": [],
        "attached_figures": figures,
    }


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    tmp = tmp_path_factory.mktemp("failproof")
    parsed = tmp / "parsed"
    chapters_dir = parsed / "chapters"
    chapters_dir.mkdir(parents=True)
    verified = tmp / "verified"
    verified.mkdir()
    packets_dir = tmp / "packets"
    packets_dir.mkdir()
    media = tmp / "media"
    (media / "vol1").mkdir(parents=True)
    (media / "vol1" / "heart.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")

    def chapter(cid: str, vol: int, num: int, title: str, tier: int) -> dict[str, Any]:
        return {
            "chapter_id": cid, "volume": vol, "chapter_num": num, "title": title, "section_id": "S", "section_title": "Section",
            "tier": tier, "stats": {"prose_words": 100, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        }

    index = [
        chapter("V1_Ch19", 1, 19, "Pleura", 2),
        chapter("V1_Ch20", 1, 20, "Normal Heart", 1),
        chapter("V1_Ch21", 1, 21, "Pulmonary Circulation", 1),
        chapter("V1_Ch35", 1, 35, "Gallbladder and Biliary Tree", 2),
        chapter("V1_Ch44", 1, 44, "Female Pelvis", 1),
        chapter("V2_Ch59", 2, 59, "Arthritis", 1),
    ]
    (parsed / "chapters_index.json").write_text(json.dumps(index), encoding="utf-8")

    heart_fig = {
        "figure_id": "V1_Ch20_F001", "chapter_id": "V1_Ch20", "label": "Figure 20.1", "is_flowchart": False,
        "caption": "Frontal radiograph showing the cardiac silhouette.", "heading_path": ["Normal Heart", "Anatomy"],
        "modalities": ["Radiograph"], "images": [{"media_rel": "vol1/heart.webp", "width": 10, "height": 10}],
    }
    raw_table = {
        "table_id": "V1_Ch35_T001", "chapter_id": "V1_Ch35", "caption": "Causes of gallbladder wall thickening",
        "heading_path": ["Gallbladder and Biliary Tree", "Cholecystitis"],
        "headers": [[{"text": "Cause", "images": []}]], "rows": [[{"text": "Hepatitis", "images": []}]], "raw_word_count": 5,
    }

    def chunk(cid: str, heading: list[str], text: str) -> dict[str, Any]:
        return {"chunk_id": cid, "heading_path": heading, "word_count": len(text.split()), "paragraphs": [{"text": text}]}

    texts = {
        "V1_Ch19": [chunk(f"V1_Ch19_C{i:04d}", ["Pleura", f"Topic {i}"], f"Case {i}: a small pneumothorax was present.") for i in range(1, BULK + 1)],
        "V1_Ch20": [
            chunk("V1_Ch20_C0001", ["Normal Heart", "Chambers"], "The right atrium (RA) receives systemic venous return. RA enlargement widens the right heart border."),
            chunk("V1_Ch20_C0002", ["Normal Heart", "Valves"], "The mitral valve lies posteriorly. A lumen apposing metallic stent (LAMS) is unrelated to the heart."),
        ],
        "V1_Ch21": [
            chunk("V1_Ch21_C0001", ["Circulation", "Emboli"], "Acute pulmonary embolism causes right heart strain."),
            chunk("V1_Ch21_C0002", ["Circulation", "Angiography"], "Pulmonary arterial filling defects indicate embolism."),
            chunk(
                "V1_Ch21_C0003", ["Circulation", "Radiograph"],
                "Pulmonary oligaemia is a subtle sign on the radiograph and it is easily overlooked by the unwary reader of films; embolism was not present.",
            ),
        ],
        "V1_Ch35": [
            chunk("V1_Ch35_C0001", ["Gallbladder and Biliary Tree", "Cholecystitis"], "The gallbladder wall is thickened in acute cholecystitis. Non-contrast CT is rarely needed."),
            chunk("V1_Ch35_C0002", ["Gallbladder and Biliary Tree", "Stones"], "A contracted gall bladder may hide calculi, as may an infarcted wall."),
            chunk("V1_Ch35_C0003", ["Gallbladder and Biliary Tree", "Porcelain"], "The porcelain gall bladder shows mural calcification on non-contrast CT."),
        ],
        "V1_Ch44": [
            chunk("V1_Ch44_C0001", ["Female Pelvis", "Staging"], "Cervical cancer is staged with the FIGO system."),
            chunk("V1_Ch44_C0002", ["Female Pelvis", "Spread"], "Carcinoma of the cervix spreads to the parametrium."),
            chunk("V1_Ch44_C0003", ["Female Pelvis", "Nodes"], "Cervical lymph nodes are enlarged in thyroid carcinoma."),
            chunk("V1_Ch44_C0004", ["Female Pelvis", "Histology"], "Adenocarcinoma of the uterine cervix is less common."),
            chunk("V1_Ch44_C0005", ["Female Pelvis", "Radiography"], "A plain x-ray of the pelvis is rarely useful."),
            chunk("V1_Ch44_C0006", ["Female Pelvis", "Sonography"], "Ultrasound shows a bulky uterus."),
            chunk("V1_Ch44_C0007", ["Female Pelvis", "Face"], "Cleft lip deformity affects the upper lip; lymphocytic interstitial pneumonia (LIP) is unrelated."),
            chunk("V1_Ch44_C0008", ["Female Pelvis", "Bone"], "Osteosarcoma arises in the metaphysis."),
            chunk("V1_Ch44_C0009", ["Female Pelvis", "Urinary"], "Renal calculi are radiopaque."),
            chunk("V1_Ch44_C0010", ["Female Pelvis", "Contrast"], "The eGFR must be checked before contrast is given."),
            chunk("V1_Ch44_C0011", ["Female Pelvis", "Genes"], "EGFR mutations are common in lung tumours."),
            chunk("V1_Ch44_C0012", ["Female Pelvis", "Fibroids"], "Uterine artery embolization treats fibroids."),
            chunk("V1_Ch44_C0013", ["Female Pelvis", "Sepsis"], "Septic emboli lodge in the lungs."),
        ],
        "V2_Ch59": [
            chunk("V2_Ch59_C0001", ["Arthritis", "Rheumatoid"], "Rheumatoid arthritis (RA) causes symmetric erosions. RA also causes periarticular osteopenia."),
            chunk("V2_Ch59_C0002", ["Arthritis", "Spondyloarthropathy"], "Ankylosing spondylitis produces syndesmophytes as well as sacroiliitis."),
            chunk("V2_Ch59_C0003", ["Arthritis", "Mimics"], "Metastases to bone are common, as are multiple opacities; arteriovenous malformations (AVMs) are rare."),
            chunk("V2_Ch59_C0004", ["Arthritis", "Spine"], "Bamboo spine is typical of AS in late disease."),
            chunk("V2_Ch59_C0005", ["Arthritis", "Glands"], "Sj\u00f6gren syndrome causes parotid enlargement."),
            chunk("V2_Ch59_C0006", ["Arthritis", "Bone"], "Paget disease of bone shows cortical thickening."),
            chunk("V2_Ch59_C0007", ["Arthritis", "Shoulder"], "Gallbladder disease, gallbladder stones and gallbladder inflammation refer pain to the shoulder."),
        ],
    }
    for cid, chunks in texts.items():
        (chapters_dir / f"{cid}.json").write_text(
            json.dumps({"chapter_id": cid, "chunks": chunks, "tables": [raw_table] if cid == "V1_Ch35" else [], "figures": [], "boxes": []}),
            encoding="utf-8",
        )
    (parsed / "figures_manifest.json").write_text(json.dumps([heart_fig]), encoding="utf-8")
    (parsed / "tables_manifest.json").write_text(json.dumps([raw_table]), encoding="utf-8")
    (parsed / "boxes_manifest.json").write_text(json.dumps([]), encoding="utf-8")

    def packet(pid: str, cid: str, tier: int, title: str, chunk_ids: list[str], figures: list[dict] | None = None, tables: list[dict] | None = None) -> dict[str, Any]:
        return {
            "packet_id": pid, "chapter_id": cid, "tier": tier, "topic_title": title, "word_count": 20, "chunk_ids": chunk_ids,
            "attached_tables": tables or [], "attached_boxes": [], "attached_figures": figures or [],
        }

    packets = {
        "V1_Ch19": [packet(f"V1_Ch19_P{i:03d}", "V1_Ch19", 2, f"Pleural topic {i}", [f"V1_Ch19_C{i:04d}"]) for i in range(1, BULK + 1)],
        "V1_Ch20": [
            packet("V1_Ch20_P001", "V1_Ch20", 1, "Cardiac Chambers", ["V1_Ch20_C0001"], figures=[heart_fig]),
            packet("V1_Ch20_P002", "V1_Ch20", 1, "Cardiac Valves", ["V1_Ch20_C0002"], figures=[heart_fig]),
        ],
        "V1_Ch21": [
            packet("V1_Ch21_P001", "V1_Ch21", 1, "Embolic Disease", ["V1_Ch21_C0001"]),
            packet("V1_Ch21_P002", "V1_Ch21", 1, "Angiographic Signs", ["V1_Ch21_C0002"]),
            packet("V1_Ch21_P003", "V1_Ch21", 1, "Radiographic Signs", ["V1_Ch21_C0003"]),
        ],
        "V1_Ch35": [
            packet("V1_Ch35_P001", "V1_Ch35", 2, "Acute Cholecystitis", ["V1_Ch35_C0001"], tables=[raw_table]),
            packet("V1_Ch35_P002", "V1_Ch35", 2, "Gallstones", ["V1_Ch35_C0002"]),
            packet("V1_Ch35_P003", "V1_Ch35", 2, "Porcelain Gallbladder", ["V1_Ch35_C0003"]),
        ],
        "V1_Ch44": [packet(f"V1_Ch44_P{i:03d}", "V1_Ch44", 1, f"Pelvic topic {i}", [f"V1_Ch44_C{i:04d}"]) for i in range(1, 14)],
        "V2_Ch59": [
            packet("V2_Ch59_P001", "V2_Ch59", 1, "Rheumatoid Arthritis", ["V2_Ch59_C0001"]),
            packet("V2_Ch59_P002", "V2_Ch59", 1, "Ankylosing Spondylitis", ["V2_Ch59_C0002"]),
            packet("V2_Ch59_P003", "V2_Ch59", 1, "Arthritis Mimics", ["V2_Ch59_C0003"]),
            packet("V2_Ch59_P004", "V2_Ch59", 1, "Spinal Fusion", ["V2_Ch59_C0004"]),
            packet("V2_Ch59_P005", "V2_Ch59", 1, "Salivary Glands", ["V2_Ch59_C0005"]),
            packet("V2_Ch59_P006", "V2_Ch59", 1, "Bone Remodelling", ["V2_Ch59_C0006"]),
            packet("V2_Ch59_P007", "V2_Ch59", 1, "Referred Shoulder Pain", ["V2_Ch59_C0007"]),
        ],
    }
    for cid, pkts in packets.items():
        (packets_dir / f"{cid}_packets.json").write_text(json.dumps(pkts), encoding="utf-8")

    cards = [
        _card("V1_Ch20_P001", "V1_Ch20", "Cardiac Chambers", "V1_Ch20_C0001", [heart_fig], ["Radiograph"]),
        _card("V1_Ch20_P002", "V1_Ch20", "Cardiac Valves", "V1_Ch20_C0002", [heart_fig], ["HRCT"]),
        _card("V2_Ch59_P001", "V2_Ch59", "Rheumatoid Arthritis", "V2_Ch59_C0001", [], ["Radiograph"]),
    ]
    for doc in cards:
        (verified / f"{doc['packet_id']}.json").write_text(json.dumps(doc), encoding="utf-8")

    kb_db = tmp / "sutton_kb.db"
    build_knowledge_base(
        parsed_dir=parsed, verified_dir=verified, packets_dir=packets_dir, flowcharts_dir=tmp / "flowcharts",
        output_db=kb_db, report_path=tmp / "report.json",
    )
    settings = AppSettings(
        kb_db_path=kb_db, users_db_path=tmp / "users.db", media_root=media,
        secret_key="test-secret", cookie_secure=False, x_accel_enabled=False,
    )
    init_users_db(settings)
    ensure_admin_user(settings, email="admin@sutton.local", password="StrongPassword123!", full_name="Dr Admin")
    c = TestClient(create_app(settings))
    assert c.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    return c


def _ids(client: TestClient, q: str, **params: Any) -> set[str]:
    r = client.get("/api/search", params={"q": q, "limit": 0, "sort": "book_order", **params})
    assert r.status_code == 200, r.text
    return set(r.json()["all_study_item_ids"])


def test_no_layer_is_capped_and_every_hit_is_reachable(client: TestClient) -> None:
    first = client.get("/api/search", params={"q": "pneumothorax", "limit": 100, "sort": "book_order"}).json()
    assert first["totals"]["chunks"] == BULK
    assert first["totals"]["study_items"] == BULK
    assert len(first["all_study_item_ids"]) == BULK
    assert len(first["study_items"]) == 100

    # paging one layer reaches the last hit; `scope` only selects which layers come back
    last = client.get("/api/search", params={"q": "pneumothorax", "scope": "chunks", "limit": 100, "offset": 500, "sort": "book_order"}).json()
    assert len(last["results"]["chunks"]) == BULK - 500
    assert last["results"]["chunks"][-1]["chunk_id"] == f"V1_Ch19_C{BULK:04d}"
    assert last["results"]["figures"] == [] and last["totals"]["chunks"] == BULK


def test_alias_acronym_does_not_flood_with_the_ordinary_word(client: TestClient) -> None:
    ids = _ids(client, "ankylosing spondylitis")
    assert "V2_Ch59_P002" in ids
    # these sections contain the word "as" but not the disease
    assert "V2_Ch59_P003" not in ids and "V1_Ch35_P002" not in ids


def test_acronym_that_is_also_an_everyday_word(client: TestClient) -> None:
    ids = _ids(client, "AS")
    assert {"V2_Ch59_P002", "V2_Ch59_P004"} <= ids  # the long form, and the acronym printed in capitals
    assert "V2_Ch59_P003" not in ids and "V1_Ch35_P002" not in ids  # the word "as"
    assert "V2_Ch59_P004" in _ids(client, "ankylosing spondylitis")


def test_only_the_printed_term_is_a_hit_and_looser_mentions_are_listed_apart(client: TestClient) -> None:
    res = client.get("/api/search", params={"q": "pulmonary embolism", "limit": 0}).json()
    assert res["all_study_item_ids"] == ["V1_Ch21_P001"]
    assert res["totals"]["chunks"] == 1
    # the same words within a clause, then the same words far apart: not hits, but not dropped either
    loose = res["related_context"]["loose_matches"]
    assert [(x["card_id"], x["closeness"]) for x in loose] == [("V1_Ch21_P002", "nearby"), ("V1_Ch21_P003", "apart")]
    assert all("[" in x["snippet_text"] for x in loose)
    assert not {x["card_id"] for x in res["related_context"]["related_chapter_cards"]} & {"V1_Ch21_P002", "V1_Ch21_P003"}
    assert res["match_summary"] == {"term": 1, "nearby": 1, "apart": 1, "other_sense": 0}
    assert "embolism" in res["word_terms"]
    # study modules built from the topic use the hits only
    case = client.post("/api/toacs/next", json={"q": "pulmonary embolism", "images_only": False, "exclude_ids": ["V1_Ch21_P001"]})
    assert case.status_code == 404


def test_a_cancer_is_found_however_it_is_named(client: TestClient) -> None:
    about_cervix = {"V1_Ch44_P001", "V1_Ch44_P002", "V1_Ch44_P004"}
    for q in ("ca cervix", "Ca Cervix", "carcinoma cervix", "carcinoma of the cervix", "cervical cancer", "cancer cervix"):
        res = client.get("/api/search", params={"q": q, "limit": 0}).json()
        assert set(res["all_study_item_ids"]) == about_cervix, q
    # 'cervical' nodes in a passage about another cancer are not cervical cancer: listed apart, not mixed in
    loose = client.get("/api/search", params={"q": "cervical cancer"}).json()["related_context"]["loose_matches"]
    assert [(x["card_id"], x["closeness"]) for x in loose] == [("V1_Ch44_P003", "apart")]
    assert any("cancer" in note for note in client.get("/api/search", params={"q": "ca cervix"}).json()["expansion_notes"])
    # a tumour marker is not shorthand for cancer
    assert "cancer" not in " ".join(client.get("/api/search/plan", params={"q": "CA 19-9"}).json()["expanded_terms"]).lower()


def test_everyday_words_reach_the_textbook_wording(client: TestClient) -> None:
    assert "V1_Ch44_P009" in _ids(client, "kidney stone")  # printed 'renal calculi'
    assert "V1_Ch44_P008" in _ids(client, "sarcoma")  # printed 'osteosarcoma'
    assert "V1_Ch44_P005" in _ids(client, "xray")
    assert "V1_Ch44_P006" in _ids(client, "u/s uterus")
    assert {"V1_Ch35_P003", "V2_Ch59_P002"} <= _ids(client, "gallbladder OR spondylitis")


def test_capitals_mean_what_the_reader_meant(client: TestClient) -> None:
    # caps lock: the words, not the acronym LIP
    assert "V1_Ch44_P007" in _ids(client, "CLEFT LIP")
    # an acronym typed with its own capitals is exactly that printing
    assert _ids(client, "eGFR") == {"V1_Ch44_P010"}
    assert {"V1_Ch44_P010", "V1_Ch44_P011"} <= _ids(client, "EGFR")


def test_nothing_found_says_which_word_is_the_problem(client: TestClient) -> None:
    res = client.get("/api/search", params={"q": "pneumothorax zzzqqq"}).json()
    assert res["totals"]["study_items"] == 0
    assert any("zzzqqq" in note and "Not printed" in note for note in res["expansion_notes"])
    apart = client.get("/api/search", params={"q": "pneumothorax spondylitis"}).json()
    assert apart["totals"]["study_items"] == 0 and any("fewer words" in note for note in apart["expansion_notes"])


def test_diacritics_and_possessives(client: TestClient) -> None:
    assert "V2_Ch59_P005" in _ids(client, "Sjogren")
    assert "V2_Ch59_P005" in _ids(client, "Sj\u00f6gren syndrome")
    assert "V2_Ch59_P006" in _ids(client, "Paget's disease")


def test_acronym_meaning_is_resolved_per_chapter(client: TestClient) -> None:
    long_form = _ids(client, "rheumatoid arthritis")
    assert "V2_Ch59_P001" in long_form
    assert "V1_Ch20_P001" not in long_form  # there RA is the right atrium

    acronym = client.get("/api/search", params={"q": "RA", "limit": 0}).json()
    assert {"V2_Ch59_P001", "V1_Ch20_P001"} <= set(acronym["all_study_item_ids"])
    assert any("2 meanings" in note for note in acronym["expansion_notes"])


def test_plural_and_derived_word_forms_are_found(client: TestClient) -> None:
    assert "V2_Ch59_P003" in _ids(client, "metastasis")
    assert "V2_Ch59_P003" in _ids(client, "opacity")
    assert "V1_Ch35_P002" in _ids(client, "calculus")
    assert "V1_Ch35_P002" in _ids(client, "infarction")
    assert "V2_Ch59_P003" in _ids(client, "AVM")
    assert "V2_Ch59_P003" in _ids(client, "avm")  # printed only as the plural 'AVMs'


def test_a_word_form_does_not_drag_in_other_words_that_start_with_it(client: TestClient) -> None:
    ids = _ids(client, "embolism")
    assert {"V1_Ch21_P001", "V1_Ch44_P013"} <= ids  # embolism, and its plural 'emboli'
    assert "V1_Ch44_P012" not in ids  # 'embolization' is a treatment, not embolism
    assert "V1_Ch44_P012" in _ids(client, "emboli")  # typing the stem itself still searches by prefix


def test_joined_and_split_compounds_are_unified(client: TestClient) -> None:
    all_three = {"V1_Ch35_P001", "V1_Ch35_P002", "V1_Ch35_P003"}
    assert all_three <= _ids(client, "gallbladder")
    assert all_three <= _ids(client, "gall bladder")
    assert {"V1_Ch35_P001", "V1_Ch35_P003"} <= _ids(client, "noncontrast")


def test_items_about_the_topic_rank_before_passing_mentions(client: TestClient) -> None:
    order = client.get("/api/search", params={"q": "gallbladder", "limit": 0}).json()["all_study_item_ids"]
    assert order[0] == "V1_Ch35_P003"  # the term is its title
    assert set(order[1:3]) == {"V1_Ch35_P001", "V1_Ch35_P002"}  # its chapter is about the term
    assert order[3] == "V2_Ch59_P007"  # repeats the word most, in a section about something else


def test_plan_preview_and_progress_flags(client: TestClient) -> None:
    plan = client.get("/api/search/plan", params={"q": "HRCT"}).json()
    assert "high-resolution ct" in [t.lower() for t in plan["expanded_terms"]]
    assert plan["highlight_terms"]

    assert client.post("/api/cards/V2_Ch59_P002/progress", json={"mastered": True}).status_code == 200
    items = client.get("/api/search", params={"q": "ankylosing spondylitis"}).json()["study_items"]
    assert next(i for i in items if i["card_id"] == "V2_Ch59_P002")["mastered"] is True


def test_figure_shared_by_two_topics_shows_on_both(client: TestClient) -> None:
    for card_id in ("V1_Ch20_P001", "V1_Ch20_P002"):
        detail = client.get(f"/api/cards/{card_id}").json()
        assert [f["figure_id"] for f in detail["figures"]] == ["V1_Ch20_F001"]
    case = client.post("/api/toacs/next", json={"chapter_id": "V1_Ch20", "images_only": True, "exclude_ids": ["V1_Ch20_P001"]}).json()
    assert case["card_id"] == "V1_Ch20_P002" and case["images"]


def test_toacs_post_reports_what_is_left_out_of_the_pool(client: TestClient) -> None:
    case = client.post("/api/toacs/next", json={"q": "arthritis", "images_only": False, "exclude_ids": []}).json()
    assert case["card_id"] == "V2_Ch59_P001"
    assert case["pool_meta"]["raw_only_items"] >= 2
    none = client.post("/api/toacs/next", json={"q": "arthritis", "images_only": True})
    assert none.status_code == 404 and "no figures" in none.json()["detail"]


def test_correlator_search_includes_modalities_and_pages(client: TestClient) -> None:
    res = client.get("/api/correlator", params={"q": "HRCT", "cross_volume_only": False}).json()
    assert res["total"] == 1 and res["entities"][0]["category"] == "modality"
    browse = client.get("/api/correlator", params={"cross_volume_only": False, "limit": 1, "offset": 1}).json()
    assert browse["total"] >= 3 and len(browse["entities"]) == 1
    assert all(e["category"] != "modality" for e in client.get("/api/correlator", params={"cross_volume_only": False}).json()["entities"])


def test_dossier_includes_verbatim_tables_and_prints(client: TestClient) -> None:
    md = client.get("/api/topic-dossier/export", params={"q": "cholecystitis"})
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert "Causes of gallbladder wall thickening" in md.text and "Hepatitis" in md.text
    page = client.get("/api/topic-dossier/export", params={"q": "cholecystitis", "format": "html"})
    assert page.headers["content-type"].startswith("text/html")
    assert "<table>" in page.text and "window.print()" in page.text


def test_study_set_accepts_large_sets_and_reports_unknown_ids(client: TestClient) -> None:
    ids = client.get("/api/search", params={"q": "pneumothorax", "limit": 0}).json()["all_study_item_ids"]
    saved = client.post("/api/study-sets", json={"name": "Pleura all", "item_ids": ids + ["NOT_A_REAL_ID"]}).json()
    assert saved["study_set"]["item_count"] == BULK and saved["skipped_ids"] == ["NOT_A_REAL_ID"]
    sid = saved["study_set"]["study_set_id"]
    more = client.post(f"/api/study-sets/{sid}/items", json={"item_ids": ids + ["V2_Ch59_P001"]}).json()
    assert more["item_count"] == BULK + 1 and more["skipped_ids"] == []


def test_python_proximity_check_agrees_with_fts5() -> None:
    import random
    import sqlite3

    from backend.search_plan import Leaf
    from backend.textnorm import Doc, mapped_doc

    rng = random.Random(7)
    words = ["aortic", "stenosis", "stenoses", "valve", "root", "mild", "severe", "of", "the"]
    texts = [" ".join(rng.choice(words) for _ in range(rng.randint(2, 30))) for _ in range(400)]
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE t USING fts5(body)")
    con.executemany("INSERT INTO t(rowid, body) VALUES (?, ?)", list(enumerate(texts, 1)))
    cases = [
        (("aortic", "stenosis"), False, 2),
        (("aortic", "stenosis"), False, 10),
        (("aortic", "sten"), True, 4),
        (("aortic", "valve", "stenosis"), False, 3),
        (("aortic", "valve", "stenosis"), False, 11),
        (("severe", "aortic", "valve", "sten"), True, 6),
    ]
    for tokens, prefix, window in cases:
        leaf = Leaf(tokens, prefix=prefix, display=" ".join(tokens), kind="typed", near=window)
        from_fts = {r[0] for r in con.execute("SELECT rowid FROM t WHERE t MATCH ?", (leaf.fts(1),))}
        from_python = {i for i, text in enumerate(texts, 1) if leaf.matches(Doc(text), None, 1)}
        assert from_python == from_fts and 0 < len(from_fts) < len(texts), (tokens, window)
        # what counts as the term itself is a part of that, never more
        as_term = {i for i, text in enumerate(texts, 1) if leaf.matches(Doc(text), None, 0)}
        assert as_term <= from_fts and as_term, (tokens, window)

    # the term itself: the words share a clause, and turned round only link words separate them
    term = Leaf(("aortic", "stenosis"), prefix=False, display="aortic stenosis", kind="typed", near=2, near_wide=10)
    for text, expected in [
        ("Aortic valve stenosis is common.", True),
        ("Stenosis of the aortic valve.", True),
        ("Aortic and mitral stenosis.", True),
        ("Stenosis affecting aortic valve.", False),
        ("Dilated aortic root. Stenosis of the valve is absent.", False),
        ("Dilated aortic root; stenosis absent.", False),
    ]:
        assert term.matches(Doc(text), None, 0) is expected, text
        assert bool(term.spans(mapped_doc(text)[0], None, 0)) is expected, text
        assert term.matches(Doc(text), None, 1), text  # all of them still have the words close together
    doc, origin = mapped_doc("Late aortic valve stenosis; Sj\u00f6gren.")
    assert origin is not None and [doc.text[a:b] for a, b in term.spans(doc, None, 0)] == ["aortic valve stenosis"]


def test_planner_precision_rules_without_a_knowledge_base() -> None:
    alias = build_search_plan("ankylosing spondylitis")
    assert alias.matches_text("Bamboo spine is typical of AS.")
    assert alias.matches_text("Late ankylosing spondylitis fuses the spine.")
    assert not alias.matches_text("Fusion is seen as a late feature.")

    lam = build_search_plan("LAM")
    assert lam.matches_text("LAM causes thin-walled cysts; LAMs are rare.")
    assert not lam.matches_text("A lumen apposing metallic stent (LAMS) was placed.")

    assert "metastases" in build_search_plan("metastasis").expanded_terms
    exact = build_search_plan('"ground glass"')
    assert exact.exact and exact.fts_query == '"ground glass"'
    stop = build_search_plan("carcinoma of the cervix").fts_query
    assert '"of"' not in stop and '"the"' not in stop and '"carcinoma"*' in stop
    assert '"s"' not in build_search_plan("Paget's disease").fts_query
    assert '"describe"' not in build_search_plan("describe pneumothorax imaging").fts_query
    assert '"and"' not in build_search_plan("liver AND spleen").fts_query

    # a multi-word term: adjacent or a word apart is the term, the same clause is "nearby", further is neither
    pe = build_search_plan("pulmonary embolism")
    assert pe.matches_fully("Embolism of the pulmonary arteries.", None, 0)
    assert not pe.matches_fully("Pulmonary arterial filling defects indicate embolism.", None, 0)
    assert pe.matches_fully("Pulmonary arterial filling defects indicate embolism.", None, 1)
    far = "Pulmonary " + "word " * 15 + "embolism."
    assert not pe.matches_fully(far, None, 1) and pe.matches_fully(far, None, 2)


def test_a_result_row_shows_the_place_that_made_it_a_hit(client: TestClient) -> None:
    def rows(q: str) -> dict[str, Any]:
        return client.get("/api/search", params={"q": q, "limit": 0, "sort": "book_order"}).json()

    def excerpt(q: str, card_id: str) -> str:
        return next(x["snippet_text"] for x in rows(q)["study_items"] if x["card_id"] == card_id)

    # the acronym is in brackets where it is printed as one; the everyday word 'as' never is
    assert excerpt("AS", "V2_Ch59_P004") == "Bamboo spine is typical of [AS] in late disease."
    assert excerpt("AS", "V2_Ch59_P002") == "[Ankylosing spondylitis] produces syndesmophytes as well as sacroiliitis."
    # a hit in a table cell names the table; the table's own row already shows the caption
    res = rows("hepatitis")
    assert [x["snippet_text"] for x in res["study_items"]] == ["Table: Causes of gallbladder wall thickening \u2014 [Hepatitis]"]
    assert [x["snippet_text"] for x in res["results"]["tables"]] == ["[Hepatitis]"]
    # a card that is a hit only by an entity tag, or by its modality line, says so
    assert excerpt("HRCT", "V1_Ch20_P002") == "Tag: [HRCT]"
    assert excerpt("radiograph", "V2_Ch59_P001") == "Modality of choice: [Radiograph]"
    # a figure that is a hit by what it is tagged with, and a section that is a hit by its heading
    assert excerpt("cardiac valves", "V1_Ch20_P001") == "Figure 20.1, tagged [Cardiac] [Valves]: Frontal radiograph showing the cardiac silhouette."
    assert excerpt("Spondyloarthropathy", "V2_Ch59_P002").startswith("Under the heading [Spondyloarthropathy]: Ankylosing spondylitis")
    # several separate terms: each of them is shown
    assert excerpt("thickening hepatitis", "V1_Ch35_P001") == "Table: Causes of gallbladder wall [thickening] \u2014 [Hepatitis]"
    # a looser mention shows the words of the term that it does print
    loose = {x["card_id"]: x["snippet_text"] for x in rows("pulmonary embolism")["related_context"]["loose_matches"]}
    assert all("[Pulmonary]" in loose[i] and "[embolism]" in loose[i] for i in ("V1_Ch21_P002", "V1_Ch21_P003"))


def test_the_term_printed_word_after_word_is_not_also_read_loosely() -> None:
    from backend.search_plan import _word_windows
    from backend.textnorm import Doc

    def marked(text: str, tokens: tuple[str, ...], window: int = 2) -> list[str]:
        return [text[a:b] for a, b in _word_windows(Doc(text), tokens, False, window, strict=True)]

    aip = ("acute", "interstitial", "pneumonia")
    assert marked("cryptogenic organizing pneumonia and acute interstitial pneumonia", aip) == ["acute interstitial pneumonia"]
    assert marked("arteriovenous malformation, arteriovenous fistula", ("arteriovenous", "fistula")) == ["arteriovenous fistula"]
    assert marked("stenosis of the aortic valve", ("aortic", "valve", "stenosis"), 3) == ["stenosis of the aortic valve"]
