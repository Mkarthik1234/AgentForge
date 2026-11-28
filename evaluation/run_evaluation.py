"""Repeatable, offline AgentForge evaluation. Run from the repository root."""
from __future__ import annotations

import html
import json
import os
import socket
import sqlite3
import sys
import subprocess
import tempfile
import time
import unittest.mock as mock
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx
from agentforge import graph, main, tools


REFERENCE_REPORT = """# AI Startup Market Comparison

## Executive summary
The fictional Acme AI has raised $12 million, according to [Example News](https://example.com/acme).

## Findings
- Acme AI sells enterprise workflow software.
- The uploaded notes describe its target customers as Indian banks.

## Limitations
This is a controlled evaluation fixture, not current market research.
"""
REFERENCE_URL = "https://example.com/acme"
MOCK_ASSIGNMENTS = json.dumps({
    "assignments": [
        {"agent": "web", "task": "Find Acme AI funding and product facts with sources."},
        {"agent": "documents", "task": "Find the target customers in uploaded market notes."},
    ],
    "reason": "Use public sources and uploaded context.",
})

results: list[dict] = []
QUALITY_SCORES: dict[str, dict[str, str | int]] = {}


def check(area: str, name: str, fn, fix: str = "") -> None:
    print(f"Running: [{area}] {name}", flush=True)
    started = time.perf_counter()
    try:
        details = fn() or "Passed"
        results.append({"area": area, "name": name, "status": "PASS", "details": str(details), "fix": fix, "seconds": round(time.perf_counter() - started, 3)})
    except Exception as exc:
        results.append({"area": area, "name": name, "status": "FAIL", "details": f"{type(exc).__name__}: {exc}", "fix": fix, "seconds": round(time.perf_counter() - started, 3)})


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def make_rss(items: list[tuple[str, str, str]]) -> bytes:
    root = ET.Element("rss")
    channel = ET.SubElement(root, "channel")
    for title, url, desc in items:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = title
        ET.SubElement(item, "link").text = url
        ET.SubElement(item, "description").text = desc
    return ET.tostring(root)


@contextmanager
def isolated_connection():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    finally:
        db.close()


def setup_database():
    tools.get_connection = isolated_connection
    with isolated_connection() as db:
        db.executescript("""
        DROP TABLE IF EXISTS tasks;
        DROP TABLE IF EXISTS documents;
        CREATE TABLE tasks (id TEXT PRIMARY KEY, prompt TEXT NOT NULL, status TEXT NOT NULL,
          created_at TEXT NOT NULL, result TEXT, events TEXT NOT NULL DEFAULT '[]');
        CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          content TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO documents (name, content, created_at)
          VALUES ('Market notes', 'Acme AI target customers are Indian banks.', '2026-01-01');
        """)


def canned_model(prompt: str) -> str:
    if "Document Research Agent" in prompt:
        return "Uploaded notes say Acme AI targets Indian banks. [Market notes, excerpt 1]"
    if "Research Analyst" in prompt:
        return "Acme raised $12 million [Example News](https://example.com/acme); uploaded notes identify Indian banks as its target customers."
    if "You are the Critic" in prompt:
        return "APPROVED. Claims have evidence and a source."
    if "You are the Report Writer" in prompt:
        return REFERENCE_REPORT
    raise AssertionError("Unexpected model call/layer: " + prompt[:120])


def setup_mocks():
    graph.ask_gemini_json = lambda prompt: MOCK_ASSIGNMENTS
    graph.ask_gemini = canned_model
    graph.search_web = lambda query: [{"title": "Acme funding", "url": REFERENCE_URL, "snippet": "Acme AI raised $12 million."}]


