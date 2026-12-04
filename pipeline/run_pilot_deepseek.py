"""Phase 2 synthesis runner for DeepSeek V4.1 Flash #max (OpenCode Go) with checkpointing & Gate-1 audit."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_engines import run_opencode
from prompts import build_synthesis_prompt
from schemas import STUDY_CARD_SCHEMA
from verifier import build_packet_source_map, verify_card_gate1

ROOT = Path(r"c:\Users\Admin\Desktop\Sutton")
PILOT_DIR = ROOT / "data" / "pilot"
PKT_DIR = PILOT_DIR / "packets"
CARDS_DIR = PILOT_DIR / "cards"

DEEPSEEK_CHAPTERS = ["V1_Ch12", "V2_Ch82"]


def _table_box_texts(packet: dict) -> list[str]:
    texts: list[str] = []
    for t in packet.get("attached_tables", []):
        texts.append(t.get("caption", ""))
        for r in t.get("headers", []) + t.get("rows", []):
            texts.extend(c.get("text", "") for c in r)
    for b in packet.get("attached_boxes", []):
        texts.append(b.get("title", ""))
        texts.extend(b.get("items", []))
    for f in packet.get("attached_figures", []):
        texts.append(f.get("caption", ""))
    return texts


def _synth_one(packet: dict, schema_str: str) -> tuple[str, dict]:
    pid = packet["packet_id"]
    out_file = CARDS_DIR / f"{pid}.json"
    if out_file.exists():
        return pid, json.loads(out_file.read_text(encoding="utf-8"))

    prompt = build_synthesis_prompt(packet, schema_json=schema_str)
    last_err = None
    card = None
    for attempt in range(2):
        try:
            card = run_opencode(prompt, model="opencode-go/deepseek-v4.1-flash#max", timeout=360)
            if isinstance(card, dict) and "bullets_with_provenance" in card:
                break
        except Exception as e:
            last_err = e
    if card is None:
        raise RuntimeError(f"{pid} failed: {last_err}")

    smap = build_packet_source_map(packet)
    g1 = verify_card_gate1(
        card,
        chunks_by_id=smap,
        topic_all_chunk_ids=set(smap.keys()),
    )
    rec = {
        "packet_id": pid,
        "chapter_id": packet["chapter_id"],
        "topic_title": packet["topic_title"],
        "writer_model": "opencode-go/deepseek-v4.1-flash#max",
        "card": card,
        "gate1": g1,
    }
    out_file.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return pid, rec


def main() -> None:
    CARDS_DIR.mkdir(parents=True, exist_ok=True)
    schema_str = json.dumps(STUDY_CARD_SCHEMA, indent=2)
    packets: list[dict] = []
    for cid in DEEPSEEK_CHAPTERS:
        packets.extend(json.loads((PKT_DIR / f"{cid}_packets.json").read_text(encoding="utf-8")))

    done = 0
    flagged = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        futs = {pool.submit(_synth_one, pkt, schema_str): pkt["packet_id"] for pkt in packets}
        for fut in as_completed(futs):
            pid = futs[fut]
            try:
                _, rec = fut.result()
                done += 1
                st = rec["gate1"]["status"]
                if st != "PASS":
                    flagged += 1
                print(f"[{done}/{len(packets)}] {pid} -> Gate1={st} (issues={rec['gate1']['issue_count']})", flush=True)
            except Exception as exc:
                print(f"[ERR] {pid}: {exc}", flush=True)
    print(f"DeepSeek synthesis finished: {done}/{len(packets)} | Gate1 flagged: {flagged}")


if __name__ == "__main__":
    main()
