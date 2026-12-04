"""Phase 1 runner: deterministically extract Vol 1 + Vol 2 into verified JSON + WebP assets."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from epub_parser import build_css_heading_ranks, discover_chapters, parse_chapter

ROOT = Path(r"c:\Users\Admin\Desktop\Sutton")
VOL1_PATH = ROOT / "Sutton_Textbook_of_Radiology_and_Imaging_8th_Ed_Vol1_2023.epub"
VOL2_PATH = ROOT / "Sutton_Textbook_of_Radiology_and_Imaging_8th_Ed_Vol2_2023.epub"
DATA_DIR = ROOT / "data"
PARSED_DIR = DATA_DIR / "parsed"
CHAPTERS_DIR = PARSED_DIR / "chapters"
MEDIA_DIR = DATA_DIR / "media"


def main() -> None:
    CHAPTERS_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    chapters_index: list[dict] = []
    tables_manifest: list[dict] = []
    figures_manifest: list[dict] = []
    boxes_manifest: list[dict] = []
    totals = {
        "chapters": 0,
        "chunks": 0,
        "prose_words": 0,
        "table_count": 0,
        "table_words": 0,
        "figure_count": 0,
        "image_file_count": 0,
        "flowchart_count": 0,
        "caption_words": 0,
        "box_count": 0,
        "stripped_ref_words": 0,
        "cross_link_count": 0,
    }

    for vol, epub_path in [(1, VOL1_PATH), (2, VOL2_PATH)]:
        specs = discover_chapters(epub_path, vol)
        exported_cache: dict = {}
        with zipfile.ZipFile(epub_path, "r") as z:
            css_ranks = build_css_heading_ranks(z)
            for spec in specs:
                ch_data = parse_chapter(z, spec, media_root=MEDIA_DIR, exported_cache=exported_cache, css_ranks=css_ranks)
                ch_file = CHAPTERS_DIR / f"{spec.chapter_id}.json"
                ch_file.write_text(json.dumps(ch_data, ensure_ascii=False, indent=2), encoding="utf-8")

                chapters_index.append(
                    {
                        "chapter_id": ch_data["chapter_id"],
                        "volume": ch_data["volume"],
                        "chapter_num": ch_data["chapter_num"],
                        "title": ch_data["title"],
                        "section_id": ch_data["section_id"],
                        "section_title": ch_data["section_title"],
                        "tier": ch_data["tier"],
                        "file": f"chapters/{spec.chapter_id}.json",
                        "stats": ch_data["stats"],
                    }
                )
                for t in ch_data["tables"]:
                    tables_manifest.append(
                        {
                            "table_id": t["table_id"],
                            "chapter_id": t["chapter_id"],
                            "caption": t["caption"],
                            "heading_path": t["heading_path"],
                            "col_count": t["col_count"],
                            "row_count": t["row_count"],
                            "raw_word_count": t["raw_word_count"],
                        }
                    )
                for f in ch_data["figures"]:
                    figures_manifest.append(
                        {
                            "figure_id": f["figure_id"],
                            "chapter_id": f["chapter_id"],
                            "label": f["label"],
                            "is_flowchart": f["is_flowchart"],
                            "caption": f["caption"],
                            "heading_path": f["heading_path"],
                            "modalities": f["modalities"],
                            "images": f["images"],
                        }
                    )
                for b in ch_data["boxes"]:
                    boxes_manifest.append(
                        {
                            "box_id": b["box_id"],
                            "chapter_id": b["chapter_id"],
                            "label": b["label"],
                            "title": b["title"],
                            "item_count": len(b["items"]),
                            "table_ids": b["table_ids"],
                        }
                    )

                totals["chapters"] += 1
                for k, v in ch_data["stats"].items():
                    if k in totals:
                        totals[k] += v

    media_files = list(MEDIA_DIR.rglob("*.webp"))
    total_webp_mb = round(sum(p.stat().st_size for p in media_files) / (1024 * 1024), 2)

    audit = {
        "totals": totals,
        "webp_files_written": len(media_files),
        "webp_total_mb": total_webp_mb,
        "chapters_by_tier": {
            "tier_1": sum(1 for c in chapters_index if c["tier"] == 1),
            "tier_2": sum(1 for c in chapters_index if c["tier"] == 2),
            "tier_3": sum(1 for c in chapters_index if c["tier"] == 3),
        },
        "zero_table_or_low_caption_warnings": [
            c["chapter_id"]
            for c in chapters_index
            if c["stats"]["prose_words"] < 500
        ],
    }

    (PARSED_DIR / "chapters_index.json").write_text(json.dumps(chapters_index, ensure_ascii=False, indent=2), encoding="utf-8")
    (PARSED_DIR / "tables_manifest.json").write_text(json.dumps(tables_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (PARSED_DIR / "figures_manifest.json").write_text(json.dumps(figures_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (PARSED_DIR / "boxes_manifest.json").write_text(json.dumps(boxes_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (PARSED_DIR / "phase1_audit_report.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(audit, indent=2))


if __name__ == "__main__":
    main()