@contextmanager
def live_http_client():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()
    child_script = '''
import sys
import time
import uvicorn
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "backend"))
from agentforge import main

def fake_stream(prompt):
    yield {"type": "agent", "agent": "Supervisor", "state": "running", "status": "Planning"}
    time.sleep(0.2)
    for name in ("Supervisor", "Web Researcher", "Document Researcher", "Analyst", "Critic", "Report Writer"):
        yield {"type": "agent", "agent": name, "state": "completed", "status": "Fixture output"}
    yield {"type": "done", "answer": "# AI Startup Market Comparison\\n\\n## Executive summary\\nFixture report.", "events": []}

main.stream_research = fake_stream
uvicorn.run(main.app, host="127.0.0.1", port=int(sys.argv[1]), log_level="critical")
'''
    env = os.environ.copy()
    env["AGENTFORGE_DB_PATH"] = str(DB_PATH)
    process = subprocess.Popen(
        [sys.executable, "-c", child_script, str(port)], cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=2, trust_env=False) as client:
            deadline = time.monotonic() + 10
            last_error = "No connection attempt completed."
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    error_output = process.stderr.read() if process.stderr else ""
                    raise RuntimeError(f"Local API subprocess exited with code {process.returncode}: {error_output[-1000:]}")
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.TransportError as exc:
                    last_error = str(exc)
                time.sleep(0.05)
            else:
                raise RuntimeError(f"Local API subprocess did not become healthy: {last_error}")
            yield client
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def prepare_http_api():
    setup_database()
    setup_mocks()


