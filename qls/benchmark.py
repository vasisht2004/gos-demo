"""Priority 2: Evaluate a GOS run against a published paper's Appendix (e.g. Kumar et al. 2021).

Accepts a reference Appendix B.5 structure (quote -> code -> category -> theme)
and scores the agent's output at every level:
1. Evidence / Quote recall & precision (via character/segment grounding)
2. Code (1st-order), Category (2nd-order), and Theme (aggregate) label/meaning alignment
3. Structural partition agreement (ARI / NMI / pairF1 on matched segments)
4. Optional inclusion of memory/prior probe outputs from ``probes/``
"""

from __future__ import annotations

import html
import json
import os
import subprocess
from pathlib import Path

import yaml
from rapidfuzz import fuzz

from .analysis import compare_groups, partition_scores
from .grounding import locate
from .report import _leaves, build as build_report
from .util import QlsError


def load_gold(path: str | Path) -> dict:
    """Load gold reference YAML/JSON in nested or flat Appendix B.5 format.

    Normalized output:
      {"citation": str, "items": [{"quote": str, "source": str|None, "code": str, "category": str, "theme": str}]}
    """
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise QlsError(f"{path}: expected a mapping with 'items' or 'themes'.")
    items: list[dict] = []
    if "items" in raw and isinstance(raw["items"], list):
        for x in raw["items"]:
            items.append({
                "quote": str(x.get("quote") or "").strip(),
                "source": x.get("source"),
                "code": str(x.get("code") or x.get("concept") or "").strip(),
                "category": str(x.get("category") or x.get("theme_2nd") or "").strip(),
                "theme": str(x.get("theme") or x.get("dimension") or "").strip(),
            })
    else:
        for th in raw.get("themes") or raw.get("dimensions") or []:
            th_name = str(th.get("label") or th.get("name") or "").strip()
            for cat in th.get("categories") or th.get("subthemes") or []:
                cat_name = str(cat.get("label") or cat.get("name") or "").strip()
                for cd in cat.get("codes") or cat.get("concepts") or []:
                    cd_name = str(cd.get("label") or cd.get("name") or "").strip()
                    quotes = cd.get("quotes") or [""]
                    for q in quotes:
                        q_txt = q.get("text", "") if isinstance(q, dict) else str(q)
                        q_src = q.get("source") if isinstance(q, dict) else None
                        items.append({
                            "quote": q_txt.strip(),
                            "source": q_src,
                            "code": cd_name,
                            "category": cat_name,
                            "theme": th_name,
                        })
    if not items:
        raise QlsError(f"{path}: no gold items found.")
    return {"citation": str(raw.get("citation") or ""), "items": items}


def _lexical_best(gold_label: str, candidates: list[dict]) -> dict | None:
    if not candidates:
        return None
    best, best_score = None, -1.0
    for c in candidates:
        hay = f"{c['label']} {c.get('description') or ''}".strip()
        s1 = fuzz.token_set_ratio(gold_label.lower(), (c["label"] or "").lower())
        s2 = fuzz.token_set_ratio(gold_label.lower(), hay.lower())
        score = round(0.7 * s1 + 0.3 * s2, 1)
        if score > best_score:
            best_score = score
            best = {"id": c["id"], "label": c["label"], "score": score,
                    "verdict": "match" if score >= 75 else ("partial" if score >= 50 else "miss")}
    return best


