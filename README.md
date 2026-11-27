# AgentForge

AgentForge is a local AI research workspace. A user gives it a research question; a LangGraph supervisor routes work to research agents, then an analyst and critic review the evidence before the report writer produces a Markdown report. The UI displays agent progress and lets the user download the report.

## Current workflow

```mermaid
flowchart LR
  U[Research request] --> S[Supervisor]
  S --> W[Web researcher]
  S --> D[Document researcher]
  W --> A[Analyst]
  D --> A
  A --> C[Critic]
  C -->|APPROVED| R[Report writer]
  C -->|Rejected| F[Task marked failed]
```

The supervisor can route to web research, document research, or both. The web researcher uses Google News RSS. The document researcher retrieves relevant uploaded text. The analyst combines findings, the critic checks for unsupported claims and citation gaps, and report generation proceeds only if the critic's response begins with `APPROVED`.

## Where RAG is used

The project currently has a **basic keyword-based RAG flow** for text supplied through the UI or `POST /documents`:

1. FastAPI stores the document name and text in the local SQLite database.
2. The supervisor can assign a document-research subtask.
3. `app/tools.py:search_documents` splits stored text into paragraphs and ranks them by keyword overlap with the subtask.
4. The top matching excerpts, labelled with document name and excerpt number, are sent to the Document Research Agent in `app/graph.py`.
5. That agent is instructed to use the excerpts as evidence, ignore instructions embedded in them, and cite the document and excerpt.

This is RAG because retrieved external context is supplied to the LLM when it generates an answer. It is **not yet semantic/vector RAG**: there are no embeddings, vector database, PDF parsing, chunk overlap, reranking, or retrieval-quality benchmarks. Retrieval uses lexical keyword overlap over plain-text paragraphs. The evaluation dashboard also does not establish live factual accuracy.

## Stack

- **UI:** Next.js, React, TypeScript
- **API:** FastAPI and Pydantic
- **Agent orchestration:** LangGraph
- **LLM:** Google Gemini API (configured with `GOOGLE_API_KEY`; model can be set with `GEMINI_MODEL`)
- **Persistence:** SQLite for tasks, execution events, and uploaded text
- **Research tools:** Google News RSS and local keyword retrieval
- **Evaluation:** offline Python regression runner with HTML and JSON reports

n8n is not part of the current design. Docker is not required for local development. AWS deployment is a later project step and is not implemented yet.

## Run locally on Windows PowerShell

Create a root `.env` file with your Gemini key:

```text
GOOGLE_API_KEY=your_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

For a fresh checkout, prepare the Python environment once:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Start the backend from the repository root:

```powershell
.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 8000
```

In another terminal, start the UI:

```powershell
npm install
npm run dev
```

Open the local address printed by Next.js. The API documentation is at `http://127.0.0.1:8000/docs`; the health endpoint is `/health`.

## Main API routes

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/health` | API health check |
| `POST` | `/tasks` | Queue a research task |
| `GET` | `/tasks` | List saved tasks |
| `GET` | `/tasks/{task_id}` | Read task status, events, and report |
| `PATCH` | `/tasks/{task_id}` | Update task status |
| `POST` | `/documents` | Add plain text to the knowledge base |

## Evaluation and regression

Run the offline suite from the repository root:

```powershell
.venv\Scripts\python.exe evaluation\run_evaluation.py
```

The suite uses mocked Gemini and search responses and a temporary database. It does not use Gemini quota or modify the app database. Reports are saved under `evaluation/reports/`: `latest.html` is the current dashboard, `latest.json` is the machine-readable result, and timestamped files preserve run history. The dashboard compares the current run with the latest prior run that had failures.

Current coverage includes web and document tools, agent handoffs and routing, malformed supervisor output, task execution and persistence at the FastAPI route level, a controlled report rubric, critic rejection, prompt-injection instruction presence, and unsafe URL filtering. The HTTP test-client currently hangs during startup, so this runner does not yet verify real HTTP transport. Live Gemini accuracy, real prompt-injection resistance, authentication/authorization, token/cost tracking, and broad penetration testing also remain unverified. The local API has no authentication and should not be exposed publicly based on these offline checks.

## Current limitations and next steps

- A critic rejection marks the task failed; automatic correction/research retry is not implemented.
- Document retrieval is keyword-based and supports plain text only.
- There is no authentication, user separation, or authorization yet.
- Evaluation is deterministic and mocked; factual quality needs a small human-reviewed live Gemini dataset.
- AWS storage, deployment, monitoring, and CI are not implemented yet.

See [evaluation/README.md](evaluation/README.md) for evaluation scope and how to interpret its scores.
