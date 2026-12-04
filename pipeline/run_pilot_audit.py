"""Gate-1 parity check on all cards, Codex Gate-2 cross-audit for Gemini cards, and Gate-3 Sonnet 5.5 / Codex xhigh repair."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_engines import run_claude_sonnet, run_codex
from prompts import build_flowchart_audit_prompt, build_gate2_audit_prompt, build_gate3_repair_prompt
from schemas import AUDIT_VERDICT_SCHEMA, FLOWCHART_OCR_SCHEMA, STUDY_CARD_SCHEMA
from verifier import build_packet_source_map, verify_card_gate1

ROOT = Path(r"c:\Users\Admin\Desktop\Sutton")
PILOT_DIR = ROOT / "data" / "pilot"
PKT_DIR = PILOT_DIR / "packets"
CARDS_DIR = PILOT_DIR / "cards"
AUDIT_DIR = PILOT_DIR / "audits"
VERIFIED_DIR = PILOT_DIR / "verified"
FC_DIR = PILOT_DIR / "flowcharts"
MEDIA = ROOT / "data" / "media"

GEMINI_CHAPTERS = ["V1_Ch05", "V1_Ch40", "V2_Ch78"]
ALL_CHAPTERS = ["V1_Ch05", "V1_Ch12", "V1_Ch40", "V2_Ch78", "V2_Ch82"]


def _extra_texts(packet: dict) -> list[str]:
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


def _load_packets() -> dict[str, dict]:
    pkts: dict[str, dict] = {}
    for cid in ALL_CHAPTERS:
        for p in json.loads((PKT_DIR / f"{cid}_packets.json").read_text(encoding="utf-8")):
            pkts[p["packet_id"]] = p
    return pkts


def run_gate1_all(pkts: dict[str, dict]) -> dict[str, dict]:
    reports: dict[str, dict] = {}
    for pid, pkt in pkts.items():
        cp = CARDS_DIR / f"{pid}.json"
        if not cp.exists():
            continue
        rec = json.loads(cp.read_text(encoding="utf-8"))
        smap = build_packet_source_map(pkt)
        g1 = verify_card_gate1(
            rec["card"],
            chunks_by_id=smap,
            topic_all_chunk_ids=set(smap.keys()),
        )
        rec["gate1"] = g1
        cp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        reports[pid] = g1
    return reports


def _run_gate2_batch(
    pkts: dict[str, dict],
    writer_ok: Any,
    audit_model_tag: str,
    auditor_fn: Any,
    label: str,
    max_workers: int = 3,
) -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    todo = []
    for pid, pkt in pkts.items():
        cp = CARDS_DIR / f"{pid}.json"
        ap = AUDIT_DIR / f"{pid}_g2.json"
        if not cp.exists() or ap.exists():
            continue
        rec = json.loads(cp.read_text(encoding="utf-8"))
        if not writer_ok(rec.get("writer_model", "").lower()):
            continue
        todo.append((pkt, rec))

    def audit_one(pair):
        pkt, rec = pair
        prompt = build_gate2_audit_prompt(pkt, rec["card"])
        verdict = auditor_fn(prompt)
        out = {"packet_id": pkt["packet_id"], "audit_model": audit_model_tag, "verdict": verdict}
        ap_final = AUDIT_DIR / f"{pkt['packet_id']}_g2.json"
        ap_tmp = AUDIT_DIR / f".{pkt['packet_id']}_g2.tmp"
        ap_tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        ap_tmp.replace(ap_final)
        return pkt["packet_id"], verdict["overall_status"]

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(audit_one, pair): pair[0]["packet_id"] for pair in todo}
        for fut in as_completed(futs):
            pid = futs[fut]
            try:
                _, st = fut.result()
                print(f"[{label}] {pid} -> {st}", flush=True)
            except Exception as exc:
                print(f"[{label} ERR] {pid}: {exc}", flush=True)


def run_codex_gate2(pkts: dict[str, dict]) -> None:
    # Cross-family rule: Codex audits cards written by Gemini (never its own cards)
    _run_gate2_batch(
        pkts,
        writer_ok=lambda w: "gemini" in w,
        audit_model_tag="codex:gpt-6.2-sol#high",
        auditor_fn=lambda p: run_codex(p, schema=AUDIT_VERDICT_SCHEMA, reasoning_effort="high", timeout=300),
        label="Gate2 Codex",
    )


def run_sonnet_gate2(pkts: dict[str, dict]) -> None:
    # Cross-family rule: Claude Sonnet 5.5 xhigh replaces Gemini 4 Hydrogen to audit DeepSeek cards
    _run_gate2_batch(
        pkts,
        writer_ok=lambda w: "deepseek" in w,
        audit_model_tag="claude-sonnet-5-5#xhigh",
        auditor_fn=lambda p: run_claude_sonnet(p, schema=AUDIT_VERDICT_SCHEMA, effort="xhigh", timeout=300),
        label="Gate2 Sonnet",
    )


def _verify_and_publish_one(pid: str, pkt: dict) -> tuple[str, dict | None]:
    """Repair one card via Claude Sonnet 5.5 xhigh (up to 2 rounds) and re-audit via Codex xhigh."""
    cp = CARDS_DIR / f"{pid}.json"
    ap = AUDIT_DIR / f"{pid}_g2.json"
    vp = VERIFIED_DIR / f"{pid}.json"
    if not cp.exists() or not ap.exists():
        return pid, None

    rec = json.loads(cp.read_text(encoding="utf-8"))
    g1 = rec.get("gate1", {"status": "FLAGGED", "issues": ["missing gate1"]})
    g2 = json.loads(ap.read_text(encoding="utf-8"))["verdict"]
    if vp.exists():
        existing = json.loads(vp.read_text(encoding="utf-8"))
        g1_fin = existing.get("gate1_repaired", existing.get("gate1", {}))
        g2_fin = existing.get("gate2_repaired", existing.get("gate2", {}))
        if g1_fin.get("status") == "PASS" and g2_fin.get("overall_status") == "PASS":
            return pid, existing
        # Resume partial repair from latest checkpointed card instead of restarting from draft
        cur_card, cur_g1, cur_g2 = existing["card"], g1_fin, g2_fin
        repaired_flag = "repair_model" in existing
    else:
        cur_card, cur_g1, cur_g2 = rec["card"], g1, g2
        repaired_flag = False
    smap = build_packet_source_map(pkt)

    for round_idx in range(3):
        if cur_g1["status"] == "PASS" and cur_g2["overall_status"] == "PASS":
            break
        repaired_flag = True
        print(
            f"[Gate3 R{round_idx + 1} -> Sonnet 5.5 xhigh] {pid} | G1={cur_g1['status']} G2={cur_g2['overall_status']}",
            flush=True,
        )
        r_prompt = build_gate3_repair_prompt(pkt, cur_card, cur_g1, cur_g2)
        cur_card = run_claude_sonnet(r_prompt, schema=STUDY_CARD_SCHEMA, effort="xhigh", timeout=300)
        cur_g1 = verify_card_gate1(cur_card, chunks_by_id=smap, topic_all_chunk_ids=set(smap.keys()))
        cur_g2 = run_codex(
            build_gate2_audit_prompt(pkt, cur_card),
            schema=AUDIT_VERDICT_SCHEMA,
            reasoning_effort=("high" if round_idx == 0 else "xhigh"),
            timeout=240,
        )
        print(
            f"[Gate3 R{round_idx + 1} RESULT] {pid} -> G1={cur_g1['status']} G2={cur_g2['overall_status']}",
            flush=True,
        )

    out_rec = {
        **rec,
        "gate2": g2,
        "attached_tables": pkt.get("attached_tables", []),
        "attached_boxes": pkt.get("attached_boxes", []),
        "attached_figures": pkt.get("attached_figures", []),
    }
    if repaired_flag:
        out_rec["card"] = cur_card
        out_rec["gate1_repaired"] = cur_g1
        out_rec["gate2_repaired"] = cur_g2
        out_rec["repair_model"] = "claude-sonnet-5-5#xhigh"
    vp.write_text(json.dumps(out_rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return pid, out_rec


def run_gate3_repairs_and_publish(pkts: dict[str, dict]) -> dict:
    VERIFIED_DIR.mkdir(parents=True, exist_ok=True)
    repaired = 0
    still_flagged: list[str] = []
    missing_inputs: list[str] = []
    published = 0
    total_raw_words = 0
    total_card_words = 0

    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(_verify_and_publish_one, pid, pkt): pid for pid, pkt in pkts.items()}
        for fut in as_completed(futs):
            pid = futs[fut]
            try:
                _, out_rec = fut.result()
                if out_rec is None:
                    missing_inputs.append(pid)
                    print(f"[Gate3 SKIP] {pid}: missing card or Gate-2 audit", flush=True)
                else:
                    results[pid] = out_rec
            except Exception as exc:
                missing_inputs.append(pid)
                print(f"[Gate3 ERR] {pid}: {exc}", flush=True)

    for pid, pkt in pkts.items():
        out_rec = results.get(pid)
        if not out_rec:
            continue
        published += 1
        if "repair_model" in out_rec:
            repaired += 1
        g1_fin = out_rec.get("gate1_repaired", out_rec.get("gate1", {}))
        g2_fin = out_rec.get("gate2_repaired", out_rec.get("gate2", {}))
        if g1_fin.get("status") != "PASS" or g2_fin.get("overall_status") != "PASS":
            still_flagged.append(pid)
        total_raw_words += pkt["word_count"]
        c = out_rec["card"]
        card_txt = " ".join(
            [c["core_pattern"], c["modality_of_choice"], c["next_best_step"], c["toacs_viva_script"]]
            + c["key_imaging_findings"]
            + c["top_differentials"]
            + c["cutoffs_and_staging"]
            + c["pitfalls_and_contraindications"]
        )
        total_card_words += len(card_txt.split())

    summary = {
        "total_packets": len(pkts),
        "published_cards": published,
        "missing_inputs": missing_inputs,
        "gate3_repaired": repaired,
        "still_flagged_after_repair": still_flagged,
        "raw_prose_words": total_raw_words,
        "condensed_study_words": total_card_words,
        "compression_ratio_pct": round(100 * (1 - total_card_words / max(1, total_raw_words)), 1),
    }
    (PILOT_DIR / "pilot_audit_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def repair_flagged_flowcharts() -> dict:
    """Repair any Flowchart OCR flagged NEEDS_REVISION using Codex gpt-6.2-sol xhigh directly against the image."""
    repaired = []
    passed = 0
    for fpath in sorted(FC_DIR.glob("V*.json")):
        rec = json.loads(fpath.read_text(encoding="utf-8"))
        cur_audit = rec.get("audit_repaired", rec["audit"])
        if cur_audit["overall_status"] == "PASS":
            passed += 1
            continue
        img_path = MEDIA / rec["media_rel"]
        prev_audit = rec.get("audit_repaired", rec["audit"])
        prev_ocr = rec.get("ocr_repaired", rec["ocr"])
        prompt = (
            f"Repair this Flowchart OCR JSON strictly against the attached medical flowchart image ({rec['label']}: {rec['caption']}).\n"
            f"Fix EVERY issue listed below:\n{json.dumps(prev_audit['critical_issues'], indent=2)}\n\n"
            f"Prior OCR JSON:\n{json.dumps(prev_ocr, ensure_ascii=False, indent=2)}\n"
            "Ensure every box, branch arrow, cutoff, and abbreviation matches the image verbatim."
        )
        fixed_ocr = run_codex(prompt, schema=FLOWCHART_OCR_SCHEMA, reasoning_effort="xhigh", images=[img_path], timeout=240)
        fixed_ocr["figure_id"] = rec["figure_id"]
        fixed_ocr["label"] = rec["label"]
        recheck = run_codex(
            build_flowchart_audit_prompt(rec, fixed_ocr),
            schema=AUDIT_VERDICT_SCHEMA,
            reasoning_effort="xhigh",
            images=[img_path],
            timeout=180,
        )
        rec["ocr_repaired"] = fixed_ocr
        rec["audit_repaired"] = recheck
        rec["repair_model"] = "codex:gpt-6.2-sol#xhigh"
        fpath.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        repaired.append((rec["figure_id"], recheck["overall_status"]))
        if recheck["overall_status"] == "PASS":
            passed += 1
        print(f"[FC Repair] {rec['figure_id']} -> {recheck['overall_status']}", flush=True)
    return {"passed_flowcharts": passed, "repaired": repaired}


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    packets = _load_packets()
    if mode in ("gate1_codex", "all"):
        g1 = run_gate1_all(packets)
        g1_fail = sum(1 for v in g1.values() if v["status"] != "PASS")
        print(f"Gate 1 complete: {len(g1)} cards checked | {g1_fail} flagged", flush=True)
        run_codex_gate2(packets)
    if mode in ("gate2_sonnet", "all"):
        run_sonnet_gate2(packets)
    if mode == "flowcharts_repair":
        print("FLOWCHART REPAIR:", json.dumps(repair_flagged_flowcharts(), indent=2), flush=True)
    if mode == "test_gate3":
        pid = sys.argv[2] if len(sys.argv) > 2 else "V1_Ch40_P001"
        VERIFIED_DIR.mkdir(parents=True, exist_ok=True)
        _, out_rec = _verify_and_publish_one(pid, packets[pid])
        print("TEST_GATE3:", pid, "repaired=", bool(out_rec and "repair_model" in out_rec), "g1=", (out_rec or {}).get("gate1_repaired", {}).get("status"), "g2=", (out_rec or {}).get("gate2_repaired", {}).get("overall_status"), flush=True)
    if mode in ("gate3_cards", "gate3", "all"):
        res = run_gate3_repairs_and_publish(packets)
        if mode in ("gate3", "all"):
            res["flowcharts"] = repair_flagged_flowcharts()
        (PILOT_DIR / "pilot_audit_report.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        print("PILOT FINAL SUMMARY:", json.dumps(res, indent=2), flush=True)
