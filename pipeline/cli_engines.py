"""Resilient subprocess wrappers for OpenCode Go, OpenAI Codex, and Claude Max CLIs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

_CODEX_LOCK = threading.Lock()


def _resolve_exe(name: str) -> str:
    # Bypass .cmd batch wrappers on Windows when native .exe exists (avoids cmd.exe <>| parsing & orphan children)
    if name == "opencode":
        direct = Path.home() / "AppData" / "Roaming" / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
        if direct.exists():
            return str(direct)
    for candidate in (f"{name}.exe", f"{name}.cmd", name):
        found = shutil.which(candidate)
        if found:
            return found
    raise FileNotFoundError(f"CLI executable not found on PATH: {name}")


def _extract_json_blob(text: str) -> Any:
    """Parse JSON from raw text or fenced ```json blocks."""
    s = (text or "").strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", s, re.S)
    if m:
        return json.loads(m.group(1))
    # Fallback: first '{' to last '}'
    lo = s.find("{")
    hi = s.rfind("}")
    if lo != -1 and hi > lo:
        return json.loads(s[lo : hi + 1])
    raise ValueError(f"Could not extract JSON from response: {s[:250]}")


def run_opencode(
    prompt: str,
    model: str = "opencode-go/deepseek-v4.1-flash#max",
    files: list[Path] | None = None,
    timeout: int = 300,
) -> Any:
    """Invoke opencode.exe directly via stdin (with a clean short CLI trigger if --file is attached)."""
    exe = _resolve_exe("opencode")
    cmd = [exe, "run", "-m", model, "--format", "json", "--archived", "--standalone"]
    if files:
        for f in files:
            cmd.extend(["--file", str(f)])
        # Safe single-line CLI arg (no stdin + no JSON braces) matches verified 26s opencode.exe image behavior
        safe_line = re.sub(r"\s+", " ", prompt).replace("<", "less than ").replace(">", "greater than ").strip()
        cmd.append(safe_line)
        stdin_val = ""
    else:
        stdin_val = prompt

    env = {
        **os.environ,
        "OPENCODE_CONFIG_CONTENT": json.dumps({"mcp": {"servers": {"codegraph": {"disabled": True}, "browse": {"disabled": True}}}}),
    }
    proc = subprocess.run(
        cmd,
        input=stdin_val,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"OpenCode failed ({proc.returncode}): {proc.stderr[-600:]} | {proc.stdout[-600:]}")

    text_parts: list[str] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "text":
            t = ev.get("part", {}).get("text", "")
            if t:
                text_parts.append(t)

    combined = "\n".join(text_parts).strip()
    if not combined:
        raise RuntimeError(f"OpenCode returned no text output. Raw: {proc.stdout[:400]}")
    return _extract_json_blob(combined)


def run_codex(
    prompt: str,
    schema: dict[str, Any],
    reasoning_effort: str = "high",
    model: str | None = None,
    images: list[Path] | None = None,
    timeout: int = 240,
) -> Any:
    """Invoke Codex exec with native --output-schema and reasoning effort override."""
    exe = _resolve_exe("codex")
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        schema_path = td_path / "schema.json"
        out_path = td_path / "out.json"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")

        cmd = [
            exe,
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s",
            "read-only",
            "-c",
            f'model_reasoning_effort="{reasoning_effort}"',
            "--output-schema",
            str(schema_path),
            "-o",
            str(out_path),
        ]
        if model:
            cmd.extend(["-m", model])
        for im in images or []:
            cmd.extend(["-i", str(im)])
        cmd.append("-")

        with _CODEX_LOCK:
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"Codex failed ({proc.returncode}): {proc.stderr[-800:]} | {proc.stdout[-400:]}")
        if not out_path.exists():
            raise RuntimeError(f"Codex did not write output file. Stdout: {proc.stdout[:400]}")
        return _extract_json_blob(out_path.read_text(encoding="utf-8"))


def run_claude_sonnet(
    prompt: str,
    schema: dict[str, Any],
    effort: str = "xhigh",
    timeout: int = 240,
) -> Any:
    """Invoke Claude Max strictly on claude-sonnet-5-5 with native --json-schema."""
    exe = _resolve_exe("claude")
    cmd = [
        exe,
        "-p",
        "--model",
        "sonnet",
        "--effort",
        effort,
        "--tools",
        "",
        "--no-session-persistence",
        "--safe-mode",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--system-prompt",
        "You are a zero-hallucination radiology textbook JSON editor and verifier. Follow source grounding rules strictly and return valid schema JSON only.",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema),
    ]
    proc = subprocess.run(
        cmd,
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Claude failed ({proc.returncode}): {proc.stderr[-600:]} | {proc.stdout[-400:]}")
    payload = json.loads(proc.stdout)
    if payload.get("is_error"):
        raise RuntimeError(f"Claude error result: {payload}")
    if "structured_output" in payload:
        return payload["structured_output"]
    return _extract_json_blob(payload.get("result", ""))
