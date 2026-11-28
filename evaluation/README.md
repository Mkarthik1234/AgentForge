# AgentForge evaluation

Run the repeatable offline regression suite from the repository root:

```powershell
.venv\Scripts\python.exe evaluation\run_evaluation.py
```

The runner uses fixed model and web-search fixtures, creates a temporary SQLite database, and leaves the application's database and Gemini quota untouched. It writes `reports/latest.html` and `reports/latest.json`, plus timestamped `run-<UTC timestamp>.html/.json` files so prior results remain available for regression comparison.

The current suite checks web search parsing and failure handling, document retrieval, each workflow layer and its evidence handoffs, supervisor routing/fallback behavior, task route/background execution and persistence, a controlled report rubric, selected input/database safety cases, critic rejection behavior, document prompt-injection instruction presence, and source URL schemes. The timestamped run history preserves the initial failing findings and subsequent passing run. The latest dashboard compares the current run with the most recent prior run that had failures.

## Interpreting results

This is a deterministic local regression suite, not proof that live Gemini answers are factually correct. The API checks launch a temporary local Uvicorn subprocess and exercise endpoints over HTTP with a temporary SQLite database; the mocked workflow avoids Gemini calls. The suite does not yet measure current-source accuracy, LLM-as-judge scores, real prompt-injection resistance, deployed Cognito/API Gateway authorization, human approval, live latency, token use, or cost. Local API mode has no authentication; only expose the AWS API after deploying and verifying its Cognito JWT authorizer.

For future regressions, compare the timestamped JSON runs and check statuses whenever agent prompts or tools change. A separate live evaluation should use a small fixed question set and human-reviewed reference evidence before claiming factual-quality scores.
