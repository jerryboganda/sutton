"""Unit and integration tests for Sutton 8th Ed deterministic EPUB extraction."""

import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from epub_parser import discover_chapters, expand_html_table, parse_chapter

VOL1 = Path(r"c:\Users\Admin\Desktop\Sutton\Sutton_Textbook_of_Radiology_and_Imaging_8th_Ed_Vol1_2023.epub")
VOL2 = Path(r"c:\Users\Admin\Desktop\Sutton\Sutton_Textbook_of_Radiology_and_Imaging_8th_Ed_Vol2_2023.epub")


def test_colspan_rowspan_table_matrix_alignment():
    html = """
    <table>
      <caption>Test TNM</caption>
      <thead>
        <tr><th rowspan="2">Stage</th><th colspan="2">Criteria</th></tr>
        <tr><th>Size</th><th>Nodes</th></tr>
      </thead>
      <tbody>
        <tr><td>T1</td><td>&lt;= 4 cm</td><td>N0</td></tr>
      </tbody>
    </table>
    """
    tbl = expand_html_table(ET.fromstring(html), "T_TEST")
    assert tbl["caption"] == "Test TNM"
    assert tbl["col_count"] == 3
    assert tbl["row_count"] == 1
    assert [c["text"] for c in tbl["headers"][0]] == ["Stage", "Criteria", "Criteria"]
    assert [c["text"] for c in tbl["headers"][1]] == ["Stage", "Size", "Nodes"]
    assert [c["text"] for c in tbl["rows"][0]] == ["T1", "<= 4 cm", "N0"]


def test_discover_all_chapters_both_volumes():
    v1 = discover_chapters(VOL1, 1)
    v2 = discover_chapters(VOL2, 2)
    assert len(v1) == 51
    assert v1[0].chapter_id == "V1_Ch01"
    assert v1[-1].chapter_id == "V1_Ch51"
    # Vol 2 has Chapters 52..99 (48 chapters) + Appendix Centres of Ossification
    assert len(v2) == 49
    assert v2[0].chapter_id == "V2_Ch52"
    assert v2[-2].chapter_id == "V2_Ch99"
    assert v2[-1].chapter_id == "V2_App_Ossification"
    # Ensure Ch 99 excludes the separate appendix file
    assert v2[-1].files[0] not in v2[-2].files


def test_vol1_tricky_chapters_parsing():
    v1 = {c.chapter_id: c for c in discover_chapters(VOL1, 1)}
    with zipfile.ZipFile(VOL1) as z:
        # Ch 12: 31 DDx tables
        ch12 = parse_chapter(z, v1["V1_Ch12"])
        assert ch12["stats"]["table_count"] >= 31
        assert ch12["stats"]["figure_count"] == 48

        # Ch 14: Box 14.1 items captured inside box
        ch14 = parse_chapter(z, v1["V1_Ch14"])
        assert ch14["stats"]["box_count"] >= 2
        b14 = next(b for b in ch14["boxes"] if b["label"] == "Box 14.1")
        assert "Diaphragm" in b14["title"]
        assert len(b14["items"]) >= 3

        # Ch 39: split_000/001 + Flowchart 39.1
        ch39 = parse_chapter(z, v1["V1_Ch39"])
        assert ch39["stats"]["table_count"] >= 28
        assert ch39["stats"]["flowchart_count"] >= 1
        assert any("Flowchart 39.1" in f["label"] for f in ch39["figures"])

        # Ch 40: verify full heading hierarchy preserved (Angiomyolipoma -> Imaging Features)
        ch40 = parse_chapter(z, v1["V1_Ch40"])
        assert any("Angiomyolipoma" in c["heading_path"] and "Imaging Features" in c["heading_path"] for c in ch40["chunks"])

        # Ch 51: Breast — verify references stripped cleanly, 80 standalone figures + 18 BI-RADS table cell images = 98
        ch51 = parse_chapter(z, v1["V1_Ch51"])
        assert ch51["stats"]["prose_words"] > 15000
        assert ch51["stats"]["stripped_ref_words"] > 2000
        assert ch51["stats"]["figure_count"] == 80
        table_imgs = sum(
            len(cell["images"])
            for t in ch51["tables"]
            for r in (t["headers"] + t["rows"])
            for cell in r
        )
        assert table_imgs == 18


def test_vol2_tricky_chapters_and_inline_table_images():
    v2 = {c.chapter_id: c for c in discover_chapters(VOL2, 2)}
    with zipfile.ZipFile(VOL2) as z:
        # Ch 59 Hip has inline images inside table cells
        ch59 = parse_chapter(z, v2["V2_Ch59"])
        assert ch59["stats"]["table_count"] >= 22
        assert any(cell["images"] for t in ch59["tables"] for r in t["rows"] for cell in r)

        # Ch 82 Pediatric CHD has 40 tables & preserves Tetralogy of Fallot hierarchy
        ch82 = parse_chapter(z, v2["V2_Ch82"])
        assert ch82["stats"]["table_count"] >= 40
        assert any("Tetralogy of Fallot (TOF)" in c["heading_path"] and "Imaging Features:" in c["heading_path"] for c in ch82["chunks"])

        # Appendix Centres of Ossification preserves all plates
        app = parse_chapter(z, v2["V2_App_Ossification"])
        assert app["stats"]["figure_count"] == 8
