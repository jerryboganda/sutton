"""Regression tests for acronym senses and terms nested in terms, on a small synthetic book.

Every case here is a defect that was measured on the real book: an acronym defined once in a chapter with another
meaning, plural printings, long forms that contain another acronym, units that look like acronyms, and bracketed
labels that are not definitions.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from backend import kb_search, search_plan
from backend.auth import ensure_admin_user
from backend.db import AppSettings, init_users_db
from backend.lexicon import get_lexicon
from backend.main import create_app
from pipeline.build_knowledge_base import build_knowledge_base

# chapter id -> (volume, number, title, [text of each section]); section n of a chapter is the study item <chapter>_P00n
BOOK: dict[str, tuple[int, int, str, list[str]]] = {
    "V1_Ch01": (1, 1, "Contrast Media", [
        "Inject 5 mL of contrast, followed by a further 20 mL of saline at 3 mL per second.",
        "Machine learning (ML) is a subset of artificial intelligence. ML models need large datasets.",
        "A dose of 200 mAs is typical. The mAs product controls image noise.",
        "Computed tomography (CT) uses ionising radiation. CT is fast.",
    ]),
    "V1_Ch04": (1, 4, "Magnetic Resonance Physics", [
        "The inversion time (TI) decides which tissue is nulled. A short TI suppresses the signal of fat.",
        "A long TI nulls fluid on FLAIR images.",
        "Single-shot fast spin echo (SSFSE) is resistant to motion.",
        "Magnetic resonance (MR) signal arises from hydrogen nuclei. MR is unsafe with some implants.",
        "Magnetic resonance imaging (MRI) has no ionising radiation. MRI is slower than other tests.",
    ]),
    "V1_Ch21": (1, 21, "Pulmonary Circulation", [
        "Acute pulmonary embolism (PE) is diagnosed with CT pulmonary angiography. PE causes right heart strain.",
        "Deep venous thrombosis (DVTs) of the legs precede most emboli.",
        "A DVT was found in the left calf vein.",
        "Massive PE obstructs the main pulmonary artery.",
        "Embolism is unlikely when all the pulmonary arteries opacify normally.",
    ]),
    "V1_Ch25": (1, 25, "Renal Vessels", [
        "CT angiography (CTA) shows the renal arteries. CTA is the first-line test for stenosis.",
        "Computed tomography angiography (CTA) depicts fibromuscular dysplasia.",
        "The angiogram shows a beaded appearance.",
        "Magnetic resonance angiography (MRA) avoids radiation. MRA overestimates stenosis.",
        "MR angiography is used in renal impairment.",
    ]),
    "V1_Ch22": (1, 22, "Cardiac Failure", [
        "Congestive heart failure (CHF) causes cardiomegaly. CHF shows upper lobe diversion.",
        "Pleural effusions are usual in CCF.",
    ]),
    "V1_Ch30": (1, 30, "Renal Imaging", [
        "Renal impairment limits the use of iodinated contrast.",
        "The aorta was reviewed on CT. Later angiography was not performed.",
        "Angiography performed under CT guidance shows the feeding vessel.",
        "Selective angiography with CT confirms the bleeding point.",
    ]),
    "V1_Ch29": (1, 29, "Small and Large Bowel", [
        "The terminal ileum (TI) is the commonest site of Crohn disease. TI thickening is typical.",
        "Rectal carcinoma is staged with pelvic MRI.",
        "Colorectal cancer screening uses CT colonography.",
        "Carcinoma of the colon causes an apple-core stricture.",
    ]),
    "V1_Ch44": (1, 44, "Obstetric Imaging", [
        "Preeclampsia (PE) complicates the third trimester.",
        "Eclampsia causes seizures. Eclampsia is treated with magnesium sulphate.",
        "Severe PE requires early delivery before eclampsia develops.",
    ]),
    "V2_Ch55": (2, 55, "Metabolic Bone Disease", [
        "Hyperparathyroidism (HPT) causes subperiosteal bone resorption.",
        "Brown tumours occur in HPT.",
        "Skeletal survey views: Skull (AP), Chest (AP), Humeri (AP), Femora (AP) and Feet (AP).",
        "The AP diameter of the spinal canal is reduced.",
        "Secondary hyperparathyroidism follows chronic renal failure.",
    ]),
    "V2_Ch60": (2, 60, "Neurodegeneration", [
        "Primary progressive aphasia (PPA) affects language before memory.",
        "Logopenic PPA shows left temporoparietal atrophy.",
        "Suppression of the HPT axis follows steroid therapy.",
    ]),
    "V2_Ch71": (2, 71, "Orbit", [
        "Carotid cavernous fistula (CCF) causes pulsatile proptosis. A direct CCF follows trauma.",
        "An indirect CCF is supplied by dural branches.",
    ]),
    "V2_Ch80": (2, 80, "Neonatal Chest", [
        "\U0001d6fc Meconium aspiration syndrome (MAS) follows fetal distress. MAS causes patchy opacities.",
    ]),
    "V2_Ch61": (2, 61, "Joints", [
        "Computed tomography arthrography (CTA) outlines labral tears. CTA of the shoulder follows intra-articular injection.",
        "Magnetic resonance arthrography shows the glenoid labrum.",
    ]),
}


def _card(
    packet_id: str, chapter_id: str, title: str, chunk_id: str, modalities: list[str], findings: list[str] | None = None
) -> dict[str, Any]:
    return {
        "packet_id": packet_id, "chapter_id": chapter_id, "topic_title": title, "writer_model": "writer", "gate2_model": "auditor",
        "card": {
            "topic_title": title, "exam_tier": 1, "core_pattern": "Core pattern.", "modality_of_choice": "Radiograph",
            "key_imaging_findings": findings or ["Finding one"], "top_differentials": ["Differential one"], "cutoffs_and_staging": ["Cutoff one"],
            "pitfalls_and_contraindications": ["Pitfall one"], "next_best_step": "Next step.",
            "toacs_viva_script": "Examiner: describe. Candidate: answer.",
            "bullets_with_provenance": [{"section": "finding", "bullet": "Finding one", "source_chunk_ids": [chunk_id], "supporting_quote": "quote"}],
            "flashcards": [{"card_type": "sign", "front": "Question?", "back": "Answer.", "source_chunk_ids": [chunk_id]}],
            "entities": {"diseases": [], "signs": [], "modalities": modalities, "lexicons_staging": []},
            "skipped_fluff_summary": "None",
        },
        "gate1": {"status": "PASS", "issue_count": 0, "issues": []},
        "gate2": {"overall_status": "PASS", "claim_checks": [], "critical_issues": []},
        "attached_tables": [], "attached_boxes": [], "attached_figures": [],
    }


@pytest.fixture(scope="module")
def book(tmp_path_factory: pytest.TempPathFactory) -> tuple[TestClient, AppSettings]:
    tmp = tmp_path_factory.mktemp("senses")
    parsed = tmp / "parsed"
    (parsed / "chapters").mkdir(parents=True)
    verified = tmp / "verified"
    verified.mkdir()
    packets_dir = tmp / "packets"
    packets_dir.mkdir()
    media = tmp / "media"
    media.mkdir()

    index = []
    for cid, (vol, num, title, sections) in BOOK.items():
        index.append({
            "chapter_id": cid, "volume": vol, "chapter_num": num, "title": title, "section_id": "S", "section_title": "Section", "tier": 1,
            "stats": {"prose_words": 100, "table_count": 0, "figure_count": 0, "flowchart_count": 0, "box_count": 0},
        })
        chunks = [
            {"chunk_id": f"{cid}_C{i:04d}", "heading_path": [title, f"Part {i}"], "word_count": len(text.split()), "paragraphs": [{"text": text}]}
            for i, text in enumerate(sections, 1)
        ]
        (parsed / "chapters" / f"{cid}.json").write_text(
            json.dumps({"chapter_id": cid, "chunks": chunks, "tables": [], "figures": [], "boxes": []}), encoding="utf-8"
        )
        packets = [
            {
                "packet_id": f"{cid}_P{i:03d}", "chapter_id": cid, "tier": 1, "topic_title": f"Part {i}", "word_count": 20,
                "chunk_ids": [f"{cid}_C{i:04d}"], "attached_tables": [], "attached_boxes": [], "attached_figures": [],
            }
            for i in range(1, len(sections) + 1)
        ]
        (packets_dir / f"{cid}_packets.json").write_text(json.dumps(packets), encoding="utf-8")
    (parsed / "chapters_index.json").write_text(json.dumps(index), encoding="utf-8")
    for name in ("figures_manifest.json", "tables_manifest.json", "boxes_manifest.json"):
        (parsed / name).write_text("[]", encoding="utf-8")

    # three study cards that share one imaging modality across both volumes, for the Correlator
    for pid, cid, title in (
        ("V2_Ch61_P002", "V2_Ch61", "Labral Imaging"),
        ("V1_Ch25_P005", "V1_Ch25", "Renal Impairment"),
        ("V1_Ch04_P003", "V1_Ch04", "Fast Sequences"),
    ):
        doc = _card(pid, cid, title, pid.replace("_P0", "_C00"), ["Magnetic resonance imaging"])
        (verified / f"{pid}.json").write_text(json.dumps(doc), encoding="utf-8")
    # a card whose bullets and tags only look like 'CT angiography' once the index has joined them
    doc = _card("V1_Ch30_P001", "V1_Ch30", "Contrast Safety", "V1_Ch30_C0001", ["CT", "Angiography"], ["Best seen on CT", "Angiography is rarely needed"])
    (verified / "V1_Ch30_P001.json").write_text(json.dumps(doc), encoding="utf-8")

    kb_db = tmp / "sutton_kb.db"
    build_knowledge_base(
        parsed_dir=parsed, verified_dir=verified, packets_dir=packets_dir, flowcharts_dir=tmp / "flowcharts",
        output_db=kb_db, report_path=tmp / "report.json",
    )
    settings = AppSettings(
        kb_db_path=kb_db, users_db_path=tmp / "users.db", media_root=media, secret_key="test-secret", cookie_secure=False, x_accel_enabled=False,
    )
    init_users_db(settings)
    ensure_admin_user(settings, email="admin@sutton.local", password="StrongPassword123!", full_name="Dr Admin")
    client = TestClient(create_app(settings))
    assert client.post("/api/auth/login", json={"email": "admin@sutton.local", "password": "StrongPassword123!"}).status_code == 200
    return client, settings


def _search(book: tuple[TestClient, AppSettings], q: str, **params: Any) -> dict[str, Any]:
    r = book[0].get("/api/search", params={"q": q, "limit": 0, "sort": "book_order", **params})
    assert r.status_code == 200, r.text
    return r.json()


def _ids(book: tuple[TestClient, AppSettings], q: str, **params: Any) -> set[str]:
    return set(_search(book, q, **params)["all_study_item_ids"])


def _loose(book: tuple[TestClient, AppSettings], q: str) -> dict[str, str]:
    return {x["card_id"]: x["closeness"] for x in _search(book, q)["related_context"]["loose_matches"]}


def test_an_acronym_means_what_its_own_chapter_says(book: tuple[TestClient, AppSettings]) -> None:
    # "Preeclampsia (PE)" is printed once, yet in that chapter PE is preeclampsia and nothing else
    embolism = _ids(book, "pulmonary embolism")
    assert embolism == {"V1_Ch21_P001", "V1_Ch21_P004"}
    assert _ids(book, "preeclampsia") == {"V1_Ch44_P001", "V1_Ch44_P003"}
    # the bare acronym is both, and the reader is told so
    both = _search(book, "PE")
    assert set(both["all_study_item_ids"]) == embolism | {"V1_Ch44_P001", "V1_Ch44_P003"}
    assert any("meanings" in note for note in both["expansion_notes"])


def test_a_plural_printing_defines_the_acronym(book: tuple[TestClient, AppSettings]) -> None:
    # the book introduces it as "(DVTs)"
    assert _ids(book, "deep venous thrombosis") == {"V1_Ch21_P002", "V1_Ch21_P003"}
    assert _ids(book, "DVT") == {"V1_Ch21_P002", "V1_Ch21_P003"}


def test_the_whole_long_form_is_kept(book: tuple[TestClient, AppSettings]) -> None:
    # not "progressive aphasia (PPA)", which would lose the first word
    con = sqlite3.connect(f"file:{book[1].kb_db_path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        assert [sense.key for sense in get_lexicon(con).acronyms["ppa"]] == ["primary progressive aphasia"]
    finally:
        con.close()
    assert _ids(book, "primary progressive aphasia") == {"V2_Ch60_P001", "V2_Ch60_P002"}


def test_a_doubtful_acronym_is_listed_apart_and_not_dropped(book: tuple[TestClient, AppSettings]) -> None:
    # TI is the terminal ileum in the bowel chapter; the physics chapter prints TI for the inversion time
    res = _search(book, "terminal ileum")
    assert set(res["all_study_item_ids"]) == {"V1_Ch29_P001"}
    assert _loose(book, "terminal ileum") == {"V1_Ch04_P001": "other_sense", "V1_Ch04_P002": "other_sense"}
    assert res["match_summary"]["other_sense"] == 2
    # asked for by name, the physics sections are plain hits
    assert {"V1_Ch04_P001", "V1_Ch04_P002"} <= _ids(book, "TI")


def test_one_acronym_two_different_long_forms(book: tuple[TestClient, AppSettings]) -> None:
    # "CT pulmonary angiography" is a CT angiography too: a word in between does not make it another term,
    # nor does "angiography with CT"
    angiography = {"V1_Ch21_P001", "V1_Ch25_P001", "V1_Ch25_P002", "V1_Ch30_P004"}
    arthrography = {"V2_Ch61_P001"}
    # the spelled-out form and the short form reach the same sections, whichever the book printed
    assert _ids(book, "CT angiography") == angiography
    assert _ids(book, "computed tomography angiography") == angiography
    assert _ids(book, "CT arthrography") == arthrography
    assert _ids(book, "computed tomography arthrography") == arthrography
    assert _ids(book, "CTA") == angiography | arthrography
    # the same holds one level up: MR angiography is not MR arthrography
    assert _ids(book, "MR angiography") == {"V1_Ch25_P004", "V1_Ch25_P005"}
    assert _ids(book, "magnetic resonance angiography") == {"V1_Ch25_P004", "V1_Ch25_P005"}
    assert "V2_Ch61_P002" not in _ids(book, "MRA")


def test_units_are_not_acronyms(book: tuple[TestClient, AppSettings]) -> None:
    # "5 mL" is not machine learning, "200 mAs" is not meconium aspiration syndrome
    assert _ids(book, "machine learning") == {"V1_Ch01_P002"}
    assert _ids(book, "ML") == {"V1_Ch01_P002"}
    assert _ids(book, "meconium aspiration syndrome") == {"V2_Ch80_P001"}
    assert _ids(book, "MAS") == {"V2_Ch80_P001"}
    # the unit itself is still found when it is what the reader typed
    assert _ids(book, "mAs") == {"V1_Ch01_P003"}


def test_a_bracketed_label_is_not_a_definition(book: tuple[TestClient, AppSettings]) -> None:
    # "Humeri (AP), Femora (AP), Feet (AP)" names a projection; it does not define AP as any of those bones
    assert _ids(book, "feet") == {"V2_Ch55_P003"}
    assert _ids(book, "humeri") == {"V2_Ch55_P003"}


def test_a_once_defined_loose_acronym_is_used_only_in_its_chapter(book: tuple[TestClient, AppSettings]) -> None:
    # "Hyperparathyroidism (HPT)": the letters sit inside the word, so the definition is trusted only where it is
    # printed. The other chapter's "HPT axis" is something else.
    assert _ids(book, "hyperparathyroidism") == {"V2_Ch55_P001", "V2_Ch55_P002", "V2_Ch55_P005"}


def test_a_typed_once_defined_acronym_is_spelled_out_only_for_a_rare_term(
    book: tuple[TestClient, AppSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    printed = {"V2_Ch55_P001", "V2_Ch55_P002", "V2_Ch60_P003"}
    res = _search(book, "HPT")
    assert set(res["all_study_item_ids"]) == printed | {"V2_Ch55_P005"}  # the spelled-out term is added
    assert not any("printed once" in note for note in res["expansion_notes"])
    # a term printed all over the book is not added on the strength of one loose definition; the reader is told
    monkeypatch.setattr(search_plan, "_ONCE_DEFINED_CHAPTERS", 0)
    kb_search._SEARCH_CACHE.clear()
    try:
        res = _search(book, "HPT")
        assert set(res["all_study_item_ids"]) == printed
        assert any("printed once" in note and "hyperparathyroidism" in note for note in res["expansion_notes"])
    finally:
        kb_search._SEARCH_CACHE.clear()


def test_organ_pairs_and_word_forms(book: tuple[TestClient, AppSettings]) -> None:
    assert _ids(book, "colorectal cancer") == {"V1_Ch29_P002", "V1_Ch29_P003", "V1_Ch29_P004"}
    assert "V1_Ch25_P003" in _ids(book, "angiography")
    # a mixed-case acronym still finds the capitals the book prints
    assert _ids(book, "ssFSE") == {"V1_Ch04_P003"}


def test_correlator_cards_lists_each_card_once_in_book_order(book: tuple[TestClient, AppSettings]) -> None:
    client = book[0]
    res = client.get("/api/correlator/cards", params={"q": "MRI"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["entity_total"] >= 1
    assert [c["card_id"] for c in body["cards"]] == ["V1_Ch04_P003", "V1_Ch25_P005", "V2_Ch61_P002"]
    assert body["total"] == 3
    assert all(c["entity_ids"] and c["mastered"] is False and c["bookmarked"] is False for c in body["cards"])
    assert client.post("/api/cards/V1_Ch25_P005/progress", json={"mastered": True}).status_code == 200
    again = client.get("/api/correlator/cards", params={"q": "MRI"}).json()
    assert {c["card_id"]: c["mastered"] for c in again["cards"]}["V1_Ch25_P005"] is True
    assert client.get("/api/correlator/cards", params={"q": "zzzz"}).json() == {"entity_total": 0, "cards": [], "total": 0}


def test_invite_list_reports_its_total(book: tuple[TestClient, AppSettings]) -> None:
    client = book[0]
    for i in range(3):
        assert client.post("/api/admin/invites", json={"email_hint": f"r{i}@example.org"}).status_code == 200
    listing = client.get("/api/admin/invites").json()
    assert listing["total"] == 3 and len(listing["invites"]) == 3


def test_a_term_stays_inside_one_sentence_of_one_piece(book: tuple[TestClient, AppSettings]) -> None:
    res = _search(book, "CT angiography")
    hits = set(res["all_study_item_ids"])
    loose = _loose(book, "CT angiography")
    # the end of one bullet and the start of the next, or two separate tags, are not the term
    assert "V1_Ch30_P001" not in hits and loose["V1_Ch30_P001"] == "nearby"
    # nor are the words on either side of a full stop, or turned round with other words in between
    assert "V1_Ch30_P002" not in hits and loose["V1_Ch30_P002"] == "nearby"
    assert "V1_Ch30_P003" not in hits and loose["V1_Ch30_P003"] == "nearby"
    # turned round across a link word it is the term
    assert "V1_Ch30_P004" in hits
    assert res["match_summary"]["term"] == len(hits) and res["match_summary"]["nearby"] >= 3


def test_another_acronym_of_a_typed_acronym_is_read_per_chapter(book: tuple[TestClient, AppSettings]) -> None:
    # CCF is the other acronym of congestive heart failure, and a carotid cavernous fistula in the orbit chapter
    failure = {"V1_Ch22_P001", "V1_Ch22_P002"}
    fistula = {"V2_Ch71_P001", "V2_Ch71_P002"}
    assert _ids(book, "CHF") == failure
    assert _ids(book, "congestive heart failure") == failure
    assert _ids(book, "carotid cavernous fistula") == fistula
    both = _search(book, "CCF")
    assert set(both["all_study_item_ids"]) == failure | fistula
    assert any("2 meanings" in note for note in both["expansion_notes"])


def test_synonyms_of_one_curated_group_are_one_meaning(book: tuple[TestClient, AppSettings]) -> None:
    for acronym in ("AVN", "FDG", "VCUG", "USG"):
        assert not any("meanings" in note for note in _search(book, acronym)["expansion_notes"]), acronym


def _marked(book: tuple[TestClient, AppSettings], item: str, q: str, **params: Any) -> dict[str, Any]:
    r = book[0].get(f"/api/cards/{item}/term-marks", params={"q": q, **params})
    assert r.status_code == 200, r.text
    body = r.json()
    # ranges are counted as a browser counts characters
    body["printed"] = {
        text: [text.encode("utf-16-le")[2 * a : 2 * b].decode("utf-16-le") for a, b in ranges] for text, ranges in body["marks"].items()
    }
    return body


def test_marks_show_exactly_what_the_search_matched(book: tuple[TestClient, AppSettings]) -> None:
    text = BOOK["V1_Ch21"][3][0]
    body = _marked(book, "V1_Ch21_P001", "pulmonary embolism")
    assert body["printed"] == {text: ["pulmonary embolism", "PE", "PE"]} and body["unprinted"] == []
    # with a word in between it is still the term, and it is marked as one stretch
    assert _marked(book, "V1_Ch21_P001", "CT angiography")["printed"] == {text: ["CT pulmonary angiography"]}
    # in the obstetric chapter PE is preeclampsia: nothing there is a pulmonary embolism
    assert _marked(book, "V1_Ch44_P003", "pulmonary embolism")["marks"] == {}
    assert _marked(book, "V1_Ch44_P003", "preeclampsia")["printed"] == {BOOK["V1_Ch44"][3][2]: ["PE"]}
    # a character outside the basic plane counts as two, as in the browser
    body = _marked(book, "V2_Ch80_P001", "meconium aspiration syndrome")
    assert body["printed"] == {BOOK["V2_Ch80"][3][0]: ["Meconium aspiration syndrome", "MAS", "MAS"]}
    assert body["marks"][BOOK["V2_Ch80"][3][0]][0] == [3, 31]
    assert book[0].get("/api/cards/NO_SUCH_ITEM/term-marks", params={"q": "x"}).status_code == 404


def test_marks_say_what_was_matched_when_it_is_not_printed(book: tuple[TestClient, AppSettings]) -> None:
    # the card is a hit for MRI through its modality tag only
    assert "V2_Ch61_P002" in _ids(book, "MRI")
    body = _marked(book, "V2_Ch61_P002", "MRI")
    assert body["marks"] == {} and body["unprinted"] == [{"kind": "tag", "text": "Magnetic resonance imaging"}]


def test_marks_of_a_looser_mention_are_its_words(book: tuple[TestClient, AppSettings]) -> None:
    assert _loose(book, "pulmonary embolism").get("V1_Ch21_P005") == "nearby"
    text = BOOK["V1_Ch21"][3][4]
    assert _marked(book, "V1_Ch21_P005", "pulmonary embolism")["marks"] == {}
    # the words are marked wherever the reader shows them, the heading of the source section included
    assert _marked(book, "V1_Ch21_P005", "pulmonary embolism", loose="true")["printed"] == {
        text: ["Embolism", "pulmonary"],
        "Pulmonary Circulation": ["Pulmonary"],
    }
