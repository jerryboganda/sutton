"""Rebuild SQLite FTS5 Knowledge Base from verified Phase 3 cards and atomically sync to VPS."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_knowledge_base import DEFAULT_OUTPUT_DB, build_knowledge_base


def sync_kb(vps_host: str = "vps", remote_data_dir: str = "/opt/sutton/data") -> dict:
    summary = build_knowledge_base()
    local_db = Path(summary["output_db"])
    if not local_db.is_file():
        raise FileNotFoundError(f"Missing built KB: {local_db}")

    remote_tmp = f"{remote_data_dir}/sutton_kb.db.tmp"
    remote_dst = f"{remote_data_dir}/sutton_kb.db"

    subprocess.run(
        ["scp", "-o", "BatchMode=yes", str(local_db), f"{vps_host}:{remote_tmp}"],
        check=True,
    )
    subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            vps_host,
            f"chmod 644 {remote_tmp} && mv -f {remote_tmp} {remote_dst} && ls -lh {remote_dst}",
        ],
        check=True,
    )
    return summary


if __name__ == "__main__":
    print(json.dumps(sync_kb(), indent=2))
