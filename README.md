# CyberRisk AI

![tests](https://img.shields.io/badge/tests-42%20passed-brightgreen) ![python](https://img.shields.io/badge/python-3.11-blue) ![AI](https://img.shields.io/badge/AI-100%25%20local-6f42c1) ![ISO](https://img.shields.io/badge/ISO%2FIEC-27005%20%7C%2027001-1f3a5f)

**AI-assisted cybersecurity risk management, 100 % local.**
CyberRisk AI reads a case study (PDF or DOCX) and a configuration that defines the assessment
criteria, then produces an ISO/IEC 27005-aligned **Risk Assessment Report**, a **Risk Register**
and a **Risk Treatment Plan** (ISO/IEC 27001:2022 Annex A controls). The AI model runs on the
analyst's own computer through [Ollama]: no document leaves the machine.

Team project – ENSA Tanger, Cybersecurity and Cyber Intelligence:
Naoual Wafiq, Safae Sahih, Sanae Nhari, Rihab Zouiliga, Alaa El Karma, Mariam Cheikh.

## How it works

| Step | Done by | What happens |
|---|---|---|
| 1. Read documents | Python | Text extraction page by page (OCR for scanned pages), split into numbered sentences. Sentences that give orders to an AI tool (prompt injection) are removed and logged. |
| 2. Extract facts | **AI** | The model labels each sentence: asset, existing control, weakness, incident, threat, context. The quote of each fact is the original sentence, so evidence is exact. |
| 3. Verify evidence | Python | Quote check, correction of frequent type confusions (e.g. a weakness labelled as an asset), duplicates, asset inventory. |
| 4. Context & assets | **AI** + Python | Organisation context, asset criticality and C/I/A needs, information gaps. Python fills the organisation name and size from the document when the model misses them. |
| 5. Risk scenarios | **AI** + Python | One scenario per weakness (actor → event → vulnerability → consequences), with proposed likelihood and impact. Python merges copied scenarios and asks again for uncovered weaknesses. |
| 6. Risk scoring | Python | Score = likelihood × impact, level and acceptance decision from the configuration. Never done by the AI. |
| 7. Treatments | **AI** | Treatment option, Annex A controls (with keyword suggestions from the configuration), action, owners, expected residual values. |
| 8. Residual risk | Python | Control references checked against the 93 Annex A controls, residual values bounded by rules, priority and deadline. |
| Validation | **Analyst** | Every risk and treatment can be corrected, validated or rejected in the interface; every change is in the audit log. |

The pipeline can be run from the interface (backend directly) or orchestrated by **n8n**
(`n8n/workflows/`), which calls the 8 stages through the REST API.

## Quick start on Windows (no Docker)

Requirements: Python 3.11, [Ollama] with a model (`ollama pull qwen2.5:3b`, or `qwen2.5:7b`
with 16 GB of RAM and ~5 GB of free disk space). Optional: Node.js 24 LTS and `npm install -g n8n`.

1. Unzip the project, open the folder, double-click **`start_windows.bat`**.
   The first start creates the `.env` file (random API key, you choose the interface password)
   and installs the Python libraries.
2. The interface opens at <http://127.0.0.1:8501>. Sign in, check **System status**
   (release 1.0.0, Ollama online, model available).
3. **New assessment** → upload the case study → keep or edit the two pre-filled inputs
   (Part A: criteria, Part B: analyst instructions) → **Start risk assessment**.
4. Follow the progress in **Assessments**, validate the risks and treatments, then generate the
   reports in the **Reports** tab.

With n8n: double-click **`start_windows_with_n8n.bat`**, open <http://127.0.0.1:5678>, import
`n8n/workflows/cyberrisk_pipeline_local.json`, publish it, then choose “n8n workflow” when you
start an assessment. To stop everything: **`stop_windows.bat`**.

Typical duration on a laptop CPU (i5, 16 GB, qwen2.5:3b) for a 3-page case study: 20 to 45 min.

## Docker (server installation)

```bash
cp .env.example .env        # set API_KEY, APP_PASSWORD, POSTGRES_PASSWORD
docker compose up -d        # backend, interface, PostgreSQL, n8n
```
Ollama runs on the host (`OLLAMA_URL=http://host.docker.internal:11434`) so it can use the GPU.

## Configuration

* `config/assessment_config.yaml` – **Part A**: scope, scales, risk levels, acceptance criteria,
  treatment options, keyword → control suggestions, AI settings (`extraction_mode: sentences`).
  It is validated before any analysis (for example, the risk levels must be ordered).
* `config/analyst_instructions.md` – **Part B**: role, method and rules given to the AI.
* `config/catalogues/iso27001_2022_annex_a.json` – the 93 Annex A controls.

Both inputs can be changed for each assessment in the interface; the exact text used is stored
with the assessment (“Prompt used” tab).

## Quality checks

```bash
cd backend && python -m pytest -q                     # 42 automated tests (fake AI, no Ollama needed, also run by GitHub Actions)
python scripts/evaluate.py --assessment 1 --expected my_reference_answer.yaml
```
`evaluate.py` compares an assessment with a reference answer written by the team before the
analysis (recall of assets, vulnerabilities and risks, rejected quotes, prompt-injection test).
The format of a reference answer is shown in `backend/tests/fixtures/atlas_expected_results.yaml`.

## Documents supported

The platform analyses **any case study** given as PDF or DOCX (one or several files):

* text PDFs, tables (each row is kept with its column names), DOCX paragraphs and tables;
* running headers, footers and page numbers are removed; words cut at the end of a line and
  bullet lists are handled;
* documents in **English or French** (the results are written in English);
* scanned pages are read by OCR when Tesseract is installed (shown in System status);
* every document is **checked before the analysis**: readable or not, pages, sentences, language,
  prompt injections found, and estimated duration on this computer.

## Repository

```
backend/    FastAPI API, pipeline (8 stages), risk engine, validation, report generators, tests
frontend/   Streamlit interface
config/     Part A (YAML), Part B (instructions), Annex A catalogue
n8n/        n8n workflows (Docker and local versions)
data/       runtime data: database, uploaded documents, generated reports (created automatically)
scripts/    evaluation, Ollama test, demo
docs/       project report (CyberRisk_AI_Rapport_de_projet.pdf)
```

## Security notes

* Everything runs locally; with the Windows launcher the backend and the interface listen on 127.0.0.1 only.
* Every API call requires the `X-API-Key` header; the interface is password-protected
  (5 attempts per session). Keep the `.env` file private – it is excluded from Git.
* Uploads are limited in size and type; report downloads are protected against path traversal.
* Document text is always passed to the AI as data; sentences addressed to AI tools are removed.
* Results are decision support: a qualified analyst must validate them before use.

[Ollama]: https://ollama.com
