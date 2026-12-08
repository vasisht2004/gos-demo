"""Standalone showcase server for all GOS extensions (no TypeDB required for demo).

Run from repo root:
    python scripts/demo_showcase.py
Then open http://127.0.0.1:8765
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Reuse the self-contained demo server logic
import html
import json
import tempfile

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.routing import Route

from qls.analysis import compare_groups
from qls.anonymize import anonymize_text
from qls.benchmark import benchmark_to_html, evaluate_report
from qls.exports import to_excel, to_figure_svg
from qls.ingest import build_document
from qls.multi import build_comparison_data, comparison_to_html

OUT = Path(tempfile.mkdtemp(prefix="gos_demo_"))


def _mk_report(run_id: str, rq: str, dims: list[dict]) -> dict:
    n_c = sum(len(t["children"]) for d in dims for t in d["children"])
    n_t = sum(len(d["children"]) for d in dims)
    n_q = sum(len(c["quotes"]) for d in dims for t in d["children"] for c in t["children"])
    return {
        "run": run_id,
        "method": "Gioia methodology",
        "intent": {"research_question": rq, "stance": "inductive"},
        "status": "open",
        "parent": None,
        "fork_at": None,
        "levels": ["concept", "theme", "dimension"],
        "counts": {"concept": n_c, "theme": n_t, "dimension": len(dims), "quote": n_q},
        "events": 24,
        "actors": {"agent:scholar-1": 24},
        "state_hash": "sha256:8a4f2c91b0e4d7a11c3f",
        "tree": dims,
        "unplaced": {},
        "memos": [
            {"id": "M-1", "kind": "uncertainty", "level": "note", "by": "agent:scholar-1", "about": ["C-2"],
             "text": "Observation note OPD_Obs1 reinforces referral bottleneck described by ENT_Doc1."}
        ],
        "codebook": [
            {"id": "CB-1", "label": "Urgency-based triage", "status": "active", "version": 1,
             "definition": "Prioritizing acute airway/ENT cases ahead of routine follow-ups.",
             "use_when": "Doctor describes sorting patients by clinical urgency.", "not_when": "Pure scheduling software bugs."},
            {"id": "CB-2", "label": "Cross-hospital referral lag", "status": "proposed", "version": None,
             "definition": "Delays when patients move between peripheral clinics and tertiary ENT centers.",
             "use_when": "Informant or observation notes mention incomplete referral records.", "not_when": ""},
        ],
        "decisions": [],
        "open": [],
    }


Q1_TEXT = "We triage urgent airway cases before routine follow-ups so critical patients never wait."
Q2_TEXT = "Patients arrive from [HOSPITAL_1] and [HOSPITAL_2] without prior ENT imaging, so we repeat scans."
Q3_TEXT = "Three patients waited over 40 minutes at OPD desk while paper referral slips were re-entered."
Q4_TEXT = "Senior residents absorb extra evening consults whenever outpatient volume spikes."

R1 = _mk_report(
    "RQ1_Patient_Access",
    "How do patients navigate ENT care pathways across hospitals?",
    [
        {
            "id": "D-1", "type": "dimension", "label": "Dynamic Care Prioritization",
            "description": "Clinical urgency overrides first-come scheduling.",
            "answers": ["Shows how clinics re-route acute ENT patients."],
            "children": [
                {
                    "id": "T-1", "type": "theme", "label": "Acute Triage & Routing",
                    "description": "Fast-tracking airway risk.", "reason": "Shared triage logic",
                    "children": [
                        {
                            "id": "C-1", "type": "concept", "label": "Urgency-based triage",
                            "description": "Doctors pull airway emergencies ahead of routine visits.", "reason": "Direct quote",
                            "quotes": [{"quote": "Q-1", "source": "ENT_Doc1", "unit": "ENT_Doc1:s001", "start": 10, "end": 92,
                                        "text": Q1_TEXT, "reason": "Explicit prioritization rule", "source_type": "interview"}],
                        },
                        {
                            "id": "C-2", "type": "concept", "label": "Incomplete external referrals",
                            "description": "Missing scans from referring hospitals trigger repeat diagnostics.", "reason": "Workflow delay",
                            "quotes": [{"quote": "Q-2", "source": "ENT_Doc2", "unit": "ENT_Doc2:s001", "start": 5, "end": 96,
                                        "text": Q2_TEXT, "reason": "External hospital handoff gap", "source_type": "interview"}],
                        },
                    ],
                },
                {
                    "id": "T-2", "type": "theme", "label": "OPD Bottlenecks (Observed)",
                    "description": "Intake delays observed in waiting room.", "reason": "Field shadowing",
                    "children": [
                        {
                            "id": "C-3", "type": "concept", "label": "Manual paper re-entry delay",
                            "description": "Reception re-keys referral slips causing queue build-up.", "reason": "Field note",
                            "quotes": [{"quote": "Q-3", "source": "OPD_Obs1", "unit": "OPD_Obs1:s001", "start": 0, "end": 93,
                                        "text": Q3_TEXT, "reason": "Direct researcher observation", "source_type": "observation"}],
                        },
                    ],
                },
            ],
        }
    ],
)

R2 = _mk_report(
    "RQ2_Doctor_Workload",
    "How do ENT doctors cope with clinical workload and bottlenecks?",
    [
        {
            "id": "D-1", "type": "dimension", "label": "Clinician Adaptive Buffering",
            "description": "Doctors absorb system friction through informal load shifting.",
            "answers": ["Explains how staff prevent collapse under high volume."],
            "children": [
                {
                    "id": "T-1", "type": "theme", "label": "Cognitive & Schedule Buffering",
                    "description": "Managing acute vs routine cognitive load.", "reason": "Load coping",
                    "children": [
                        {
                            "id": "C-1", "type": "concept", "label": "Mental load shifting via triage",
                            "description": "Doctors clear high-risk airway anxiety early in clinic.", "reason": "Same quote, workload lens",
                            "quotes": [{"quote": "Q-1", "source": "ENT_Doc1", "unit": "ENT_Doc1:s001", "start": 10, "end": 92,
                                        "text": Q1_TEXT, "reason": "Reduces clinician risk stress", "source_type": "interview"}],
                        },
                        {
                            "id": "C-2", "type": "concept", "label": "Diagnostic rework burden",
                            "description": "Doctors spend extra time repeating missing scans.", "reason": "Same quote, rework lens",
                            "quotes": [{"quote": "Q-2", "source": "ENT_Doc2", "unit": "ENT_Doc2:s001", "start": 5, "end": 96,
                                        "text": Q2_TEXT, "reason": "Duplicate work due to missing records", "source_type": "interview"}],
                        },
                    ],
                },
                {
                    "id": "T-2", "type": "theme", "label": "Team Overflow Absorption",
                    "description": "Residents absorb surge demand.", "reason": "Staffing buffer",
                    "children": [
                        {
                            "id": "C-3", "type": "concept", "label": "Resident overtime buffering",
                            "description": "Senior residents extend evening hours during spikes.", "reason": "Direct quote",
                            "quotes": [{"quote": "Q-4", "source": "ENT_Doc2", "unit": "ENT_Doc2:s002", "start": 0, "end": 82,
                                        "text": Q4_TEXT, "reason": "Shows informal capacity buffer", "source_type": "interview"}],
                        },
                    ],
                },
            ],
        }
    ],
)

GA = {
    "concept": {"ENT_Doc1:s001": {"C-1"}, "ENT_Doc2:s001": {"C-2"}, "OPD_Obs1:s001": {"C-3"}},
    "theme": {"ENT_Doc1:s001": {"T-1"}, "ENT_Doc2:s001": {"T-1"}, "OPD_Obs1:s001": {"T-2"}},
    "dimension": {"ENT_Doc1:s001": {"D-1"}, "ENT_Doc2:s001": {"D-1"}, "OPD_Obs1:s001": {"D-1"}},
}
GB = {
    "concept": {"ENT_Doc1:s001": {"C-1"}, "ENT_Doc2:s001": {"C-2"}, "ENT_Doc2:s002": {"C-3"}},
    "theme": {"ENT_Doc1:s001": {"T-1"}, "ENT_Doc2:s001": {"T-1"}, "ENT_Doc2:s002": {"T-2"}},
    "dimension": {"ENT_Doc1:s001": {"D-1"}, "ENT_Doc2:s001": {"D-1"}, "ENT_Doc2:s002": {"D-1"}},
}
METRICS = [{"run_a": R1["run"], "run_b": R2["run"], **compare_groups(GA, GB, ["concept", "theme", "dimension"])}]
CMP_HTML = comparison_to_html(build_comparison_data([R1, R2], metrics=METRICS, paper_terms=True))

GOLD = {
    "citation": "Kumar et al. (2021) — Appendix B.5 (Demo Comparison)",
    "items": [
        {"quote": Q1_TEXT, "source": "ENT_Doc1", "code": "Urgency-based triage",
         "category": "Acute Triage & Routing", "theme": "Dynamic Care Prioritization"},
        {"quote": Q2_TEXT, "source": "ENT_Doc2", "code": "Cross-hospital referral delays",
         "category": "Acute Triage & Routing", "theme": "Dynamic Care Prioritization"},
        {"quote": "Patients discontinue follow-up when travel costs exceed benefit.", "source": "ENT_Doc3",
         "code": "Financial drop-out barrier", "category": "Patient Attrition", "theme": "Structural Access Gaps"},
    ],
}
EVAL_HTML = benchmark_to_html(
    evaluate_report(
        R1,
        GOLD,
        probes={
            "probe1": "Memory Test (Citation Only): Model stated it could not recall exact Kumar et al. (2021) codes/themes.",
            "probe2": "Prior Test (Brief Only): Predicted general 'Access Delays' and 'Clinical Triage' without data.",
        },
    )
)

FIG_SVG = to_figure_svg(R1, paper_terms=True)
XLSX_PATH = to_excel(R1, OUT / "appendix_b5_export.xlsx", paper_terms=True)
SVG_PATH = OUT / "data_structure.svg"
SVG_PATH.write_text(FIG_SVG, encoding="utf-8")

REVIEW_STATE = {
    "run": "RQ1_Patient_Access",
    "status": "waiting",
    "stage": "calibrate",
    "research_question": R1["intent"]["research_question"],
    "checkpoints": [
        {
            "seq": 12,
            "actor": "agent:scholar-1",
            "summary": "Coded 2 ENT doctor interviews + 1 OPD observation note. Proposed 1 new codebook entry (CB-2).",
            "questions": [
                "Should observation notes (OPD_Obs1) stay tagged separately from Doctor quotes?",
                "Approve codebook entry CB-2 ('Cross-hospital referral lag') before coding remaining transcripts?",
            ],
        }
    ],
    "proposals": [
        {
            "id": "CB-2",
            "label": "Cross-hospital referral lag",
            "definition": "Delays caused when patients arrive from external hospitals without prior scans.",
            "status": "proposed",
        }
    ],
    "answers": [],
    "activity": ["Checkpoint #12 opened by agent:scholar-1 — waiting for researcher decision"],
    "events": 12,
}

SAMPLE_RAW = (
    "Me: Where did you practice before joining here?\n"
    "Doctor: I worked at Shelvi Hospital and Zydus with Dr. Mehta (mehta@entclinic.org, 9876543210).\n\n"
    "Me: How do you handle urgent cases?\n"
    "Doctor: We triage urgent airway cases before routine follow-ups so critical patients never wait."
)


def _excel_preview_rows(rep: dict) -> str:
    rows = []
    for d in rep["tree"]:
        for t in d["children"]:
            for c in t["children"]:
                for q in c["quotes"]:
                    badge = "<span class='pill obs'>Observation</span>" if q["source_type"] == "observation" else "<span class='pill int'>Interview (Doctor)</span>"
                    rows.append(
                        f"<tr><td>{html.escape(d['label'])}</td><td>{html.escape(t['label'])}</td>"
                        f"<td>{html.escape(c['label'])}</td><td>“{html.escape(q['text'])}”</td>"
                        f"<td>{html.escape(q['source'])} {badge}</td></tr>"
                    )
    return "".join(rows)


DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GOS Extensions — Live Showcase</title>
<style>
:root{--bg:#f8fafc;--nav:#0f172a;--card:#fff;--fg:#0f172a;--mut:#475569;--line:#e2e8f0;--acc:#2563eb;--ok:#16a34a;--bad:#dc2626}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg)}
header{background:var(--nav);color:#fff;padding:16px 28px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px}
header h1{margin:0;font-size:20px}header .sub{color:#cbd5e1;font-size:13px;margin-top:2px}
nav{display:flex;gap:8px;padding:12px 28px;background:#fff;border-bottom:1px solid var(--line);flex-wrap:wrap;position:sticky;top:0;z-index:10}
.tab{padding:9px 15px;border:1px solid var(--line);border-radius:8px;background:#fff;cursor:pointer;font-weight:600;color:var(--fg);font-size:14px}
.tab.active{background:var(--acc);color:#fff;border-color:var(--acc)}
main{max-width:1380px;margin:20px auto;padding:0 24px}
.view{display:none}.view.active{display:block}
.banner{background:#eff6ff;border:1px solid #bfdbfe;border-left:5px solid var(--acc);border-radius:10px;padding:14px 18px;margin-bottom:16px}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:20px;margin-bottom:18px}
.cards3{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
iframe{width:100%;height:78vh;border:1px solid var(--line);border-radius:12px;background:#fff}
textarea,input,select{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:8px;font:inherit}
button.btn{padding:9px 15px;border-radius:8px;border:1px solid var(--line);background:#fff;cursor:pointer;font-weight:600;font-size:14px}
button.primary{background:var(--acc);color:#fff;border-color:var(--acc)}
button.ok{background:var(--ok);color:#fff;border-color:var(--ok)}
button.bad{background:var(--bad);color:#fff;border-color:var(--bad)}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#e2e8f0}
.pill.done{background:#dcfce7;color:#166534}.pill.waiting{background:#fef3c7;color:#92400e}
.pill.int{background:#dbeafe;color:#1e40af}.pill.obs{background:#f3e8ff;color:#6b21a8}
table{width:100%;border-collapse:collapse}th,td{padding:10px 12px;border-top:1px solid var(--line);text-align:left;vertical-align:top}
th{background:#f8fafc;border-top:none;font-size:13px;color:var(--mut)}
.svgbox{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px;overflow:auto}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.diffbox{background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:14px;white-space:pre-wrap;line-height:1.7}
.mask{background:#fef08a;color:#854d0e;font-weight:700;padding:1px 5px;border-radius:4px}
.seg{border-left:3px solid var(--acc);background:#fff;padding:8px 12px;margin-top:8px;border-radius:4px;border:1px solid var(--line);border-left-width:3px}
</style></head>
<body>
<header>
  <div><h1>Gioia-on-Steroids (GOS) — Upgraded System Demo</h1>
  <div class="sub">All 6 priorities implemented &amp; ready for qualitative research teams</div></div>
  <div class="row">
    <a href="/download/xlsx"><button class="btn primary">Download Excel (.xlsx)</button></a>
    <a href="/download/svg"><button class="btn">Download Figure (.svg)</button></a>
  </div>
</header>
<nav>
  <button class="tab active" data-tab="overview" onclick="show('overview',this)">Overview</button>
  <button class="tab" data-tab="multi" onclick="show('multi',this)">1. Multi-RQ Comparison</button>
  <button class="tab" data-tab="bench" onclick="show('bench',this)">2. Paper Check &amp; Memory Test</button>
  <button class="tab" data-tab="prep" onclick="show('prep',this)">3. Clean &amp; Anonymise Data</button>
  <button class="tab" data-tab="fig" onclick="show('fig',this)">4. Excel, Figure &amp; MAXQDA</button>
  <button class="tab" data-tab="review" onclick="show('review',this)">5. Web Review Screen</button>
</nav>
<main>
  <div id="overview" class="view active">
    <div class="cards3">
      <div class="card"><b>1. Multi-RQ Comparison</b><p style="color:var(--mut)">Compare multiple research questions side-by-side on the same corpus.</p><button class="btn primary" onclick="jump('multi')">Open Demo →</button></div>
      <div class="card"><b>2. Paper Benchmark &amp; Probes</b><p style="color:var(--mut)">Score output against Appendix B.5 + run memory/prior probes.</p><button class="btn primary" onclick="jump('bench')">Open Demo →</button></div>
      <div class="card"><b>3. Data Prep &amp; Anonymiser</b><p style="color:var(--mut)">Me:/Doctor: roles, offline PII/hospital masking, and Observation notes.</p><button class="btn primary" onclick="jump('prep')">Open Demo →</button></div>
      <div class="card"><b>4. Excel, Figure &amp; MAXQDA</b><p style="color:var(--mut)">Appendix .xlsx, vector SVG figure, REFI-QDA .qdpx, and paper terms.</p><button class="btn primary" onclick="jump('fig')">Open Demo →</button></div>
      <div class="card"><b>5. Faculty Web Review</b><p style="color:var(--mut)">Approve, reject, answer, and advance stages via browser buttons.</p><button class="btn primary" onclick="jump('review')">Open Demo →</button></div>
      <div class="card"><b>6. Local Model Runner</b><p style="color:var(--mut)"><code>--harness local --base-url http://localhost:11434/v1</code> for private data.</p></div>
    </div>
  </div>
  <div id="multi" class="view"><iframe src="/embed/multi"></iframe></div>
  <div id="bench" class="view"><iframe src="/embed/bench"></iframe></div>
  <div id="prep" class="view">
    <div class="grid2">
      <div class="card">
        <textarea id="rawText" rows="6"></textarea>
        <div class="row" style="margin-top:10px">
          <select id="srcType" style="flex:1"><option value="interview">Interview (Me: / Doctor:)</option><option value="observation">Observation Notes</option></select>
          <input id="hospitals" value="Shelvi, Zydus" style="flex:1">
          <button class="btn primary" onclick="runPrep()">Anonymise &amp; Parse</button>
        </div>
        <div id="rolePills" class="row" style="margin-top:10px"></div>
      </div>
      <div class="card">
        <div id="anonHighlighted" class="diffbox"></div>
        <div id="segCards"></div>
      </div>
    </div>
  </div>
  <div id="fig" class="view">
    <div class="card"><div class="svgbox">__SVG__</div></div>
    <div class="card"><table><thead><tr><th>Theme</th><th>Category</th><th>Code</th><th>Quote</th><th>Source</th></tr></thead><tbody>__XLSX_ROWS__</tbody></table></div>
  </div>
  <div id="review" class="view">
    <div class="card">
      <div class="row" style="justify-content:space-between">
        <div><h2 style="margin:0" id="revTitle">Run Review</h2><div id="revRq" style="color:var(--mut)"></div></div>
        <div class="row"><span id="revStatus" class="pill"></span><span id="revStage" class="pill"></span>
          <button class="btn ok" onclick="revAct('/api/review/resume',{})">Resume</button>
          <button class="btn primary" onclick="revAct('/api/review/stage',{})">Next Stage</button></div>
      </div>
    </div>
    <div class="grid2">
      <div class="card"><div id="revQs"></div><div class="row" style="margin-top:10px"><input id="ansInput" placeholder="Answer..." style="flex:1"><button class="btn primary" onclick="sendAns()">Send</button></div><div id="revAnswers" class="row" style="margin-top:8px"></div></div>
      <div class="card"><div id="revProps"></div><ul id="revLog" style="color:var(--mut);font-size:13px"></ul></div>
    </div>
  </div>
</main>
<script>
document.getElementById('rawText').value = __RAW__;
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function show(id,btn){document.querySelectorAll('.view').forEach(v=>v.classList.remove('active'));document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));document.getElementById(id).classList.add('active');if(btn)btn.classList.add('active');}
function jump(id){show(id,document.querySelector(`.tab[data-tab="${id}"]`));}
async function runPrep(){
  const r=await fetch('/api/prep',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:document.getElementById('rawText').value,source_type:document.getElementById('srcType').value,hospitals:document.getElementById('hospitals').value.split(',').map(x=>x.trim()).filter(Boolean)})});
  const d=await r.json();
  document.getElementById('anonHighlighted').innerHTML=esc(d.anonymized_text).replace(/\\[[A-Z]+_\\d+\\]/g,m=>`<span class="mask">${m}</span>`);
  const roles=Object.entries(d.speakers_detected||{});
  document.getElementById('rolePills').innerHTML=roles.length?roles.map(([k,v])=>`<span class="pill ${v==='interviewer'?'':'int'}">${esc(k)} → ${esc(v)}</span>`).join(''):`<span class="pill obs">Observation Notes</span>`;
  document.getElementById('segCards').innerHTML=d.quotable_segments.map(s=>`<div class="seg"><b>${esc(s.id)} (${esc(s.role)})</b>: ${esc(s.text)}</div>`).join('');
}
async function loadRev(){
  const d=await(await fetch('/api/review')).json();
  document.getElementById('revTitle').textContent='Run: '+d.run;
  document.getElementById('revRq').textContent=d.research_question+' · '+d.events+' events';
  const st=document.getElementById('revStatus');st.textContent=d.status;st.className='pill '+(d.status==='waiting'?'waiting':'done');
  document.getElementById('revStage').textContent='Stage: '+d.stage;
  document.getElementById('revQs').innerHTML=d.checkpoints.map(c=>`<div><b>#${c.seq}</b> ${esc(c.summary)}<ul>${c.questions.map(q=>`<li>${esc(q)}</li>`).join('')}</ul></div>`).join('');
  document.getElementById('revAnswers').innerHTML=d.answers.map(a=>`<span class="pill done">${esc(a)}</span>`).join('');
  document.getElementById('revProps').innerHTML=d.proposals.map(p=>`<div style="padding:8px 0;border-top:1px solid var(--line)"><b>${esc(p.id)}: ${esc(p.label)}</b> (${esc(p.status)})<div style="color:var(--mut)">${esc(p.definition)}</div>${p.status==='proposed'?`<div class="row" style="margin-top:6px"><button class="btn ok" onclick="revAct('/api/review/approve',{id:'${esc(p.id)}'})">Approve</button><button class="btn bad" onclick="revAct('/api/review/reject',{id:'${esc(p.id)}'})">Reject</button></div>`:''}</div>`).join('');
  document.getElementById('revLog').innerHTML=(d.activity||[]).slice().reverse().map(x=>`<li>${esc(x)}</li>`).join('');
}
async function revAct(url,body){await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});await loadRev();}
async function sendAns(){const v=document.getElementById('ansInput').value.trim();if(!v)return;document.getElementById('ansInput').value='';await revAct('/api/review/answer',{text:v});}
runPrep();loadRev();
const qtab=new URLSearchParams(location.search).get('tab');if(qtab)jump(qtab);
</script></body></html>"""


