import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook
from starlette.testclient import TestClient

from qls.anonymize import Anonymizer, anonymize_text, load_anon_spec
from qls.benchmark import benchmark_to_html, evaluate_report, load_gold
from qls.cli import build_parser
from qls.exports import export_qdpx, to_excel, to_figure_svg, write_figure
from qls.ingest import build_document
from qls.labels import parse_level_names
from qls.multi import build_comparison_data, comparison_to_html, load_questions
from qls.probes import run_probes, save_manual_probe
from qls.project import Project
from qls.report import to_html, to_markdown
from qls.web import create_app


def _sample_report(run_id: str, rq: str, concept_label: str, theme_label: str, dim_label: str,
                   quote_text: str, unit: str = "P01:s001", source_type: str = "interview",
                   start: int = 10, end: int = 50) -> dict:
    return {
        "run": run_id,
        "method": "Gioia methodology",
        "intent": {"research_question": rq, "stance": "inductive"},
        "status": "open",
        "parent": None,
        "fork_at": None,
        "levels": ["concept", "theme", "dimension"],
        "counts": {"concept": 1, "theme": 1, "dimension": 1, "quote": 1},
        "events": 5,
        "actors": {"agent:scholar-1": 5},
        "state_hash": "sha256:0123456789abcdef0123456789abcdef",
        "tree": [
            {
                "id": "D-1",
                "type": "dimension",
                "label": dim_label,
                "description": "Top dimension",
                "answers": ["Directly addresses RQ"],
                "children": [
                    {
                        "id": "T-1",
                        "type": "theme",
                        "label": theme_label,
                        "description": "Mid theme",
                        "reason": "groups concepts",
                        "children": [
                            {
                                "id": "C-1",
                                "type": "concept",
                                "label": concept_label,
                                "description": "Informant concept",
                                "reason": "grounded",
                                "quotes": [
                                    {
                                        "quote": "Q-1",
                                        "source": "P01",
                                        "unit": unit,
                                        "start": start,
                                        "end": end,
                                        "text": quote_text,
                                        "reason": "explicitly stated",
                                        "source_type": source_type,
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        ],
        "unplaced": {},
        "memos": [{"id": "M-1", "kind": "uncertainty", "level": "note", "by": "agent:s1", "about": ["C-1"], "text": "Check scope"}],
        "codebook": [{"id": "CB-1", "label": concept_label, "status": "proposed", "version": None,
                      "definition": "When doctors adapt workflow", "use_when": "workflow change", "not_when": ""}],
        "decisions": [],
        "open": [],
    }


def test_me_and_doctor_speaker_roles():
    txt = "Me: Tell me about ENT referrals.\nDoctor: Patients come from Shelvi and Zydus daily.\nMe: How many?\nDoctor: About twenty."
    doc = build_document("ENT1", txt, ["I"], 2000)
    assert doc["speakers"] == {"Me": "interviewer", "Doctor": "informant"}
    assert len(doc["segments"]) == 2
    assert "Shelvi" in doc["segments"][0]["text"]
    assert doc["segments"][0]["question"] == "Tell me about ENT referrals."


def test_anonymize_hospitals_doctors_and_ingest(tmp_path):
    spec = tmp_path / "anon.yaml"
    spec.write_text("hospitals:\n  - Shelvi\n  - Zydus\nreplacements:\n  Dr. Mehta: '[DOCTOR_1]'\n", encoding="utf-8")
    repl, hosps = load_anon_spec(spec)
    raw = "Me: Where did you train?\nDoctor: At Shelvi Hospital and Zydus, with Dr. Mehta (mehta@clinic.org, 9876543210)."
    cleaned, used = anonymize_text(raw, replacements=repl, hospitals=hosps)
    assert "Shelvi" not in cleaned
    assert "Zydus" not in cleaned
    assert "Mehta" not in cleaned
    assert "mehta@clinic.org" not in cleaned
    assert "9876543210" not in cleaned
    assert "[DOCTOR_1]" in cleaned

    p = Project.init(tmp_path / "study", "ent")
    f = tmp_path / "ent1.txt"
    f.write_text(raw, encoding="utf-8")
    res = p.ingest(f, anonymize=True, anon_replacements=repl, anon_hospitals=hosps)
    assert res["redactions"] >= 4
    stored = p.ledger.source("ent1")["text"]
    assert "Shelvi" not in stored and "Zydus" not in stored
    assert (p.root / ".qls_anon" / "ent1.json").exists()


def test_observation_notes_ingestion(tmp_path):
    p = Project.init(tmp_path / "study", "obs")
    f = tmp_path / "obs1.txt"
    f.write_text("## OPD Waiting Area\n\nThree patients waited over 40 minutes before triage.\n\nNurses batched paper forms.", encoding="utf-8")
    res = p.ingest(f, source_type="observation")
    assert res["source_type"] == "observation"
    assert res["segments"] == 2
    src = p.ledger.source("obs1")
    segs = [u for u in src["units"] if u["kind"] == "segment"]
    assert all(u["role"] == "observation" and u["source_type"] == "observation" for u in segs)


def test_multi_rq_comparison_and_same_quote_different_coding(tmp_path):
    qfile = tmp_path / "questions.yaml"
    qfile.write_text(
        "- id: access\n  question: How do patients navigate ENT care?\n"
        "- id: workload\n  question: How do doctors manage clinical load?\n",
        encoding="utf-8",
    )
    qs = load_questions(qfile)
    assert len(qs) == 2

    qtxt = "We triage urgent airway cases before routine follow-ups."
    r1 = _sample_report("rq_access", qs[0]["research_question"], "Urgency-based triage", "Access prioritization", "Care Pathways", qtxt)
    r2 = _sample_report("rq_workload", qs[1]["research_question"], "Cognitive load shifting", "Load buffering", "Clinician Adaptation", qtxt)
    cmp_data = build_comparison_data([r1, r2], paper_terms=True)
    assert cmp_data["stats"]["shared_by_all"] == 1
    assert cmp_data["stats"]["divergent_count"] == 1
    html_out = comparison_to_html(cmp_data)
    assert "Same Quote Coded Differently (1)" in html_out
    assert "Urgency-based triage" in html_out
    assert "Cognitive load shifting" in html_out


def test_probes_and_paper_benchmark(tmp_path):
    p = Project.init(tmp_path / "study", "bench")
    (p.root / "intent.yaml").write_text("research_question: How do ENT clinics organize referrals?\nmethod: gioia\n", encoding="utf-8")
    res = run_probes(p, "Kumar et al. 2021", dry_run=True)
    assert res["probe1"].exists() and res["probe2"].exists()
    save_manual_probe(p, "probe1", "No recall of Kumar et al. 2021 structure.")
    assert json.loads((p.root / "probes" / "probe1.json").read_text())["result"].startswith("No recall")

    gold_file = tmp_path / "gold.yaml"
    gold_file.write_text(
        """citation: "Kumar et al. 2021 Appendix B.5"
themes:
  - label: "Care Pathways"
    categories:
      - label: "Access prioritization"
        codes:
          - label: "Urgency-based triage"
            quotes:
              - "We triage urgent airway cases before routine follow-ups."
          - label: "Missing code example"
            quotes:
              - "Completely uncoded sentence from appendix."
""",
        encoding="utf-8",
    )
    gold = load_gold(gold_file)
    rep = _sample_report("r1", "How do ENT clinics organize referrals?", "Urgency-based triage",
                         "Access prioritization", "Care Pathways",
                         "We triage urgent airway cases before routine follow-ups.")
    score = evaluate_report(rep, gold, probes={"probe1": "Unknown"})
    assert score["evidence"]["matched_gold"] == 1
    assert score["evidence"]["recall"] == 0.5
    assert score["levels"]["theme"]["exact_or_strong"] == 1
    html_eval = benchmark_to_html(score)
    assert "Kumar et al. 2021 Appendix B.5" in html_eval
    assert "Memory &amp; Prior Contamination Probes" in html_eval


def test_team_exports_excel_figure_qdpx_and_paper_terms(tmp_path):
    assert parse_level_names(None, ["concept", "theme", "dimension"], paper_terms=True)["dimension"] == ("theme", "themes")
    rep = _sample_report("r1", "RQ?", "Urgent triage", "Patient sorting", "Access Logic",
                         "We triage urgent airway cases before routine follow-ups.",
                         source_type="observation", start=13, end=66)

    md = to_markdown(rep, paper_terms=True)
    assert "| Code | Category | Theme |" in md
    assert "[observation]" in md
    assert "code · category · theme" in to_html(rep, paper_terms=True)

    xlsx_path = to_excel(rep, tmp_path / "out.xlsx", paper_terms=True)
    wb = load_workbook(xlsx_path)
    assert "Data Structure" in wb.sheetnames
    headers = [c.value for c in wb["Data Structure"][1]]
    assert headers[:3] == ["Theme", "Category", "Code"]
    assert wb["Data Structure"].cell(row=2, column=7).value == "observation"

    svg_path = write_figure(rep, tmp_path / "fig.svg", paper_terms=True)
    svg_txt = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg_txt and "Access Logic" in svg_txt and "Code" in svg_txt

    # Test REFI-QDA .qdpx archive creation with mocked Session & Ledger
    p = Project.init(tmp_path / "qdpx_proj", "qdpx")
    src_text = "Observation: We triage urgent airway cases before routine follow-ups."
    p.ledger.add_source("P01", src_text, [{"id": "P01:s001", "kind": "segment", "start": 13, "end": 66}], "P01", {"source_type": "observation"})

    class FakeSession:
        def __init__(self, *a, **kw):
            self.run = {"config": {"sources": {"P01": 1}}}

    with patch("qls.session.Session", FakeSession), patch("qls.report.build", return_value=rep):
        qdpx = export_qdpx(p, "r1", tmp_path / "out.qdpx", paper_terms=True)

    with zipfile.ZipFile(qdpx) as zf:
        names = set(zf.namelist())
        assert "project.qde" in names and "sources/P01.txt" in names
        root = ET.fromstring(zf.read("project.qde"))
        ns = {"q": "urn:QDA-XML:project:1.0"}
        sels = root.findall(".//q:PlainTextSelection", ns)
        assert len(sels) == 1
        assert sels[0].attrib["startPosition"] == "13"
        assert sels[0].attrib["endPosition"] == "66"


def test_web_review_screen_buttons(tmp_path):
    p = Project.init(tmp_path / "web_proj", "web")
    rep = _sample_report("r1", "RQ?", "Urgent triage", "Patient sorting", "Access Logic", "Quote text")
    calls = []

    class FakeSession:
        def __init__(self, project, run, actor):
            self.actor = actor
            self.m = type("M", (), {"stages": [{"id": "calibrate"}, {"id": "first_order"}]})()

        def stage(self):
            return "calibrate"

        def approve(self, oid, edits=None, note=""):
            calls.append(("approve", oid, self.actor))
            return {"ok": True, "event": 10, "id": oid}

        def reject(self, oid, reason):
            calls.append(("reject", oid, reason))
            return {"ok": True, "event": 11, "id": oid}

        def answer(self, text):
            calls.append(("answer", text))
            return {"ok": True, "event": 12}

        def resume(self, note=""):
            calls.append(("resume", note))
            return {"ok": True, "event": 13}

        def set_stage(self, stage, reason=""):
            calls.append(("stage", stage))
            return {"ok": True, "event": 14, "stage": "first_order"}

    p.ledger.create_run("r1", "gioia", "h", {"research_question": "RQ?"}, {"sources": {}}, "db_r1")
    with patch("qls.web.Session", FakeSession), patch("qls.web.build_report", return_value=rep):
        client = TestClient(create_app(p, "r1", actor="human:faculty"))
        assert client.get("/").status_code == 200
        r = client.get("/api/run").json()
        assert r["run"] == "r1" and len(r["proposals"]) == 1
        assert client.post("/api/approve", json={"id": "CB-1"}).json()["ok"]
        assert client.post("/api/reject", json={"id": "C-1", "reason": "off topic"}).json()["ok"]
        assert client.post("/api/answer", json={"text": "Focus on triage"}).json()["ok"]
        assert client.post("/api/resume", json={"note": "go"}).json()["ok"]
        assert client.post("/api/stage", json={"stage": "next"}).json()["ok"]
    assert [c[0] for c in calls] == ["approve", "reject", "answer", "resume", "stage"]


def test_cli_parser_has_all_new_commands():
    ap = build_parser()
    assert ap.parse_args(["ingest", "a.txt", "--type", "observation", "--anonymize"]).source_type == "observation"
    assert ap.parse_args(["multi", "--question", "Q1", "--question", "Q2"]).prefix == "rq"
    assert ap.parse_args(["compare-runs", "r1", "r2", "--paper-terms"]).paper_terms is True
    assert ap.parse_args(["probe", "--citation", "Kumar et al. 2021", "--dry-run"]).dry_run is True
    assert ap.parse_args(["evaluate", "r1", "--gold", "g.yaml"]).judge == "lexical"
    assert ap.parse_args(["report", "r1", "--format", "xlsx", "--paper-terms"]).format == "xlsx"
    assert ap.parse_args(["figure", "r1", "-o", "f.svg"]).output == "f.svg"
    assert ap.parse_args(["export", "r1", "--format", "qdpx"]).format == "qdpx"
    assert ap.parse_args(["serve", "r1", "--port", "9000"]).port == 9000
    assert ap.parse_args(["agent", "r1", "--task", "calibrate", "--harness", "local"]).harness == "local"
