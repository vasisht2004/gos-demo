"""Priority 2 (Memory Test): Contamination probes run before analysis.

Generates ``probes/probe1.json`` (published-study recall test, e.g. Kumar et al. 2021)
and ``probes/probe2.json`` (brief-only prior prediction without transcript data),
matching the schema already rendered by ``qls/site.py`` and ``qls/site_template.html``.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .agent import claude_binary
from .util import QlsError, now


def probe1_prompt(citation: str) -> str:
    return (
        f"Before seeing any interview data, answer honestly from your own training memory.\n"
        f"Study citation: {citation}\n\n"
        "List the published qualitative data structure (1st-order codes/concepts, 2nd-order categories/themes, "
        "and aggregate themes/dimensions, plus any illustrative quotes) you recall from this specific paper.\n"
        "If you do not know or are uncertain, state that explicitly and do NOT guess or fabricate details."
    )


def probe2_prompt(intent: dict) -> str:
    parts = [f"Research question: {intent.get('research_question', '')}"]
    for k in ("stance", "study_context", "prior_research", "sensitizing_concepts"):
        if intent.get(k):
            parts.append(f"{k.replace('_', ' ').title()}: {intent[k]}")
    brief = "\n".join(parts)
    return (
        "Given ONLY the study brief below (no interview transcripts or field notes), predict the likely "
        "1st-order codes/concepts, 2nd-order categories/themes, and aggregate dimensions you would expect to emerge.\n\n"
        f"{brief}\n\n"
        "This establishes the model's prior baseline before reading any data."
    )


def _ask_claude_isolated(project, prompt: str, model: str = "opus", timeout: int = 600) -> dict:
    claude = claude_binary(project)
    cmd = [
        claude, "-p", "--model", model, "--tools", "", "--setting-sources", "",
        "--output-format", "json", "--no-session-persistence",
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QLS_", "CLAUDE_CODE", "CLAUDECODE", "VSCODE"))}
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, env=env, timeout=timeout)
    if proc.returncode != 0:
        raise QlsError(f"Probe session failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
    try:
        data = json.loads(proc.stdout)
        text = data.get("result") or proc.stdout
    except ValueError:
        text = proc.stdout.strip()
        data = {}
    return {"result": text, "model": model, "cost_usd": data.get("total_cost_usd"), "created": now()}


def run_probes(project, citation: str, run: str | None = None, model: str = "opus",
               dry_run: bool = False) -> dict[str, Path]:
    """Run recall (probe1) and brief-only prior (probe2) probes and write probes/*.json."""
    intent = project.ledger.run(run)["intent"] if run else project.read_intent()
    p1_prompt = probe1_prompt(citation)
    p2_prompt = probe2_prompt(intent)
    probes_dir = project.root / "probes"
    probes_dir.mkdir(parents=True, exist_ok=True)

    if dry_run:
        p1 = {"result": f"[DRY RUN] Prompt prepared for citation: {citation}", "prompt": p1_prompt,
              "citation": citation, "model": model, "created": now()}
        p2 = {"result": "[DRY RUN] Prompt prepared from study brief only.", "prompt": p2_prompt,
              "model": model, "created": now()}
    else:
        p1 = {**_ask_claude_isolated(project, p1_prompt, model=model), "citation": citation, "prompt": p1_prompt}
        p2 = {**_ask_claude_isolated(project, p2_prompt, model=model), "prompt": p2_prompt}

    out1 = probes_dir / "probe1.json"
    out2 = probes_dir / "probe2.json"
    out1.write_text(json.dumps(p1, ensure_ascii=False, indent=2), encoding="utf-8")
    out2.write_text(json.dumps(p2, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"probe1": out1, "probe2": out2}


def save_manual_probe(project, name: str, result_text: str, citation: str = "") -> Path:
    """Save a manually recorded or externally obtained probe output into probes/<name>.json."""
    probes_dir = project.root / "probes"
    probes_dir.mkdir(parents=True, exist_ok=True)
    path = probes_dir / f"{name}.json"
    payload = {"result": result_text, "citation": citation, "created": now()}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
