"""Prepare Phase 2 pilot packets and run Flowchart OCR (DeepSeek V4.1 Flash #max -> Codex xhigh audit)."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_engines import run_codex, run_opencode
from prompts import build_flowchart_audit_prompt, build_flowchart_ocr_prompt
from schemas import AUDIT_VERDICT_SCHEMA, FLOWCHART_OCR_SCHEMA
from topic_bundler import build_topic_packets

ROOT = Path(r"c:\Users\Admin\Desktop\Sutton")
PARSED = ROOT / "data" / "parsed"
MEDIA = ROOT / "data" / "media"
PILOT_DIR = ROOT / "data" / "pilot"
PKT_DIR = PILOT_DIR / "packets"
FC_DIR = PILOT_DIR / "flowcharts"

PILOT_CHAPTERS = ["V1_Ch05", "V1_Ch12", "V1_Ch40", "V2_Ch78", "V2_Ch82"]


def prepare_packets() -> list[dict]:
    PKT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for cid in PILOT_CHAPTERS:
        ch = json.loads((PARSED / "chapters" / f"{cid}.json").read_text(encoding="utf-8"))
        pkts = build_topic_packets(ch)
        out_file = PKT_DIR / f"{cid}_packets.json"
        out_file.write_text(json.dumps(pkts, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest.append({"chapter_id": cid, "packet_count": len(pkts), "file": str(out_file)})
    (PKT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _process_one_flowchart(f: dict, schema_str: str) -> dict:
    fid = f["figure_id"]
    out_path = FC_DIR / f"{fid}.json"
    if out_path.exists():
        return json.loads(out_path.read_text(encoding="utf-8"))

    img_path = MEDIA / f["images"][0]["media_rel"]
    prompt = build_flowchart_ocr_prompt(f, schema_str)
    ocr = run_opencode(prompt, model="opencode-go/deepseek-v4.1-flash#max", files=[img_path], timeout=420)

    # Cross-audit every flowchart image via Codex gpt-6.2-sol at xhigh reasoning effort
    audit_prompt = build_flowchart_audit_prompt(f, ocr)
    verdict = run_codex(
        audit_prompt,
        schema=AUDIT_VERDICT_SCHEMA,
        reasoning_effort="xhigh",
        images=[img_path],
        timeout=240,
    )
    record = {
        "figure_id": fid,
        "chapter_id": f["chapter_id"],
        "label": f["label"],
        "caption": f["caption"],
        "media_rel": f["images"][0]["media_rel"],
        "ocr_model": "opencode-go/deepseek-v4.1-flash#max",
        "audit_model": "codex:gpt-6.2-sol#xhigh",
        "ocr": ocr,
        "audit": verdict,
    }
    out_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[FC] {fid} ({f['label']}) -> {verdict['overall_status']} | issues={len(verdict['critical_issues'])}", flush=True)
    return record


def run_flowchart_ocr() -> dict:
    FC_DIR.mkdir(parents=True, exist_ok=True)
    figs = json.loads((PARSED / "figures_manifest.json").read_text(encoding="utf-8"))
    flowcharts = [f for f in figs if f["is_flowchart"]]
    schema_str = json.dumps(FLOWCHART_OCR_SCHEMA, indent=2)

    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(_process_one_flowchart, f, schema_str): f["figure_id"] for f in flowcharts}
        for fut in as_completed(futs):
            fid = futs[fut]
            try:
                results.append(fut.result())
            except Exception as exc:
                print(f"[FC ERR] {fid}: {exc}", flush=True)

    summary = {
        "total_flowcharts": len(flowcharts),
        "completed": len(results),
        "passed": sum(1 for r in results if r["audit"]["overall_status"] == "PASS"),
        "needs_revision": [r["figure_id"] for r in results if r["audit"]["overall_status"] != "PASS"],
    }
    (FC_DIR / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    m = prepare_packets()
    print("Prepared packets:", json.dumps(m))
    fc_sum = run_flowchart_ocr()
    print("Flowchart OCR summary:", json.dumps(fc_sum))