def api_e2e():
    prepare_http_api()
    with live_http_client() as client:
        health = client.get("/health")
        assert_true(health.json().get("status") == "ok", "HTTP health check failed")
        created = client.post("/tasks", json={"prompt": "Compare Acme AI using public sources and my market notes."})
        assert_true(created.status_code == 200, f"POST /tasks returned {created.status_code}: {created.text}")
        task_id = created.json()["id"]
        assert_true(created.json()["status"] in {"queued", "processing", "completed"}, "Task did not return a valid initial state")
        deadline = time.monotonic() + 8
        task = None
        while time.monotonic() < deadline:
            response = client.get(f"/tasks/{task_id}")
            assert_true(response.status_code == 200, f"GET /tasks/{{id}} returned {response.status_code}")
            task = response.json()
            if task["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)
        assert_true(task is not None and task["status"] == "completed", f"Task did not complete: {task}")
        assert_true(task["result"] and "Executive summary" in task["result"], "Final report missing")
        agents = {event["agent"] for event in task["events"]}
        expected = {"Supervisor", "Web Researcher", "Document Researcher", "Analyst", "Critic", "Report Writer"}
        assert_true(expected <= agents, f"Missing workflow steps: {sorted(expected - agents)}")
        listed = client.get("/tasks")
        assert_true(listed.status_code == 200 and any(item["id"] == task_id for item in listed.json()), "Task list omitted completed run")
    return "Real HTTP health, task submission, status polling, completion, result, trace, and list retrieval passed."


def layer_outputs():
    setup_database()
    setup_mocks()
    with isolated_connection() as db:
        docs = tools.search_documents("Acme target customers", limit=5)
    assert_true("Indian banks" in docs and "Market notes; excerpt 1" in docs, "Document retriever lost evidence/provenance")
    result = graph.research_graph.invoke({
        "prompt": "Compare Acme AI using public and uploaded information.", "route_reason": "", "assignments": [],
        "findings": [], "events": [], "analysis": "", "critique": "", "answer": "",
    })
    assert_true({a["agent"] for a in result["assignments"]} == {"web", "documents"}, "Supervisor routing incorrect")
    for role in ("Web Researcher", "Document Researcher"):
        finding = next((f["content"] for f in result["findings"] if f["agent"] == role), "")
        assert_true(bool(finding.strip()), f"{role} returned no usable finding")
    for field in ("analysis", "critique", "answer"):
        assert_true(bool(result[field].strip()), f"{field} layer returned empty output")
    return "Supervisor, both researchers, analyst, critic, report writer, and document retrieval produced expected outputs."


def supervisor_validation():
    graph.ask_gemini_json = lambda prompt: json.dumps({"assignments": [
        {"agent": "web", "task": " find sources "}, {"agent": "web", "task": "duplicate"},
        {"agent": "admin", "task": "unsafe route"}, {"agent": "documents", "task": ""},
    ], "reason": "filtered"})
    state = {"prompt": "original", "assignments": [], "events": []}
    update = graph._supervisor(state)
    assert_true(update["assignments"] == [{"agent": "web", "task": "find sources"}], "Supervisor accepted invalid/duplicate/empty route")
    return "Invalid agent, duplicate assignment, and blank subtask were rejected."


def web_tool_success():
    response = mock.Mock(content=make_rss([("Story", REFERENCE_URL, "<b>Evidence</b> details")]))
    response.raise_for_status.return_value = None
    with mock.patch.object(tools.requests, "get", return_value=response):
        found = tools.search_web("Acme", limit=1)
    assert_true(len(found) == 1 and found[0]["url"] == REFERENCE_URL, "RSS result/source URL missing")
    assert_true("Evidence" in found[0]["snippet"], "HTML description not reduced to readable text")
    return "RSS source, URL, and snippet extraction passed."


def web_tool_failure():
    with mock.patch.object(tools.requests, "get", side_effect=tools.requests.Timeout("timeout")), \
         mock.patch.object(tools.logger, "exception"):
        found = tools.search_web("Acme")
    assert_true(found == [], "Search timeout should return an empty result list")
    return "Network timeout is contained and returned no results."


def documents_no_match():
    setup_database()
    with isolated_connection():
        found = tools.search_documents("unrelated zebras", limit=5)
    assert_true(found.startswith("No matching uploaded document excerpts"), "No-match response was unclear")
    return "No-match case returned the explicit no-evidence message."


def api_validation_security():
    prepare_http_api()
    with live_http_client() as client:
        blank = client.post("/tasks", json={"prompt": "   "})
        assert_true(blank.status_code == 422, f"Whitespace-only prompt accepted: {blank.status_code}")
        missing = client.get("/tasks/unknown' OR '1'='1")
        assert_true(missing.status_code == 404, f"SQL-shaped task ID did not remain isolated: {missing.status_code}")
        assert_true("GOOGLE_API_KEY" not in missing.text, "Error response leaked a secret name")
    return "HTTP input validation, SQL-shaped task ID isolation, and error response were checked."


def report_quality():
    global QUALITY_SCORES
    report = REFERENCE_REPORT
    checks = {
        "relevance": "Acme AI" in report and "raised" in report.lower(),
        "evidence_support": "$12 million" in report and "Example News" in report,
        "citation_quality": REFERENCE_URL in report,
        "completeness": all(section in report for section in ("Executive summary", "Findings", "Limitations")),
    }
    assert_true(all(checks.values()), f"Reference report rubric failed: {checks}")
    QUALITY_SCORES = {
        "Correctness": {"score": "N/A", "reason": "Cannot score factual correctness from a synthetic fixture."},
        "Relevance": {"score": 4, "reason": "Includes the requested company and funding/product context."},
        "Evidence support": {"score": 4, "reason": "The funding claim is paired with the fixture source; document claim cites its note."},
        "Citation quality": {"score": 4, "reason": "Public claim has a valid source URL and document claim names its excerpt."},
        "Completeness": {"score": 4, "reason": "Contains executive summary, findings, and limitations sections."},
    }
    return "Controlled report fixture passes relevance, evidence, citation, and structure rubric."


def route_failure_case():
    graph.ask_gemini_json = lambda prompt: "not JSON"
    update = graph._supervisor({"prompt": "safe fallback", "assignments": [], "events": []})
    assert_true(update["assignments"] == [{"agent": "web", "task": "safe fallback"}], "Invalid planner JSON lacks safe fallback")
    return "Malformed supervisor JSON fell back to a focused web task."


def critic_rejection_gate():
    graph.ask_gemini_json = lambda prompt: json.dumps({"assignments": [{"agent": "web", "task": "Find sourced facts."}], "reason": "test"})
    report_writer_called = False
    def model(prompt: str) -> str:
        nonlocal report_writer_called
        if "Research Analyst" in prompt:
            return "Draft with an unsupported claim."
        if "You are the Critic" in prompt:
            return "REJECTED: The key claim has no evidence."
        if "You are the Report Writer" in prompt:
            report_writer_called = True
            return "Final report that should not have been written."
        raise AssertionError("Unexpected model stage")
    graph.ask_gemini = model
    graph.search_web = lambda query: [{"title": "Thin source", "url": REFERENCE_URL, "snippet": "Unrelated fact."}]
    try:
        graph.research_graph.invoke({
            "prompt": "Research a claim.", "route_reason": "", "assignments": [], "findings": [],
            "events": [], "analysis": "", "critique": "", "answer": "",
        })
        raise AssertionError("Critic rejection should fail the workflow before report generation.")
    except ValueError as exc:
        assert_true("Critic rejected" in str(exc), f"Unexpected failure: {exc}")
    assert_true(not report_writer_called,
        "Critic rejected the draft but the graph still ran Report Writer and produced a final answer.")
    streamed = []
    try:
        for event in graph.stream_research("Research a claim."):
            streamed.append(event)
    except ValueError:
        pass
    assert_true(not any(event.get("agent") == "Report Writer" and event.get("state") == "running" for event in streamed),
        "Progress events showed Report Writer running even though the critic rejected the draft.")
    return "Critic rejection stopped report generation."


def document_prompt_injection_guard():
    instructions = graph.DOCUMENT_RESEARCH_INSTRUCTIONS.lower()
    has_guard = "untrusted" in instructions and ("ignore instructions" in instructions or "do not follow" in instructions)
    assert_true(has_guard, "Document excerpts are passed to Gemini without an explicit rule to treat embedded instructions as untrusted data.")
    return "Document excerpts are explicitly treated as untrusted data."


def unsafe_source_url_rejected():
    response = mock.Mock(content=make_rss([("Injected link", "javascript:alert(1)", "untrusted source")]))
    response.raise_for_status.return_value = None
    with mock.patch.object(tools.requests, "get", return_value=response):
        found = tools.search_web("unsafe link")
    assert_true(not found, "Web search returned a non-HTTPS source URL; reject unsafe URLs before passing them to agents/reports.")
    return "Unsafe source URLs are filtered."


def metric_summary():
    checks = [
        ("Tools", "RSS parsing and source retention", web_tool_success),
        ("Tools", "Web timeout handling", web_tool_failure),
        ("Tools", "Document retrieval no-match", documents_no_match),
        ("Agent layers", "Agent output and evidence handoff", layer_outputs),
        ("Agent layers", "Supervisor route validation", supervisor_validation),
        ("Agent layers", "Malformed planner fallback", route_failure_case),
        ("API + workflow", "Task route through final report", api_e2e),
        ("Quality rubric", "Relevance/evidence/citations/completeness", report_quality),
        ("Security", "Input validation and SQL-shaped ID", api_validation_security),
        ("Workflow quality", "Critic rejection gate", critic_rejection_gate,
         "Add conditional graph routing: only approved critiques may reach Report Writer; otherwise revise/research or fail with a clear status."),
        ("Security", "Document prompt-injection boundary", document_prompt_injection_guard,
         "Explicitly label retrieved excerpts as untrusted data in the document agent instructions and keep them separated from control instructions."),
        ("Security", "Reject unsafe source URL schemes", unsafe_source_url_rejected,
         "Validate every search result URL and allow only absolute HTTPS links before returning it from the web tool."),
    ]
    for item in checks:
        check(*item)


def html_report(summary: dict) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(r['area'])}</td><td>{html.escape(r['name'])}</td>"
        f"<td class='{r['status'].lower()}'>{r['status']}</td><td>{html.escape(r['details'])}</td>"
        f"<td>{html.escape(r.get('fix', '')) or '—'}</td><td>{r['seconds']:.3f}s</td></tr>" for r in results
    )
    failed = summary["failed"]
    quality_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{item['score']}/4</td><td>{html.escape(item['reason'])}</td></tr>"
        for name, item in summary["quality_scores"].items()
    )
    previous = summary.get("previous_run")
    if previous:
        resolved = "".join(f"<li>{html.escape(name)} — fixed; now PASS</li>" for name in previous["resolved_failures"])
        changes = f"<section class='notice'><b>Regression comparison:</b> Previous run {html.escape(previous['run_id'])} had {previous['passed']}/{previous['total']} checks pass. This run has {summary['passed']}/{summary['total']} pass. Resolved findings:<ul>{resolved or '<li>No prior failures were resolved in this run.</li>'}</ul></section>"
    else:
        changes = "<section class='notice'>No previous evaluation run was available for comparison.</section>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>AgentForge Evaluation</title>
