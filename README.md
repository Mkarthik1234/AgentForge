# AgentForge

AgentForge is an AI research workspace. A user gives it a research question; a LangGraph supervisor routes work to research agents, then an analyst and critic review the evidence before the report writer produces a Markdown report. The UI displays agent progress and lets the user download the report.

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
3. `backend/agentforge/tools.py:search_documents` splits stored text into paragraphs and ranks them by keyword overlap with the subtask.
4. The top matching excerpts, labelled with document name and excerpt number, are sent to the Document Research Agent in `backend/agentforge/graph.py`.
5. That agent is instructed to use the excerpts as evidence, ignore instructions embedded in them, and cite the document and excerpt.

This is RAG because retrieved external context is supplied to the LLM when it generates an answer. It is **not yet semantic/vector RAG**: there are no embeddings, vector database, PDF parsing, chunk overlap, reranking, or retrieval-quality benchmarks. Retrieval uses lexical keyword overlap over plain-text paragraphs. The evaluation dashboard also does not establish live factual accuracy.

## Stack

- **UI:** Next.js, React, TypeScript
- **API:** FastAPI and Pydantic
- **Agent orchestration:** LangGraph
- **LLM:** Google Gemini API (configured with `GOOGLE_API_KEY`; model can be set with `GEMINI_MODEL`)
- **Local persistence:** SQLite for tasks and uploaded text
- **AWS persistence:** DynamoDB for user-scoped tasks; private S3 for user-scoped documents
- **AWS orchestration:** API Gateway, Cognito JWT authentication, Lambda, SQS retries and a dead-letter queue
- **Research tools:** Google News RSS and local keyword retrieval
- **Evaluation:** offline Python regression runner with HTML and JSON reports

n8n is not part of the design. Docker is not required for local development. AWS resources are defined in `Infra/template.yaml` and provisioned with AWS SAM.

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
uvicorn agentforge.main:app --app-dir backend --reload --port 8000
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

Current coverage includes web and document tools, agent handoffs and routing, malformed supervisor output, real HTTP task submission/status polling/result retrieval against an isolated local Uvicorn server, a controlled report rubric, critic rejection, prompt-injection instruction presence, and unsafe URL filtering. Gemini and web results remain mocked, so live factual accuracy, real prompt-injection resistance, token/cost tracking, and broad penetration testing are unverified. Local API mode has no authentication; the AWS API is protected by API Gateway's Cognito JWT authorizer.

## Current limitations and next steps

- A critic rejection marks the task failed; automatic correction/research retry is not implemented.
- Document retrieval is keyword-based and supports plain text only.
- Local API mode intentionally has no authentication; the API Gateway deployment requires Cognito JWTs and scopes AWS data by Cognito user ID.
- Evaluation is deterministic and mocked; factual quality needs a small human-reviewed live Gemini dataset.
- AWS resource deployment and frontend hosting are not complete yet.

## AWS deployment architecture

The SAM template targets the account's assigned Sydney region (`ap-southeast-2`). It defines a Cognito user pool, authenticated HTTP API, FastAPI Lambda, SQS research worker and dead-letter handler, DynamoDB task table, private S3 document bucket, and a Secrets Manager secret for the Gemini key. The API stores tasks under the Cognito `sub` claim; uploaded document keys are scoped by the same user ID.

Local development continues to use SQLite by default. The AWS API Lambda sets `AGENTFORGE_STORAGE_BACKEND=aws`, writes tasks to DynamoDB, and enqueues work in SQS. The worker runs LangGraph outside the API request and saves progress. Local settings belong in ignored `.env` and `.env.local` files; copy `.env.example` and `.env.local.example` to start. Never commit actual API keys or AWS credentials.

When AWS Cognito and the API are deployed, set the three `NEXT_PUBLIC_*` values from `.env.local.example` in the local frontend environment (or the frontend hosting build settings). Set `FrontendOrigin` in the SAM stack to the exact deployed frontend origin so browser requests pass CORS.

The initial SAM stack already created the queues, table, and bucket. Updating the template changes the task table key from `task_id` to `(user_id, task_id)`, so CloudFormation replaces the old table. The current table was empty during planning; do not deploy the update if tasks have since been added that must be retained. The update also creates Cognito, Lambda, API Gateway, and Secrets Manager resources. The Gemini secret is created empty; set its value in Secrets Manager before running research. Cognito and Secrets Manager can incur charges outside their free usage allowances.

The backend Lambda runtime is Python 3.13. Local Windows dependencies include Botocore's CRT support for `aws login`; the Lambda dependency list omits that local credential extra and uses the Lambda execution role instead. Docker is not required, but Python has native dependencies, so build the Lambda package in a Linux environment such as WSL to ensure Linux-compatible wheels. The deployed frontend needs the Cognito pool ID, browser client ID, API URL, and matching frontend origin in its hosting environment. The SAM template defaults the allowed frontend origin to `http://localhost:3000` for local development.

See [evaluation/README.md](evaluation/README.md) for evaluation scope and how to interpret its scores.
