"""Priority 1: One corpus, several research questions, side by side.

Creates one run per research question on the same ingested corpus, optionally
executes the pipeline for each, and builds a unified HTML/JSON comparison
report showing:
- pairwise quantitative agreement (Jaccard, Rand, ARI, NMI, pairF1)
- which informant/observation passages each question selected
- where the *same quote/segment* was coded differently across questions
- side-by-side hierarchical structures (concepts/codes -> themes/categories -> dimensions/themes)
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import yaml

from .analysis import compare_groups, segment_groups
from .labels import parse_level_names
from .report import _leaves, build as build_report
from .util import QlsError


def load_questions(path: str | Path | None = None, inline: list[str] | None = None) -> list[dict]:
    """Load research questions from a YAML/JSON file and/or repeated --question flags."""
    items: list[dict] = []
    if path:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("questions") or raw.get("research_questions") or []
        if not isinstance(raw, list):
            raise QlsError(f"{path}: expected a list of research questions.")
        for i, entry in enumerate(raw, 1):
            if isinstance(entry, str):
                items.append({"id": f"rq{i}", "research_question": entry.strip()})
            elif isinstance(entry, dict):
                q = entry.get("research_question") or entry.get("question")
                if not q:
                    raise QlsError(f"{path}: item {i} is missing 'question' / 'research_question'.")
                items.append({
                    "id": str(entry.get("id") or f"rq{i}"),
                    "research_question": str(q).strip(),
                    **{k: v for k, v in entry.items() if k not in ("id", "question", "research_question") and v},
                })
    for i, q in enumerate(inline or [], len(items) + 1):
        if q.strip():
            items.append({"id": f"rq{i}", "research_question": q.strip()})
    if len(items) < 2:
        raise QlsError("Provide at least 2 research questions (--questions FILE or repeated --question).")
    return items


def run_multi(project, questions: list[dict], prefix: str = "rq", method: str | None = None,
              sources: list[str] | None = None, execute: bool = False, calibration: int | None = None,
              batch: int = 0, seed: int = 1, model: str = "opus", say=print) -> list[str]:
    """Create (and optionally run) one GOS run per research question on the same corpus."""
    from .agent import pipeline

    base_intent = {}
    if (project.root / "intent.yaml").exists():
        try:
            base_intent = project.read_intent()
        except QlsError:
            base_intent = {}
    run_ids: list[str] = []
    for idx, q in enumerate(questions, 1):
        rid = f"{prefix}_{q['id']}" if not q["id"].startswith(prefix) else q["id"]
        intent = {**base_intent, **{k: v for k, v in q.items() if k != "id"}}
        if method:
            intent["method"] = method
        project.new_run(rid, method or intent.get("method"), intent, sources, {"multi_index": idx})
        say(f"Created run {rid}: {intent['research_question']}")
        if execute:
            pipeline(project, rid, calibration=calibration, seed=seed, batch=batch, model=model, say=say)
        run_ids.append(rid)
    return run_ids


def _quote_index(rep: dict) -> dict[str, list[dict]]:
    """Map source:unit (and source:start:end) -> list of coding entries for one run report."""
    by_unit: dict[str, list[dict]] = {}
    levels = rep["levels"]

    def walk(node: dict, ancestors: list[dict]) -> None:
        if "quotes" in node:
            path_map = {a["type"]: {"id": a["id"], "label": a["label"]} for a in ancestors}
            for q in node["quotes"]:
                unit = q.get("unit") or f"{q.get('source')}:{q.get('start')}-{q.get('end')}"
                by_unit.setdefault(unit, []).append({
                    "quote_id": q.get("quote"),
                    "source": q.get("source"),
                    "unit": unit,
                    "text": q.get("text", ""),
                    "reason": q.get("reason", ""),
                    "code_id": node["id"],
                    "code_label": node["label"],
                    "code_description": node.get("description", ""),
                    "ancestors": path_map,
                    "levels": levels,
                })
            return
        for child in node.get("children", []):
            walk(child, ancestors + [node])

    for top in rep["tree"]:
        walk(top, [])
    for lvl, ns in rep.get("unplaced", {}).items():
        for n in ns:
            walk(n, [])
    return by_unit


def build_comparison_data(reports: list[dict], metrics: list[dict] | None = None,
                          paper_terms: bool = False, level_names: str | dict | None = None) -> dict:
    """Pure comparison builder over 2+ report dicts (from qls.report.build)."""
    if len(reports) < 2:
        raise QlsError("Need at least 2 runs to compare.")
    levels = reports[0]["levels"]
    lbls = parse_level_names(level_names, levels, paper_terms=paper_terms)
    per_run_units = [_quote_index(r) for r in reports]
    all_units = sorted({u for idx in per_run_units for u in idx})

    passage_rows = []
    divergent_quotes = []
    for u in all_units:
        codings = [idx.get(u, []) for idx in per_run_units]
        present = [r["run"] for r, cs in zip(reports, codings) if cs]
        sample_text = next((cs[0]["text"] for cs in codings if cs and cs[0].get("text")), "")
        source = next((cs[0]["source"] for cs in codings if cs), "")
        row = {
            "unit": u,
            "source": source,
            "sample_text": sample_text,
            "runs_present": present,
            "count": len(present),
            "by_run": {r["run"]: cs for r, cs in zip(reports, codings)},
        }
        passage_rows.append(row)
        if len(present) >= 2:
            code_sets = {tuple(sorted(c["code_label"] for c in cs)) for cs in codings if cs}
            if len(code_sets) > 1 or any(len(cs) > 1 for cs in codings):
                divergent_quotes.append(row)

    # Fallback: if segment units differ, also detect exact/overlapping quote texts coded across >=2 runs
    if not divergent_quotes:
        by_text: dict[str, dict[str, list[dict]]] = {}
        for r, idx in zip(reports, per_run_units):
            for cs in idx.values():
                for c in cs:
                    norm = " ".join((c.get("text") or "").lower().split())
                    if norm:
                        by_text.setdefault(norm, {}).setdefault(r["run"], []).append(c)
        for norm, per in by_text.items():
            if len(per) >= 2:
                first_c = next(iter(per.values()))[0]
                divergent_quotes.append({
                    "unit": first_c["unit"],
                    "source": first_c["source"],
                    "sample_text": first_c["text"],
                    "runs_present": list(per.keys()),
                    "count": len(per),
                    "by_run": {r["run"]: per.get(r["run"], []) for r in reports},
                })

    runs_meta = []
    for r in reports:
        leaves = [x for t in r["tree"] for x in _leaves(t)] + [
            x for ns in r.get("unplaced", {}).values() for n in ns for x in _leaves(n)
        ]
        runs_meta.append({
            "run": r["run"],
            "research_question": r["intent"].get("research_question", ""),
            "stance": r["intent"].get("stance", ""),
            "method": r["method"],
            "counts": r.get("counts", {}),
            "quotes_count": sum(len(x.get("quotes", [])) for x in leaves),
            "tree": r["tree"],
            "unplaced": r.get("unplaced", {}),
            "levels": r["levels"],
        })

    return {
        "levels": [{"type": lv, "singular": lbls[lv][0], "plural": lbls[lv][1]} for lv in levels],
        "runs": runs_meta,
        "pairwise": metrics or [],
        "passages": passage_rows,
        "divergent_quotes": divergent_quotes,
        "stats": {
            "total_passages": len(all_units),
            "shared_by_all": sum(1 for row in passage_rows if row["count"] == len(reports)),
            "unique_to_one": sum(1 for row in passage_rows if row["count"] == 1),
            "divergent_count": len(divergent_quotes),
        },
    }


def compare_runs(project, run_ids: list[str], paper_terms: bool = False,
                 level_names: str | dict | None = None) -> dict:
    """Load 2+ runs from TypeDB + Ledger and compute the full comparison structure."""
    from .session import Session

    sessions = [Session(project, rid, "reviewer:compare") for rid in run_ids]
    reports = [build_report(s) for s in sessions]
    groups = [segment_groups(s.G, s.db, s.m) for s in sessions]
    metrics = []
    for i in range(len(sessions)):
        for j in range(i + 1, len(sessions)):
            sa, sb = sessions[i], sessions[j]
            lvls = sa.m.levels() if sa.m.levels() == sb.m.levels() else [sa.m.code_type]
            gb = groups[j] if lvls == sa.m.levels() else {lvls[0]: groups[j][sb.m.code_type]}
            res = compare_groups(groups[i], gb, lvls)
            metrics.append({"run_a": sa.run_id, "run_b": sb.run_id, **res})
    return build_comparison_data(reports, metrics, paper_terms=paper_terms, level_names=level_names)


_CMP_CSS = """
:root{--bg:#fafaf8;--card:#fff;--fg:#18181b;--mut:#64748b;--line:#e2e8f0;--acc:#2563eb;--c0:#eff6ff;--c1:#fef3c7;--c2:#f3e8ff}
body{font:14px/1.5 system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);margin:0;padding:24px}
.wrap{max-width:1400px;margin:0 auto}
h1,h2,h3{margin:0 0 8px}
.mut{color:var(--mut)}.grid{display:grid;gap:14px}
.cards{grid-template-columns:repeat(auto-fit,minmax(240px,1fr));margin:16px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.tabs{display:flex;gap:8px;margin:18px 0;flex-wrap:wrap}
.tab{padding:8px 14px;border:1px solid var(--line);border-radius:8px;background:var(--card);cursor:pointer;font-weight:600}
.tab.active{background:var(--acc);color:#fff;border-color:var(--acc)}
.panel{display:none}.panel.active{display:block}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{border-top:1px solid var(--line);padding:10px 12px;text-align:left;vertical-align:top}
th{background:#f8fafc;font-weight:600;border-top:none}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;background:#e2e8f0;margin:2px 2px 2px 0}
.pill.yes{background:#dcfce7;color:#166534}.pill.no{background:#f1f5f9;color:#94a3b8}
.qbox{background:#f8fafc;border-left:3px solid var(--acc);padding:8px 10px;margin-bottom:8px;font-style:italic}
.code-tag{background:var(--c0);padding:4px 8px;border-radius:6px;margin-bottom:4px;display:block}
.lvl1{background:var(--c1);padding:2px 6px;border-radius:4px;font-size:12px;display:inline-block;margin-top:2px}
.lvl2{background:var(--c2);padding:2px 6px;border-radius:4px;font-size:12px;display:inline-block;margin-top:2px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px}
details{margin:6px 0}summary{cursor:pointer;font-weight:600}
input[type=search]{padding:8px 12px;border:1px solid var(--line);border-radius:8px;width:320px;max-width:100%;margin-bottom:12px}
"""


def comparison_to_html(data: dict) -> str:
    e = html.escape
    runs = data["runs"]
    lvls = data["levels"]
    top_label = lvls[-1]["plural"] if lvls else "dimensions"
    mid_label = lvls[1]["plural"] if len(lvls) > 1 else "themes"
    code_label = lvls[0]["plural"] if lvls else "concepts"

    rq_cards = "".join(
        f"<div class=card><div class=mut>Run <b>{e(r['run'])}</b></div>"
        f"<p><b>{e(r['research_question'])}</b></p>"
        f"<div class=mut>{r['quotes_count']} quotes · "
        + ", ".join(f"{e(k)}: {v}" for k, v in r["counts"].items() if k != "quote")
        + "</div></div>"
        for r in runs
    )

    pair_rows = ""
    for m in data["pairwise"]:
        sel = m["selection"]
        lvl_str = "<br>".join(
            f"<b>{e(k)}</b>: n={v['n']}, ARI={v['ari']}, NMI={v['nmi']}, pairF1={v['pair_f1']}"
            for k, v in m["levels"].items()
        )
        pair_rows += (
            f"<tr><td><b>{e(m['run_a'])}</b> vs <b>{e(m['run_b'])}</b></td>"
            f"<td>{sel['segments_a']} / {sel['segments_b']} (both {sel['both']}, Jaccard {sel['jaccard']})</td>"
            f"<td>{lvl_str}</td></tr>"
        )

    def render_codings(cs: list[dict]) -> str:
        if not cs:
            return "<span class='pill no'>not picked</span>"
        parts = []
        for c in cs:
            anc = "".join(
                f"<span class='lvl{i}'>{e(lv['singular'])}: {e(c['ancestors'][lv['type']]['label'])}</span> "
                for i, lv in enumerate(lvls[1:], 1)
                if lv["type"] in c["ancestors"]
            )
            parts.append(
                f"<div class='code-tag'><b>{e(c['code_id'])} {e(c['code_label'])}</b>"
                f"<div class=mut>{e(c['reason'])}</div>{anc}</div>"
            )
        return "".join(parts)

    div_rows = "".join(
        f"<tr data-search='{e((row['unit'] + ' ' + row['sample_text']).lower())}'>"
        f"<td><b>{e(row['unit'])}</b><div class=qbox>“{e(row['sample_text'])}”</div></td>"
        + "".join(f"<td>{render_codings(row['by_run'].get(r['run'], []))}</td>" for r in runs)
        + "</tr>"
        for row in data["divergent_quotes"]
    )

    pass_rows = "".join(
        f"<tr data-search='{e((row['unit'] + ' ' + row['sample_text']).lower())}'>"
        f"<td><b>{e(row['unit'])}</b><div class=mut>{e(row['sample_text'][:220])}</div></td>"
        + "".join(
            f"<td>{'<span class=\"pill yes\">Picked (' + str(len(row['by_run'].get(r['run'], []))) + ')</span>' if row['by_run'].get(r['run']) else '<span class=\"pill no\">—</span>'}</td>"
            for r in runs
        )
        + "</tr>"
        for row in data["passages"]
    )

    def render_tree(node: dict, depth: int = 0) -> str:
        kids = node.get("children")
        if kids is None:
            return f"<li><b>{e(node['id'])}</b> {e(node['label'])} <span class=mut>({len(node.get('quotes', []))} quotes)</span></li>"
        inner = "".join(render_tree(c, depth + 1) for c in kids)
        return f"<details open><summary>{e(node['id'])} {e(node['label'])}</summary><ul>{inner}</ul></details>"

    tree_cols = "".join(
        f"<div class=card><h3>{e(r['run'])}</h3><p class=mut>{e(r['research_question'])}</p>"
        + "".join(render_tree(t) for t in r["tree"])
        + "</div>"
        for r in runs
    )

    st = data["stats"]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Multi-RQ Comparison</title><style>{_CMP_CSS}</style></head><body><div class="wrap">
<h1>Multi-Research-Question Comparison</h1>
<p class="mut">Comparing {len(runs)} runs on the same corpus · {st['total_passages']} total coded passages · {st['shared_by_all']} shared by all · {st['unique_to_one']} unique to one RQ · {st['divergent_count']} same passages coded differently.</p>
<div class="grid cards">{rq_cards}</div>
<div class="tabs">
  <button class="tab active" onclick="tab('div',this)">Same Quote Coded Differently ({st['divergent_count']})</button>
  <button class="tab" onclick="tab('pass',this)">Passage Overlap ({st['total_passages']})</button>
  <button class="tab" onclick="tab('trees',this)">Side-by-Side Structures ({e(top_label)} / {e(mid_label)} / {e(code_label)})</button>
  <button class="tab" onclick="tab('pair',this)">Agreement Metrics</button>
</div>
<input type="search" id="q" placeholder="Filter passages or quotes..." oninput="flt()">
<div id="div" class="panel active"><table><thead><tr><th>Passage / Quote</th>{''.join(f'<th>{e(r["run"])}</th>' for r in runs)}</tr></thead><tbody>{div_rows or '<tr><td colspan="99" class=mut>No overlapping quotes coded differently yet.</td></tr>'}</tbody></table></div>
<div id="pass" class="panel"><table><thead><tr><th>Passage</th>{''.join(f'<th>{e(r["run"])}</th>' for r in runs)}</tr></thead><tbody>{pass_rows}</tbody></table></div>
<div id="trees" class="panel"><div class="cols">{tree_cols}</div></div>
<div id="pair" class="panel"><table><thead><tr><th>Pair</th><th>Passage Selection</th><th>Structure Agreement</th></tr></thead><tbody>{pair_rows or '<tr><td colspan="3" class=mut>No pairwise metrics supplied.</td></tr>'}</tbody></table></div>
</div><script>
function tab(id,b){{document.querySelectorAll('.panel').forEach(p=>p.classList.remove('active'));document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));document.getElementById(id).classList.add('active');b.classList.add('active');}}
function flt(){{const v=document.getElementById('q').value.toLowerCase();document.querySelectorAll('tbody tr[data-search]').forEach(tr=>{{tr.style.display=tr.dataset.search.includes(v)?'':'none';}});}}
</script></body></html>"""
