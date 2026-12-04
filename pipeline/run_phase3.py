"""Phase 3 Strict 1-Screen synthesis, Gate 1+2 cross-audit, and Gate-3 tie-break pipeline."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_engines import run_claude_sonnet, run_codex, run_opencode
from prompts import build_gate2_audit_prompt, build_gate3_repair_prompt, build_synthesis_prompt
from schemas import AUDIT_VERDICT_SCHEMA, STUDY_CARD_SCHEMA
from topic_bundler import build_topic_packets
from verifier import build_packet_source_map, verify_card_gate1

ROOT = Path(r"c:\Users\Admin\Desktop\Sutton")
PARSED_CH = ROOT / "data" / "parsed" / "chapters"
P3_DIR = ROOT / "data" / "phase3"
PKT_DIR = P3_DIR / "packets"
CARDS_DIR = P3_DIR / "cards"
AUDIT_DIR = P3_DIR / "audits"
VERIFIED_DIR = P3_DIR / "verified"

DEEPSEEK_MODEL = "opencode-go/deepseek-v4.1-flash#max"
SONNET_MODEL = "claude-sonnet-5-5#xhigh"
CODEX_MODEL = "codex:gpt-6.2-sol#xhigh"

_OPENCODE_SEM = threading.Semaphore(3)
_SONNET_SEM = threading.Semaphore(4)


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def assign_writer(pkt_index: int, word_count: int = 0) -> str:
    """Route heavy packets (>=650w) to Sonnet 5.5 xhigh and split lighter packets (~2:1 DeepSeek/Sonnet) for ~50/50 overall balance without OpenCode timeouts."""
    if word_count >= 650 or pkt_index % 3 == 1:
        return "sonnet"
    return "deepseek"


def audit_family_for_writer(writer_model: str) -> str:
    """Return opposite-family auditor tag for strict cross-family Gate 2 verification."""
    w = writer_model.lower()
    if "deepseek" in w:
        return "sonnet"
    if "sonnet" in w or "claude" in w:
        return "deepseek"
    return "sonnet"


def _call_deepseek_json(prompt: str, required_keys: tuple[str, ...], timeout: int = 420) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            with _OPENCODE_SEM:
                out = run_opencode(prompt, model=DEEPSEEK_MODEL, timeout=timeout)
            if isinstance(out, dict) and all(k in out for k in required_keys):
                return out
            last_err = ValueError(f"Missing keys {required_keys} in DeepSeek output")
        except Exception as exc:
            last_err = exc
        if attempt == 0:
            time.sleep(12 if "429" in str(last_err) or "rate" in str(last_err).lower() else 3)
    raise RuntimeError(f"DeepSeek call failed: {last_err}")


def _call_sonnet_json(prompt: str, schema: dict[str, Any], timeout: int = 300) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            with _SONNET_SEM:
                return run_claude_sonnet(prompt, schema=schema, effort="xhigh", timeout=timeout)
        except Exception as exc:
            last_err = exc
        if attempt == 0:
            time.sleep(15 if "429" in str(last_err) or "rate" in str(last_err).lower() else 3)
    raise RuntimeError(f"Sonnet call failed: {last_err}")


def _process_packet(pkt: dict[str, Any], pkt_index: int, schema_str: str, audit_schema_str: str) -> dict[str, Any]:
    pid = pkt["packet_id"]
    vp = VERIFIED_DIR / f"{pid}.json"
    if vp.exists():
        existing = json.loads(vp.read_text(encoding="utf-8"))
        g1f = existing.get("gate1_repaired", existing.get("gate1", {}))
        g2f = existing.get("gate2_repaired", existing.get("gate2", {}))
        if g1f.get("status") == "PASS" and g2f.get("overall_status") == "PASS":
            return existing

    smap = build_packet_source_map(pkt)
    cp = CARDS_DIR / f"{pid}.json"
    if cp.exists():
        rec = json.loads(cp.read_text(encoding="utf-8"))
    else:
        writer = assign_writer(pkt_index, pkt.get("word_count", 0))
        if writer == "deepseek":
            prompt = build_synthesis_prompt(pkt, schema_json=schema_str)
            card = _call_deepseek_json(prompt, ("topic_title", "bullets_with_provenance", "flashcards"))
            wtag = DEEPSEEK_MODEL
        else:
            prompt = build_synthesis_prompt(pkt)
            card = _call_sonnet_json(prompt, STUDY_CARD_SCHEMA)
            wtag = SONNET_MODEL
        g1 = verify_card_gate1(card, chunks_by_id=smap, topic_all_chunk_ids=set(smap.keys()))
        rec = {
            "packet_id": pid,
            "chapter_id": pkt["chapter_id"],
            "topic_title": pkt["topic_title"],
            "writer_model": wtag,
            "card": card,
            "gate1": g1,
        }
        _write_json_atomic(cp, rec)
        print(f"[Synth {writer}] {pid} -> G1={g1['status']} (issues={g1['issue_count']})", flush=True)

    ap = AUDIT_DIR / f"{pid}_g2.json"
    if ap.exists():
        g2_rec = json.loads(ap.read_text(encoding="utf-8"))
    else:
        auditor = audit_family_for_writer(rec["writer_model"])
        if auditor == "sonnet":
            verdict = _call_sonnet_json(build_gate2_audit_prompt(pkt, rec["card"]), AUDIT_VERDICT_SCHEMA)
            atag = SONNET_MODEL
        else:
            verdict = _call_deepseek_json(
                build_gate2_audit_prompt(pkt, rec["card"], schema_json=audit_schema_str),
                ("overall_status", "claim_checks", "critical_issues"),
            )
            atag = DEEPSEEK_MODEL
        g2_rec = {"packet_id": pid, "audit_model": atag, "verdict": verdict}
        _write_json_atomic(ap, g2_rec)
        print(f"[Gate2 {auditor}] {pid} -> {verdict['overall_status']}", flush=True)

    cur_card = rec["card"]
    cur_g1 = rec["gate1"]
    cur_g2 = g2_rec["verdict"]
    repaired_by: str | None = None
    verified_by: str | None = None

    if vp.exists():
        prev = json.loads(vp.read_text(encoding="utf-8"))
        cur_card = prev["card"]
        cur_g1 = prev.get("gate1_repaired", prev["gate1"])
        cur_g2 = prev.get("gate2_repaired", prev["gate2"])
        repaired_by = prev.get("repair_model")
        verified_by = prev.get("reverify_model")

    # Round 1: opposite-family repair & cross-verify (zero Codex spend unless still disputed)
    if cur_g1["status"] != "PASS" or cur_g2["overall_status"] != "PASS":
        repairer = "sonnet" if "deepseek" in rec["writer_model"].lower() else "deepseek"
        r_prompt = build_gate3_repair_prompt(pkt, cur_card, cur_g1, cur_g2)
        if repairer == "sonnet":
            cur_card = _call_sonnet_json(r_prompt, STUDY_CARD_SCHEMA)
            repaired_by = SONNET_MODEL
            cur_g1 = verify_card_gate1(cur_card, chunks_by_id=smap, topic_all_chunk_ids=set(smap.keys()))
            cur_g2 = _call_deepseek_json(
                build_gate2_audit_prompt(pkt, cur_card, schema_json=audit_schema_str),
                ("overall_status", "claim_checks", "critical_issues"),
            )
            verified_by = DEEPSEEK_MODEL
        else:
            r_prompt_ds = f"{r_prompt}\nReturn ONLY raw JSON matching this schema:\n{schema_str}\n"
            cur_card = _call_deepseek_json(r_prompt_ds, ("topic_title", "bullets_with_provenance", "flashcards"))
            repaired_by = DEEPSEEK_MODEL
            cur_g1 = verify_card_gate1(cur_card, chunks_by_id=smap, topic_all_chunk_ids=set(smap.keys()))
            cur_g2 = _call_sonnet_json(build_gate2_audit_prompt(pkt, cur_card), AUDIT_VERDICT_SCHEMA)
            verified_by = SONNET_MODEL
        print(f"[Gate3 R1 {repairer}->{verified_by.split(':')[0]}] {pid} -> G1={cur_g1['status']} G2={cur_g2['overall_status']}", flush=True)

    # Round 2-3 (disputed cards only): Codex gpt-6.2-sol tie-breaker verification
    for tb_round in range(2):
        if cur_g1["status"] == "PASS" and cur_g2["overall_status"] == "PASS":
            break
        print(f"[Gate3 TieBreak {tb_round + 1} -> Sonnet+Codex] {pid}", flush=True)
        r_prompt = build_gate3_repair_prompt(pkt, cur_card, cur_g1, cur_g2)
        cur_card = _call_sonnet_json(r_prompt, STUDY_CARD_SCHEMA)
        repaired_by = SONNET_MODEL
        cur_g1 = verify_card_gate1(cur_card, chunks_by_id=smap, topic_all_chunk_ids=set(smap.keys()))
        cur_g2 = run_codex(
            build_gate2_audit_prompt(pkt, cur_card),
            schema=AUDIT_VERDICT_SCHEMA,
            reasoning_effort=("high" if tb_round == 0 else "xhigh"),
            timeout=240,
        )
        verified_by = CODEX_MODEL
        print(f"[Gate3 TieBreak {tb_round + 1} RESULT] {pid} -> G1={cur_g1['status']} G2={cur_g2['overall_status']}", flush=True)

    out_rec = {
        **rec,
        "gate2": g2_rec["verdict"],
        "gate2_model": g2_rec["audit_model"],
        "attached_tables": pkt.get("attached_tables", []),
        "attached_boxes": pkt.get("attached_boxes", []),
        "attached_figures": pkt.get("attached_figures", []),
    }
    if repaired_by:
        out_rec["card"] = cur_card
        out_rec["gate1_repaired"] = cur_g1
        out_rec["gate2_repaired"] = cur_g2
        out_rec["repair_model"] = repaired_by
        out_rec["reverify_model"] = verified_by
    _write_json_atomic(vp, out_rec)
    return out_rec


def load_or_build_packets(chapters: list[str] | None, tiers: list[int] | None) -> list[dict[str, Any]]:
    PKT_DIR.mkdir(parents=True, exist_ok=True)
    packets: list[dict[str, Any]] = []
    for ch_path in sorted(PARSED_CH.glob("*.json")):
        cid = ch_path.stem
        if chapters and cid not in chapters:
            continue
        ch = json.loads(ch_path.read_text(encoding="utf-8"))
        if tiers and ch["tier"] not in tiers:
            continue
        pf = PKT_DIR / f"{cid}_packets.json"
        if pf.exists():
            pkts = json.loads(pf.read_text(encoding="utf-8"))
        else:
            pkts = build_topic_packets(ch)
            _write_json_atomic(pf, pkts)
        packets.extend(pkts)
    # Process Tier 1 high-yield exam chapters first, then Tier 2 and Tier 3
    packets.sort(key=lambda p: (p.get("tier", 9), p["chapter_id"], p["packet_id"]))
    return packets


def summarize_phase3(packets: list[dict[str, Any]]) -> dict[str, Any]:
    raw_prose = raw_total = card_lists = viva_words = flashcards = passed = 0
    flagged: list[str] = []
    missing: list[str] = []
    for pkt in packets:
        pid = pkt["packet_id"]
        vp = VERIFIED_DIR / f"{pid}.json"
        if not vp.exists():
            missing.append(pid)
            continue
        out = json.loads(vp.read_text(encoding="utf-8"))
        g1 = out.get("gate1_repaired", out.get("gate1", {}))
        g2 = out.get("gate2_repaired", out.get("gate2", {}))
        if g1.get("status") == "PASS" and g2.get("overall_status") == "PASS":
            passed += 1
        else:
            flagged.append(pid)
        raw_prose += pkt["word_count"]
        t_words = sum(len(c.get("text", "").split()) for t in pkt.get("attached_tables", []) for r in t.get("headers", []) + t.get("rows", []) for c in r)
        b_words = sum(len(it.split()) for b in pkt.get("attached_boxes", []) for it in b.get("items", []))
        f_words = sum(len(fg.get("caption", "").split()) for fg in pkt.get("attached_figures", []))
        raw_total += pkt["word_count"] + t_words + b_words + f_words
        cd = out["card"]
        viva_words += len(cd["toacs_viva_script"].split())
        card_lists += sum(
            len(x.split())
            for x in [cd["core_pattern"], cd["modality_of_choice"], cd["next_best_step"]]
            + cd["key_imaging_findings"]
            + cd["top_differentials"]
            + cd["cutoffs_and_staging"]
            + cd["pitfalls_and_contraindications"]
        )
        flashcards += len(cd.get("flashcards", []))
    total_card = card_lists + viva_words
    return {
        "total_packets": len(packets),
        "published_cards": len(packets) - len(missing),
        "passed_cards": passed,
        "flagged_cards": flagged,
        "missing_cards": missing,
        "total_flashcards": flashcards,
        "raw_prose_words": raw_prose,
        "raw_total_incl_tbl_box_cap": raw_total,
        "card_lists_plus_core_words": card_lists,
        "viva_script_words": viva_words,
        "total_card_words": total_card,
        "compression_vs_prose_pct": round(100 * (1 - total_card / max(1, raw_prose)), 1),
        "compression_vs_total_source_pct": round(100 * (1 - total_card / max(1, raw_total)), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chapters", nargs="*", help="Chapter IDs (e.g., V1_Ch05)")
    ap.add_argument("--tiers", nargs="*", type=int, help="Exam tiers (1 2 3)")
    ap.add_argument("--workers", type=int, default=4, help="Concurrent packet pipeline workers")
    ap.add_argument("--report-name", default="phase3_report.json")
    args = ap.parse_args()

    packets = load_or_build_packets(args.chapters, args.tiers)
    schema_str = json.dumps(STUDY_CARD_SCHEMA, indent=2)
    audit_schema_str = json.dumps(AUDIT_VERDICT_SCHEMA, indent=2)
    print(f"Phase 3 processing {len(packets)} packets (workers={args.workers})", flush=True)

    done = errs = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(_process_packet, pkt, idx, schema_str, audit_schema_str): pkt["packet_id"]
            for idx, pkt in enumerate(packets)
        }
        for fut in as_completed(futs):
            pid = futs[fut]
            try:
                fut.result()
            except Exception as exc:
                errs += 1
                print(f"[Phase3 ERR] {pid}: {exc}", flush=True)
            done += 1
            if done % 25 == 0 or done == len(packets):
                print(f"[PROGRESS] {done}/{len(packets)} completed | errs={errs}", flush=True)

    summary = summarize_phase3(packets)
    _write_json_atomic(P3_DIR / args.report_name, summary)
    print("PHASE 3 SUMMARY:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