async def home(_req: Request):
    return HTMLResponse(
        DASHBOARD_HTML.replace("__SVG__", FIG_SVG)
        .replace("__RAW__", json.dumps(SAMPLE_RAW))
        .replace("__XLSX_ROWS__", _excel_preview_rows(R1))
    )


async def embed_multi(_req: Request):
    return HTMLResponse(CMP_HTML)


async def embed_bench(_req: Request):
    return HTMLResponse(EVAL_HTML)


async def dl_xlsx(_req: Request):
    return FileResponse(XLSX_PATH, filename="appendix_b5_export.xlsx")


async def dl_svg(_req: Request):
    return FileResponse(SVG_PATH, filename="data_structure.svg")


async def api_prep(req: Request):
    body = await req.json()
    cleaned, mapping = anonymize_text(body.get("text", ""), hospitals=body.get("hospitals") or [])
    doc = build_document("ENT_DEMO", cleaned, ["I", "Me"], 2000, source_type=body.get("source_type", "interview"))
    return JSONResponse({
        "anonymized_text": cleaned,
        "redaction_map": mapping,
        "speakers_detected": doc["speakers"],
        "source_type": doc["source_type"],
        "quotable_segments": [{"id": s["id"], "role": s["role"], "speaker": s["speaker"], "text": s["text"]} for s in doc["segments"]],
    })


