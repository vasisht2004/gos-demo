"""Priority 5: Web review screen for researchers (replaces CLI ``qls respond`` / ``qls resume``).

Starts a local HTTP server (``qls serve RUN``) exposing JSON endpoints backed by
``Session(project, run, human_actor)`` and a clean single-page review UI where
faculty can approve/reject codebook proposals, revise/reject objects, answer
checkpoint questions, resume runs, and advance stages with buttons.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .project import Project
from .report import build as build_report
from .session import Session
from .util import QlsError


def _review_payload(p: Project, run: str) -> dict[str, Any]:
    s = Session(p, run, "reviewer:web")
    rep = build_report(s)
    evs = p.ledger.events(run)
    last = max([e["seq"] for e in evs if e["action"] in ("resume", "setup")] or [0])
    new_evs = [e for e in evs if e["seq"] > last]
    checkpoints = [
        {"seq": e["seq"], "actor": e["actor"], "summary": e["params"].get("summary", ""),
         "questions": e["params"].get("questions") or []}
        for e in new_evs if e["action"] == "checkpoint"
    ]
    return {
        "run": run,
        "status": rep["status"],
        "stage": s.stage(),
        "stages": [x["id"] for x in s.m.stages],
        "intent": rep["intent"],
        "counts": rep["counts"],
        "levels": rep["levels"],
        "checkpoints": checkpoints,
        "proposals": [c for c in rep["codebook"] if c["status"] == "proposed"],
        "codebook": rep["codebook"],
        "memos": rep["memos"],
        "tree": rep["tree"],
        "unplaced": rep["unplaced"],
        "open": rep["open"],
    }


REVIEW_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GOS Researcher Review</title>
<style>
:root{--bg:#f8fafc;--card:#fff;--fg:#0f172a;--mut:#64748b;--line:#e2e8f0;--acc:#2563eb;--ok:#16a34a;--bad:#dc2626}
body{font:14px/1.5 system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);margin:0;padding:20px}
.wrap{max-width:1200px;margin:0 auto}
.top{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:14px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button{padding:7px 13px;border:1px solid var(--line);border-radius:7px;background:#fff;cursor:pointer;font-weight:600}
button.primary{background:var(--acc);color:#fff;border-color:var(--acc)}
button.ok{background:var(--ok);color:#fff;border-color:var(--ok)}
button.bad{background:var(--bad);color:#fff;border-color:var(--bad)}
input,textarea{padding:7px 10px;border:1px solid var(--line);border-radius:7px;font:inherit;width:100%;box-sizing:border-box}
.item{border-top:1px solid var(--line);padding:12px 0}.item:first-child{border-top:none}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;background:#e2e8f0}
.pill.waiting{background:#fef3c7;color:#92400e}.pill.open{background:#dcfce7;color:#166534}
.toast{position:fixed;bottom:20px;right:20px;background:#0f172a;color:#fff;padding:10px 16px;border-radius:8px;display:none}
.mut{color:var(--mut);font-size:13px}
details{margin:6px 0}summary{cursor:pointer;font-weight:600}
</style></head>
<body><div class="wrap">
<div class="top">
  <div><h1 id="title">Run Review</h1><div class="mut" id="rq"></div></div>
  <div class="row">
    <span id="badge" class="pill"></span>
    <span id="stageBadge" class="pill"></span>
    <button class="ok" onclick="action('/api/resume',{note:'resumed via web review'})">Resume Run</button>
    <button class="primary" onclick="action('/api/stage',{stage:'next',reason:'stage approved via web review'})">Next Stage</button>
  </div>
</div>

<div class="card">
  <h2>Checkpoint Questions &amp; Direction</h2>
  <div id="checkpoints"></div>
  <div class="row" style="margin-top:10px">
    <input id="answerText" placeholder="Write answer / guidance for the agent..." style="flex:1">
    <button class="primary" onclick="sendAnswer()">Send Answer</button>
  </div>
</div>

<div class="card">
  <h2>Pending Codebook Proposals</h2>
  <div id="proposals"></div>
</div>

<div class="card">
  <h2>Objects (Revise / Reject)</h2>
  <div id="objects"></div>
</div>

<div class="card">
  <h2>Uncertainty &amp; Negative-Case Memos</h2>
  <div id="memos"></div>
</div>
</div>
<div id="toast" class="toast"></div>
<script>
const RUN = __RUN__;
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function toast(msg){const t=document.getElementById('toast');t.textContent=msg;t.style.display='block';setTimeout(()=>t.style.display='none',3000);}
async function action(url, body){
  const r = await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d = await r.json();
  toast(d.ok ? 'Saved (event #' + (d.event ?? '') + ')' : ('Error: ' + d.error));
  await load();
}
async function sendAnswer(){
  const txt = document.getElementById('answerText').value.trim();
  if(!txt) return;
  document.getElementById('answerText').value = '';
  await action('/api/answer', {text: txt});
}
function rejectObj(id){
  const reason = prompt('Reason for rejecting ' + id + ':');
  if(reason) action('/api/reject', {id, reason});
}
function reviseObj(id, oldLabel){
  const label = prompt('New label for ' + id + ':', oldLabel);
  if(label === null) return;
  const reason = prompt('Reason for revising ' + id + ':');
  if(reason) action('/api/revise', {id, fields:{label}, reason});
}
function renderNode(n){
  const kids = n.children ? n.children.map(renderNode).join('') : (n.quotes||[]).map(q=>`<div class="mut">“${esc(q.text)}” (${esc(q.source)})</div>`).join('');
  return `<details open><summary>${esc(n.id)} ${esc(n.label)}
    <button onclick="reviseObj('${esc(n.id)}','${esc(n.label)}')">Revise</button>
    <button class="bad" onclick="rejectObj('${esc(n.id)}')">Reject</button></summary>
    <div style="padding-left:16px">${kids}</div></details>`;
}
async function load(){
  const d = await (await fetch('/api/run')).json();
  document.getElementById('title').textContent = 'Run: ' + d.run;
  document.getElementById('rq').textContent = d.intent.research_question || '';
  const b = document.getElementById('badge'); b.textContent = d.status; b.className = 'pill ' + d.status;
  document.getElementById('stageBadge').textContent = 'Stage: ' + (d.stage || 'none');
  document.getElementById('checkpoints').innerHTML = d.checkpoints.length
    ? d.checkpoints.map(c=>`<div class="item"><b>#${c.seq} (${esc(c.actor)})</b><div>${esc(c.summary)}</div><ul>${c.questions.map(q=>`<li>${esc(q)}</li>`).join('')}</ul></div>`).join('')
    : '<div class="mut">No open checkpoint questions since last resume.</div>';
  document.getElementById('proposals').innerHTML = d.proposals.length
    ? d.proposals.map(p=>`<div class="item"><b>${esc(p.id)} ${esc(p.label)}</b><div class="mut">${esc(p.definition)}</div>
        <div class="row" style="margin-top:6px">
          <button class="ok" onclick="action('/api/approve',{id:'${esc(p.id)}'})">Approve</button>
          <button class="bad" onclick="rejectObj('${esc(p.id)}')">Reject</button>
        </div></div>`).join('')
    : '<div class="mut">No pending codebook proposals.</div>';
  document.getElementById('objects').innerHTML = d.tree.map(renderNode).join('') || '<div class="mut">No hierarchy objects yet.</div>';
  const hi = d.memos.filter(m=>m.kind==='uncertainty'||m.kind==='negative-case');
  document.getElementById('memos').innerHTML = (hi.length?hi:d.memos).map(m=>`<div class="item"><b>${esc(m.id)}</b> (${esc(m.kind)}) — ${esc(m.text)}</div>`).join('') || '<div class="mut">No memos.</div>';
}
load();
</script></body></html>"""