def _claude_judge(project, level_name: str, gold_labels: list[str], candidates: list[dict],
                  model: str = "sonnet") -> dict[str, dict] | None:
    """Optional semantic alignment judge using isolated Claude CLI; falls back to None on failure."""
    from .agent import claude_binary

    try:
        claude = claude_binary(project)
    except QlsError:
        return None
    cand_lines = "\n".join(f"- {c['id']}: {c['label']} — {c.get('description') or ''}" for c in candidates)
    gold_lines = "\n".join(f"- {g}" for g in gold_labels)
    prompt = (
        f"Score semantic alignment between GOLD {level_name}s from a published paper and AGENT {level_name}s.\n"
        "Return ONLY valid JSON: {\"matches\": [{\"gold\": \"...\", \"agent_id\": \"...\" or null, "
        "\"score\": 0-100, \"verdict\": \"match|partial|miss\", \"rationale\": \"one short sentence\"}]}.\n\n"
        f"GOLD {level_name}s:\n{gold_lines}\n\nAGENT {level_name}s:\n{cand_lines}"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QLS_", "CLAUDE_CODE", "CLAUDECODE", "VSCODE"))}
    proc = subprocess.run([claude, "-p", "--model", model, "--tools", "", "--setting-sources", "",
                           "--output-format", "json", "--no-session-persistence"],
                          input=prompt, capture_output=True, text=True, env=env, timeout=300)
    if proc.returncode != 0:
        return None
    try:
        raw = json.loads(proc.stdout).get("result") or proc.stdout
        start, end = raw.find("{"), raw.rfind("}")
        parsed = json.loads(raw[start:end + 1])
        by_id = {c["id"]: c for c in candidates}
        out = {}
        for m in parsed.get("matches", []):
            aid = m.get("agent_id")
            out[m["gold"]] = {
                "id": aid,
                "label": by_id.get(aid, {}).get("label", ""),
                "score": float(m.get("score", 0)),
                "verdict": m.get("verdict", "miss"),
                "rationale": m.get("rationale", ""),
            }
        return out
    except Exception:
        return None


def _collect_agent_levels(rep: dict) -> tuple[dict[str, list[dict]], list[dict]]:
    """Flatten report tree into level -> nodes and list of agent quotes."""
    levels = rep["levels"]
    by_lvl: dict[str, list[dict]] = {lv: [] for lv in levels}
    agent_quotes: list[dict] = []
    seen_ids: set[str] = set()

    def walk(node: dict) -> None:
        if node["id"] not in seen_ids:
            seen_ids.add(node["id"])
            by_lvl.setdefault(node["type"], []).append(node)
        for q in node.get("quotes", []):
            agent_quotes.append({**q, "code_id": node["id"], "code_label": node["label"]})
        for ch in node.get("children", []):
            walk(ch)

    for top in rep["tree"]:
        walk(top)
    for ns in rep.get("unplaced", {}).values():
        for n in ns:
            walk(n)
    return by_lvl, agent_quotes


def evaluate_report(rep: dict, gold: dict, probes: dict[str, str] | None = None,
                    judge_fn=None) -> dict:
    """Score one run's report dict against gold Appendix B.5 items."""
    levels = rep["levels"]  # bottom-up: e.g. ["concept", "theme", "dimension"]
    by_lvl, agent_quotes = _collect_agent_levels(rep)

    # 1. Quote / evidence matching
    gold_quotes = [it for it in gold["items"] if it["quote"]]
    matched_gold = 0
    matched_agent_qids: set[str] = set()
    quote_rows = []
    gold_seg_map: dict[str, dict[str, set]] = {lv: {} for lv in levels}
    agent_seg_map: dict[str, dict[str, set]] = {lv: {} for lv in levels}

    for i, it in enumerate(gold_quotes, 1):
        best_q, best_score = None, 0.0
        for aq in agent_quotes:
            if it["source"] and aq.get("source") and it["source"] != aq.get("source"):
                continue
            sp = locate(it["quote"], aq.get("text") or "", threshold=75)
            sp_rev = locate(aq.get("text") or "", it["quote"], threshold=75) if sp is None else None
            sc = sp.score if sp else (sp_rev.score if sp_rev else fuzz.token_set_ratio(it["quote"].lower(), (aq.get("text") or "").lower()))
            if sc >= 75 and sc > best_score:
                best_score = sc
                best_q = aq
        if best_q:
            matched_gold += 1
            matched_agent_qids.add(best_q.get("quote") or best_q.get("text", ""))
            key = f"g{i}"
            for lv, field_name in zip(levels, ("code", "category", "theme")):
                if it.get(field_name):
                    gold_seg_map[lv].setdefault(key, set()).add(it[field_name])
            agent_seg_map[levels[0]].setdefault(key, set()).add(best_q["code_id"])
        quote_rows.append({
            "gold_quote": it["quote"],
            "gold_code": it["code"],
            "gold_category": it["category"],
            "gold_theme": it["theme"],
            "matched": best_q is not None,
            "score": round(best_score, 1) if best_q else 0.0,
            "agent_quote": best_q.get("text") if best_q else None,
            "agent_code": f"{best_q['code_id']} {best_q['code_label']}" if best_q else None,
        })

    q_recall = round(matched_gold / len(gold_quotes), 4) if gold_quotes else 0.0
    q_prec = round(len(matched_agent_qids) / len(agent_quotes), 4) if agent_quotes else 0.0
    q_f1 = round(2 * q_recall * q_prec / (q_recall + q_prec), 4) if (q_recall + q_prec) else 0.0

    # 2. Level-by-level semantic alignment (gold code/category/theme vs agent levels)
    gold_level_fields = [("code", levels[0])]
    if len(levels) > 1:
        gold_level_fields.append(("category", levels[1]))
    if len(levels) > 2:
        gold_level_fields.append(("theme", levels[2]))

    level_scores = {}
    for g_field, a_lvl in gold_level_fields:
        g_labels = list(dict.fromkeys(it[g_field] for it in gold["items"] if it.get(g_field)))
        cands = by_lvl.get(a_lvl, [])
        judged = judge_fn(g_field, g_labels, cands) if judge_fn and g_labels and cands else None
        rows = []
        for gl in g_labels:
            m = (judged or {}).get(gl) or _lexical_best(gl, cands)
            rows.append({"gold": gl, "match": m})
        n_match = sum(1 for r in rows if r["match"] and r["match"]["verdict"] == "match")
        n_part = sum(1 for r in rows if r["match"] and r["match"]["verdict"] == "partial")
        avg = round(sum((r["match"]["score"] if r["match"] else 0.0) for r in rows) / max(len(rows), 1), 1)
        level_scores[g_field] = {
            "agent_level": a_lvl,
            "gold_count": len(g_labels),
            "agent_count": len(cands),
            "exact_or_strong": n_match,
            "partial": n_part,
            "mean_score": avg,
            "coverage": round((n_match + 0.5 * n_part) / max(len(g_labels), 1), 4),
            "items": rows,
        }

    # 3. Structural grouping score on co-matched gold quotes (code level)
    struct = partition_scores(
        {k: "|".join(sorted(v)) for k, v in gold_seg_map[levels[0]].items()},
        {k: "|".join(sorted(v)) for k, v in agent_seg_map[levels[0]].items()},
    )

    return {
        "run": rep["run"],
        "citation": gold.get("citation", ""),
        "evidence": {
            "gold_quotes": len(gold_quotes),
            "agent_quotes": len(agent_quotes),
            "matched_gold": matched_gold,
            "recall": q_recall,
            "precision": q_prec,
            "f1": q_f1,
            "rows": quote_rows,
        },
        "levels": level_scores,
        "structure_on_matched_quotes": struct,
        "probes": probes or {},
    }


def evaluate_run(project, run_id: str, gold_path: str | Path, judge: str = "lexical") -> dict:
    """Load a run and evaluate it against a gold Appendix B.5 file."""
    from .session import Session

    s = Session(project, run_id, "reviewer:benchmark")
    rep = build_report(s)
    gold = load_gold(gold_path)
    probes = {}
    if (project.root / "probes").exists():
        for f in sorted((project.root / "probes").glob("*.json")):
            try:
                probes[f.stem] = json.loads(f.read_text(encoding="utf-8")).get("result", "")
            except Exception:
                pass
    jfn = (lambda lvl, gs, cs: _claude_judge(project, lvl, gs, cs)) if judge == "claude" else None
    return evaluate_report(rep, gold, probes=probes, judge_fn=jfn)


def benchmark_to_html(res: dict) -> str:
    e = html.escape
    ev = res["evidence"]
    cards = (
        f"<div class=card><b>Evidence Recall</b><div class=big>{round(ev['recall']*100,1)}%</div>"
        f"<div class=mut>{ev['matched_gold']} / {ev['gold_quotes']} gold quotes</div></div>"
        f"<div class=card><b>Evidence Precision</b><div class=big>{round(ev['precision']*100,1)}%</div>"
        f"<div class=mut>{ev['agent_quotes']} agent quotes</div></div>"
        f"<div class=card><b>Evidence F1</b><div class=big>{round(ev['f1']*100,1)}%</div></div>"
    )
    for lvl, info in res["levels"].items():
        cards += (
            f"<div class=card><b>{e(lvl.title())} Alignment</b><div class=big>{info['mean_score']}/100</div>"
            f"<div class=mut>{info['exact_or_strong']} match, {info['partial']} partial of {info['gold_count']} gold "
            f"(agent had {info['agent_count']})</div></div>"
        )

    probe_sec = ""
    if res.get("probes"):
        probe_sec = "<h2>Memory &amp; Prior Contamination Probes</h2>" + "".join(
            f"<details open><summary><b>{e(k)}</b></summary><pre>{e(v)}</pre></details>"
            for k, v in res["probes"].items()
        )

    lvl_tables = ""
    for lvl, info in res["levels"].items():
        rows = "".join(
            f"<tr><td>{e(it['gold'])}</td>"
            f"<td>{e((it['match'] or {}).get('id', ''))} {e((it['match'] or {}).get('label', '—'))}</td>"
            f"<td><b>{(it['match'] or {}).get('score', 0)}</b> ({e((it['match'] or {}).get('verdict', 'miss'))})</td>"
            f"<td>{e((it['match'] or {}).get('rationale', ''))}</td></tr>"
            for it in info["items"]
        )
        lvl_tables += (
            f"<h2>{e(lvl.title())} Comparison</h2>"
            f"<table><thead><tr><th>Gold ({e(lvl)})</th><th>Best Agent Match</th><th>Score</th><th>Notes</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )

    q_rows = "".join(
        f"<tr><td>{'✓' if r['matched'] else '✗'} ({r['score']})</td>"
        f"<td>“{e(r['gold_quote'])}”<div class=mut>{e(r['gold_theme'])} → {e(r['gold_category'])} → {e(r['gold_code'])}</div></td>"
        f"<td>{e(r['agent_code'] or '—')}<div class=mut>{e(r['agent_quote'] or '')}</div></td></tr>"
        for r in ev["rows"]
    )

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Benchmark — {e(res['run'])}</title>
<style>body{{font:14px/1.5 system-ui,sans-serif;max-width:1280px;margin:0 auto;padding:24px;background:#fafaf8;color:#18181b}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:14px}}.big{{font-size:24px;font-weight:700;margin:4px 0}}
.mut{{color:#64748b;font-size:13px}}table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e8f0;margin-bottom:20px}}
th,td{{padding:10px;border-top:1px solid #e2e8f0;text-align:left;vertical-align:top}}th{{background:#f8fafc;border-top:none}}
pre{{white-space:pre-wrap;background:#fff;border:1px solid #e2e8f0;padding:12px;border-radius:8px}}</style></head>
<body><h1>Benchmark vs Paper: {e(res['run'])}</h1><p class=mut>{e(res.get('citation') or 'Reference Appendix')}</p>
<div class=cards>{cards}</div>{probe_sec}{lvl_tables}
<h2>Quote-by-Quote Evidence Check</h2>
<table><thead><tr><th>Matched</th><th>Gold Quote &amp; Path</th><th>Agent Quote &amp; Code</th></tr></thead><tbody>{q_rows}</tbody></table>
</body></html>"""