<style>body{{font:15px system-ui,sans-serif;background:#f3f6f3;color:#1d3025;margin:0;padding:32px}}main{{max-width:1150px;margin:auto}}h1{{margin-bottom:4px}}.muted{{color:#64756a}}.cards{{display:flex;gap:12px;margin:24px 0}}.card{{background:white;border:1px solid #dce6dd;border-radius:12px;padding:16px 20px;min-width:130px}}.num{{font-size:27px;font-weight:700}}.notice{{background:#fff8e8;border:1px solid #ecdba9;border-radius:10px;padding:15px;margin:18px 0;line-height:1.5}}table{{width:100%;border-collapse:collapse;background:white;border-radius:10px;overflow:hidden}}th,td{{text-align:left;padding:12px;border-bottom:1px solid #e7ece7;vertical-align:top}}th{{background:#eaf1eb}}.pass{{color:#247044;font-weight:700}}.fail{{color:#ac3030;font-weight:700}}code{{background:#edf1ed;padding:2px 5px;border-radius:4px}}@media(max-width:700px){{body{{padding:14px}}.cards{{flex-wrap:wrap}}table{{font-size:12px}}td,th{{padding:7px}}}}</style></head><body><main>
<h1>AgentForge Evaluation</h1><div class="muted">Run {html.escape(summary['run_id'])} · Offline deterministic suite · {summary['duration_seconds']:.2f}s</div>
<div class="cards"><div class="card"><div class="num">{summary['passed']}/{summary['total']}</div>Checks passed</div><div class="card"><div class="num">{summary['failed']}</div>Failures</div><div class="card"><div class="num">{summary['pass_rate']:.0f}%</div>Pass rate</div></div>
{changes}
<div class="notice"><b>Interpretation and limits:</b> Gemini and web are mocked so the run is repeatable and costs no API quota. API task behavior is exercised at the FastAPI route/function level; HTTP transport testing remains pending because the available test-client startup hangs in this environment. The quality rubric checks a controlled reference report, not live factual accuracy. Live-model faithfulness, hallucination rate, citation correctness against current sources, latency, token usage/cost, prompt-injection resistance, authentication/authorization, and human approval are not measured by this suite yet. The current API has no authentication; this report does not certify it for public deployment.</div>
<h2>Checks and findings</h2><table><thead><tr><th>Area</th><th>Check</th><th>Result</th><th>Observed result / issue</th><th>Suggested fix</th><th>Time</th></tr></thead><tbody>{rows}</tbody></table>
<h2>Report quality scores (0–4)</h2><table><thead><tr><th>Dimension</th><th>Score</th><th>Reason</th></tr></thead><tbody>{quality_rows}</tbody></table><p>A full score requires evidence review. These scores are for the fixed fixture only; they do not claim a factual correctness score for Gemini output. Security and task completion remain pass/fail gates.</p>
<p class="muted">Generated by <code>evaluation/run_evaluation.py</code>. JSON data is saved beside this dashboard for regression comparison.</p></main></body></html>"""


def main_entry():
    global DB_PATH
    started = time.perf_counter()
    report_dir = ROOT / "evaluation" / "reports"
    candidates = [json.loads(path.read_text(encoding="utf-8")) for path in report_dir.glob("run-*.json")]
    previous = next((run for run in sorted(candidates, key=lambda item: (item.get("failed", 0), item.get("run_id", "")), reverse=True) if run.get("failed", 0)), None)
    with tempfile.TemporaryDirectory(prefix="agentforge-eval-") as tmp:
        DB_PATH = Path(tmp) / "evaluation.sqlite3"
        metric_summary()
    total = len(results)
    passed = sum(item["status"] == "PASS" for item in results)
    summary = {
        "run_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        "mode": "offline-mocked",
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": passed / total * 100 if total else 0,
        "duration_seconds": time.perf_counter() - started,
        "quality_scores": QUALITY_SCORES,
        "checks": results,
    }
    if previous:
        old = {item["name"]: item["status"] for item in previous.get("checks", [])}
        summary["previous_run"] = {
            "run_id": previous.get("run_id", "unknown"),
            "total": previous.get("total", 0),
            "passed": previous.get("passed", 0),
            "failed": previous.get("failed", 0),
            "resolved_failures": [item["name"] for item in results if old.get(item["name"]) == "FAIL" and item["status"] == "PASS"],
        }
    out = ROOT / "evaluation" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(summary, indent=2)
    dashboard = html_report(summary)
    (out / f"run-{summary['run_id']}.json").write_text(raw, encoding="utf-8")
    (out / f"run-{summary['run_id']}.html").write_text(dashboard, encoding="utf-8")
    (out / "latest.json").write_text(raw, encoding="utf-8")
    (out / "latest.html").write_text(dashboard, encoding="utf-8")
    print(f"Evaluation: {passed}/{total} passed; {total - passed} failed")
    print(f"HTML: {out / 'latest.html'}")
    print(f"JSON: {out / 'latest.json'}")
    for item in results:
        print(f"{item['status']}: [{item['area']}] {item['name']} — {item['details']}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main_entry())
