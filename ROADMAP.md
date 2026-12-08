# GOS Extensions — Roadmap & Step-by-Step Usage Guide

This repository extends [Gioia-on-steroids (GOS)](README.md) with 6 capabilities built for qualitative research teams working with multi-question corpora, published paper benchmarks (e.g., Kumar et al., 2021 Appendix B.5), sensitive clinical/ENT transcripts, and MAXQDA / Excel workflows.

---

## Quick Preview (No TypeDB or API Key Required)

To inspect all upgraded features in your browser immediately:

```bash
pip install -e ".[dev]"
pip install starlette uvicorn
python scripts/demo_showcase.py
```

Open **http://127.0.0.1:8765** to see:
1. **Multi-RQ Comparison** (same quotes coded differently across research questions)
2. **Paper Benchmark & Memory Probes** (Appendix B.5 scoring + `probe1` / `probe2`)
3. **Live ENT Data Prep & Anonymiser** (`Me:`/`Doctor:`, hospital/doctor masking, observation notes)
4. **Publication Data Structure Figure (`.svg`) & Excel Export (`.xlsx`)**
5. **Faculty Web Review Screen** (Approve / Reject / Answer / Resume / Next Stage buttons)

---

## Full Production Setup (Real Transcripts)

1. **Python 3.11+**:
   ```bash
   pip install -e ".[dev]"            # add .[dev,docling] for DOCX/PDF/audio
   ```
2. **TypeDB 3.12** running on `127.0.0.1:1729` (via `typedb server` or Docker `typedb/typedb:3.12.1`).
3. **Claude Code CLI** (`claude` on PATH) — or a **local OpenAI-compatible LLM** (`Ollama`, `vLLM`, `LM Studio`) using `--harness local`.
4. Verify installation:
   ```bash
   qls doctor
   pytest                             # 18 offline tests
   QLS_TYPEDB=127.0.0.1:1729 pytest   # all 33 tests including TypeDB integration
   ```

---

## How to Use Each Feature (Priority Order)

### Step 0 (Recommended Before Cloud APIs): Prepare & Anonymise Sensitive Data (Priority 3)

1. **Initialize a study project**:
   ```bash
   qls init my-ent-study
   cd my-ent-study
   ```
2. **Create an anonymisation map** (`anon.yaml`) for real hospitals and doctors:
   ```yaml
   hospitals:
     - Shelvi
     - Zydus
   replacements:
     Dr. Mehta: "[DOCTOR_1]"
   ```
3. **Ingest transcripts & field observation notes**:
   - Transcripts using `Me:` and `Doctor:` automatically assign `Me` as `interviewer` (never quoted) and `Doctor` as `informant` (quotable).
   - `--anonymize` masks hospital/doctor names, emails, and phone numbers **locally** before storing in `qls.db` (reversible mapping is saved privately in `.qls_anon/`).
   - `--type observation` marks researcher shadowing/field notes as `observation` rather than participant speech.
   ```bash
   qls ingest interviews/*.docx --anonymize --anon-map anon.yaml
   qls ingest field_notes/*.txt --type observation --anonymize --anon-map anon.yaml
   qls sources
   ```

---

### Priority 1: One Corpus, Several Research Questions Side-by-Side

Create `questions.yaml`:
```yaml
- id: access
  question: How do patients navigate ENT care pathways across hospitals?
- id: workload
  question: How do ENT doctors cope with clinical workload and bottlenecks?
```

Run GOS across all questions and generate a single comparison report:
```bash
qls multi --questions questions.yaml --run --calibration 3 -o reports/multi-comparison.html
```

Or compare any existing runs anytime:
```bash
qls compare-runs rq_access rq_workload --paper-terms -o reports/comparison.html
```
The HTML report shows:
- **Same Quote Coded Differently** across research questions
- **Passage Overlap** (which segments each RQ selected)
- **Side-by-Side Data Structures**
- **Agreement Metrics** (Jaccard, Rand, ARI, NMI, pairwise F1)

---

### Priority 2: Paper Benchmark (Appendix B.5) & Memory Probes

1. **Run the Memory & Prior Probes before coding** (ensures the model is not recalling published structures from memory):
   ```bash
   qls probe --citation "Kumar et al. 2021" --run rq_access
   # saves probes/probe1.json and probes/probe2.json (automatically shown by `qls site`)
   ```
2. **Enter Appendix B.5** using [`examples/appendix_b5_template.yaml`](examples/appendix_b5_template.yaml) (`theme -> category -> code -> quotes`).
3. **Score the run against the paper**:
   ```bash
   qls evaluate rq_access --gold appendix_b5.yaml --judge lexical -o reports/eval.html
   # or use --judge claude for LLM-based semantic equivalence scoring
   ```

---

### Priority 4: Team Outputs & Paper Terminology

- **Use paper terms** (`codes / categories / themes` instead of `concepts / themes / dimensions`) on any export via `--paper-terms` or custom `--level-names "code,category,theme"` (or `[labels]` in `qls.toml`).
- **Excel (Appendix B.5 format)**:
  ```bash
  qls report rq_access --format xlsx --paper-terms -o reports/rq_access.xlsx
  ```
- **Publication Data Structure Figure (`.svg` or `.png`)**:
  ```bash
  qls figure rq_access --paper-terms -o reports/rq_access-figure.svg
  ```
- **MAXQDA / REFI-QDA Export (`.qdpx`)**:
  ```bash
  qls export rq_access --format qdpx --paper-terms -o reports/rq_access.qdpx
  ```
- **Interactive Site**:
  ```bash
  qls site rq_access --paper-terms -o reports/rq_access-site.html
  ```

---

### Priority 5: Faculty Web Review Screen

Instead of typing `qls respond r1 --approve CB-1`:
```bash
qls serve rq_access --port 8765
```
Open `http://127.0.0.1:8765` in a browser to review checkpoint questions, **Approve / Reject / Revise** codebook proposals and objects, send guidance, and move to the next stage with buttons.

---

### Later: Running With a Local Model (Sensitive Data)

Run GOS completely locally using any OpenAI-compatible server (e.g., Ollama, LM Studio, vLLM) over the same strict MCP server:
```bash
qls pipeline rq_access --auto --calibration 3 \
  --harness local \
  --base-url http://localhost:11434/v1 \
  --model qwen2.5:32b
```