async def api_review(_req: Request):
    return JSONResponse(REVIEW_STATE)


async def api_approve(req: Request):
    body = await req.json()
    for p in REVIEW_STATE["proposals"]:
        if p["id"] == body.get("id"):
            p["status"] = "active (approved)"
            REVIEW_STATE["activity"].append(f"human:faculty approved {p['id']} ({p['label']})")
    REVIEW_STATE["events"] += 1
    return JSONResponse({"ok": True})


async def api_reject(req: Request):
    body = await req.json()
    REVIEW_STATE["proposals"] = [p for p in REVIEW_STATE["proposals"] if p["id"] != body.get("id")]
    REVIEW_STATE["activity"].append(f"human:faculty rejected {body.get('id')}")
    REVIEW_STATE["events"] += 1
    return JSONResponse({"ok": True})


async def api_answer(req: Request):
    body = await req.json()
    txt = body.get("text", "")
    REVIEW_STATE["answers"].append(txt)
    REVIEW_STATE["activity"].append(f"human:faculty answered: '{txt}'")
    REVIEW_STATE["events"] += 1
    return JSONResponse({"ok": True})


async def api_resume(_req: Request):
    REVIEW_STATE["status"] = "open"
    REVIEW_STATE["activity"].append("human:faculty resumed run")
    REVIEW_STATE["events"] += 1
    return JSONResponse({"ok": True})


async def api_stage(_req: Request):
    REVIEW_STATE["status"] = "open"
    prev = REVIEW_STATE["stage"]
    REVIEW_STATE["stage"] = "first_order" if prev == "calibrate" else "themes"
    REVIEW_STATE["activity"].append(f"human:faculty moved stage {prev} -> {REVIEW_STATE['stage']}")
    REVIEW_STATE["events"] += 1
    return JSONResponse({"ok": True})


app = Starlette(
    routes=[
        Route("/", home),
        Route("/embed/multi", embed_multi),
        Route("/embed/bench", embed_bench),
        Route("/download/xlsx", dl_xlsx),
        Route("/download/svg", dl_svg),
        Route("/api/prep", api_prep, methods=["POST"]),
        Route("/api/review", api_review),
        Route("/api/review/approve", api_approve, methods=["POST"]),
        Route("/api/review/reject", api_reject, methods=["POST"]),
        Route("/api/review/answer", api_answer, methods=["POST"]),
        Route("/api/review/resume", api_resume, methods=["POST"]),
        Route("/api/review/stage", api_stage, methods=["POST"]),
    ]
)

if __name__ == "__main__":
        import os
        uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8765")))