def create_app(project: Project, run: str, actor: str | None = None):
    """Build a Starlette ASGI application for researcher review actions."""
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse
    from starlette.routing import Route

    human_actor = actor or f"human:{os.environ.get('USER', 'researcher')}"

    def _sess() -> Session:
        return Session(project, run, human_actor)

    async def index(_req: Request):
        return HTMLResponse(REVIEW_HTML.replace("__RUN__", json.dumps(run)))

    async def api_run(_req: Request):
        try:
            return JSONResponse(_review_payload(project, run))
        except QlsError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_approve(req: Request):
        body = await req.json()
        return JSONResponse(_sess().approve(body["id"], body.get("edits"), body.get("note", "")))

    async def api_reject(req: Request):
        body = await req.json()
        if not str(body.get("reason") or "").strip():
            return JSONResponse({"ok": False, "error": "reason is required"}, status_code=400)
        return JSONResponse(_sess().reject(body["id"], body["reason"]))

    async def api_revise(req: Request):
        body = await req.json()
        if not str(body.get("reason") or "").strip():
            return JSONResponse({"ok": False, "error": "reason is required"}, status_code=400)
        return JSONResponse(_sess().revise(body["id"], body.get("fields") or {}, body["reason"]))

    async def api_answer(req: Request):
        body = await req.json()
        return JSONResponse(_sess().answer(body["text"]))

    async def api_resume(req: Request):
        body = await req.json()
        return JSONResponse(_sess().resume(body.get("note", "")))

    async def api_stage(req: Request):
        body = await req.json()
        return JSONResponse(_sess().set_stage(body.get("stage", "next"), body.get("reason", "")))

    routes = [
        Route("/", index),
        Route("/api/run", api_run),
        Route("/api/approve", api_approve, methods=["POST"]),
        Route("/api/reject", api_reject, methods=["POST"]),
        Route("/api/revise", api_revise, methods=["POST"]),
        Route("/api/answer", api_answer, methods=["POST"]),
        Route("/api/resume", api_resume, methods=["POST"]),
        Route("/api/stage", api_stage, methods=["POST"]),
    ]
    return Starlette(routes=routes)


def serve(project: Project, run: str, host: str = "127.0.0.1", port: int = 8765, actor: str | None = None) -> None:
    import uvicorn

    app = create_app(project, run, actor=actor)
    uvicorn.run(app, host=host, port=port)
