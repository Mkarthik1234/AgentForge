"use client";

import { FormEvent, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type AgentEvent = { agent: string; status: string; state: "running" | "completed" };

type Task = {
  id: string;
  prompt: string;
  status: "queued" | "processing" | "completed" | "failed";
  created_at: string;
  result?: string | null;
  events: AgentEvent[];
};

export default function Home() {
  const [prompt, setPrompt] = useState("");
  const [task, setTask] = useState<Task | null>(null);
  const [agentEvents, setAgentEvents] = useState<AgentEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [documentName, setDocumentName] = useState("");
  const [documentText, setDocumentText] = useState("");
  const [documentNotice, setDocumentNotice] = useState("");

  function downloadReport(report: string, taskId: string) {
    const url = URL.createObjectURL(new Blob([report], { type: "text/markdown;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `agentforge-report-${taskId.slice(0, 8)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function submitResearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setTask(null);
    setAgentEvents([]);
    try {
      const response = await fetch("/api/backend/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt }),
      });
      if (!response.ok) throw new Error("Could not start the research run.");
      let currentTask = (await response.json()) as Task;
      setTask(currentTask);
      while (currentTask.status === "queued" || currentTask.status === "processing") {
        await new Promise((resolve) => setTimeout(resolve, 600));
        const statusResponse = await fetch(`/api/backend/tasks/${currentTask.id}`, { cache: "no-store" });
        if (!statusResponse.ok) throw new Error("Could not get research progress.");
        currentTask = (await statusResponse.json()) as Task;
        setTask(currentTask);
        setAgentEvents(currentTask.events ?? []);
      }
      if (currentTask.status === "failed") setError("Research workflow failed. Check the API terminal for details.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach AgentForge API.");
    } finally {
      setBusy(false);
    }
  }

  async function addDocument(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setDocumentNotice("Adding to knowledge base…");
    try {
      const response = await fetch("/api/backend/documents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: documentName, content: documentText }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail ?? "Could not add document.");
      setDocumentNotice(`${data.name} added to the document knowledge base.`);
      setDocumentName("");
      setDocumentText("");
    } catch (err) {
      setDocumentNotice(err instanceof Error ? err.message : "Could not reach AgentForge API.");
    }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="#"><span className="brand-mark">A</span>agentforge</a>
        <div className="topbar-right"><span className="live-dot" /> Research workspace <span className="version">LOCAL</span></div>
      </header>

      <section className="hero">
        <div className="eyebrow"><span /> YOUR AI RESEARCH TEAM</div>
        <h1>Turn a big question<br /><span>into a clear answer.</span></h1>
        <p className="intro">Give AgentForge a research objective. Your agents will investigate, reason, and bring back a useful report.</p>

        <form className="prompt-card" onSubmit={submitResearch}>
          <label htmlFor="prompt">What should we research?</label>
          <textarea id="prompt" value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="Compare the top five AI startups in India by product, funding, competitors, and business model…" required minLength={1} />
          <div className="form-bottom">
            <span className="hint"><span className="sparkle">✳</span> Gemini Flash Lite · LangGraph</span>
            <button type="submit" disabled={busy || !prompt.trim()}>{busy ? <><span className="spinner" /> Researching</> : <>Start research <span aria-hidden="true">↗</span></>}</button>
          </div>
        </form>

        <details className="knowledge-panel">
          <summary>Add text to the document knowledge base</summary>
          <form onSubmit={addDocument}>
            <input aria-label="Document name" value={documentName} onChange={(event) => setDocumentName(event.target.value)} placeholder="Document name" required />
            <textarea aria-label="Document text" value={documentText} onChange={(event) => setDocumentText(event.target.value)} placeholder="Paste document text here…" required />
            <button type="submit" disabled={!documentName.trim() || !documentText.trim()}>Add knowledge</button>
            {documentNotice && <span className="knowledge-notice" role="status">{documentNotice}</span>}
          </form>
        </details>

        {error && <div className="error" role="alert">{error}</div>}

        {task && (
          <section className="result-card" aria-live="polite">
            <div className="result-heading"><div><span className="result-kicker">RESEARCH RESULT</span><h2>{task.prompt}</h2></div><span className={`status status-${task.status}`}>{task.status}</span></div>
            <div className="result-meta">Run {task.id.slice(0, 8)} · {new Date(task.created_at).toLocaleString()}</div>
            <div className="agent-steps"><span className="result-kicker">AGENT RUN</span>{agentEvents.map((event, index) => <div className="agent-step" key={`${event.agent}-${index}`}><span className={`step-indicator ${event.state}`} /> <div><strong>{event.agent}</strong><p>{event.status}</p></div>{event.state === "running" && <span className="spinner step-spinner" aria-label="In progress" />}</div>)}</div>
            {task.result && <article className="report markdown-report"><div className="report-toolbar"><span className="result-kicker">FINAL REPORT</span><button type="button" className="download-button" onClick={() => downloadReport(task.result!, task.id)}>Download .md <span aria-hidden="true">↓</span></button></div><ReactMarkdown remarkPlugins={[remarkGfm]}>{task.result}</ReactMarkdown></article>}
            {task.status === "completed" && !task.result && <div className="report">The task completed without a report.</div>}
          </section>
        )}
      </section>

      <footer><span>AGENTFORGE</span><span>Research, with a process you can inspect.</span></footer>
    </main>
  );
}
