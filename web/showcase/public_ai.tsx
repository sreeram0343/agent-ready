import { useState, type FormEvent } from "react";
import type { Scan } from "../app/report";

type ToolTraceItem = {
  step: number;
  tool: string;
  status: string;
  elapsed_ms: number;
};

type Usage = {
  model: string;
  requests: number;
  cache_hits: number;
  retries: number;
  total_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  tool_calls: number;
};

type AuditResult = {
  provider: "gemini" | "fallback";
  model: string;
  deterministic_score: number | null;
  summary: string;
  site_purpose_assessment: string;
  readiness_verdict: string;
  readiness_rationale: string;
  issues: {
    severity: string;
    area: string;
    title: string;
    evidence: string;
    rule_or_check: string | null;
    affected_paths: string[];
  }[];
  recommendations: {
    priority: string;
    title: string;
    action: string;
    rationale: string;
    impact: string;
    effort: string;
    rule_or_check: string | null;
    affected_paths: string[];
  }[];
  navigation_simulation: {
    step: number;
    action: string;
    target_path: string | null;
    outcome: string;
    reasoning: string;
  }[];
  task_assessments: {
    task: string;
    status: string;
    answer_accuracy_note: string;
    evidence_path: string | null;
    readiness_note: string;
  }[];
  injection_signals: { source: string; rule: string; excerpt: string }[];
  groundedness: {
    verified_items: number;
    rejected_items: number;
    score: number | null;
    score_integrity_preserved: boolean;
  };
  tool_trace: ToolTraceItem[];
  usage: Usage;
  warnings: string[];
  fallback_reason: string | null;
};

type AssistantReply = {
  provider: "gemini" | "fallback";
  model: string;
  answer: string;
  cited_paths: string[];
  cited_checks: string[];
  suggested_actions: string[];
  limitations_note: string | null;
  rejected_citations: number;
  injection_signals: { source: string; rule: string; excerpt: string }[];
  tool_trace: ToolTraceItem[];
  usage: Usage;
  fallback_reason: string | null;
};

type ChatTurn = {
  role: "user" | "assistant";
  content: string;
  meta?: AssistantReply;
};

const STARTERS = [
  "What are the highest-impact fixes for AI agents?",
  "Why is the site score at this level?",
  "How did the retrieval tasks perform?",
  "Are there accessibility or metadata gaps?",
];

function compactReport(scan: Scan) {
  const report = scan.report;
  return {
    site_score: scan.score,
    attempted: report.attempted,
    failed: report.failed,
    blocked: report.blocked,
    duplicates: report.duplicates,
    discovered: report.discovered ?? null,
    succeeded: report.pages.length,
    skipped: report.skipped ?? null,
    stop_reason: report.stop_reason ?? null,
    // Omit huge URL lists so the payload stays bounded well below server limits.
    urls: (report.urls ?? []).slice(0, 60),
    warnings: [],
    pages: report.pages.slice(0, 40),
    evaluation: report.evaluation ?? null,
    retries: report.retries ?? 0,
    crawl_ms: report.crawl_ms ?? 0,
  };
}

async function callPublicAI<T>(
  origin: string,
  path: "/v1/ai/analyze" | "/v1/ai/assistant",
  scan: Scan,
  isLive: boolean,
  extra: Record<string, unknown>,
): Promise<T> {
  const send = async (body: Record<string, unknown>) =>
    fetch(origin + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "omit",
      redirect: "error",
      signal: AbortSignal.timeout(90000),
    });

  // Prefer server-side cached crawl snapshots for live scans (enables live tools).
  let response = isLive
    ? await send({ scan_id: scan.id, ...extra })
    : await send({
        target: scan.target,
        report: compactReport(scan),
        ...extra,
      });

  // If the stateless Render instance restarted or expired its cache, retry with compact JSON.
  // Do NOT retry on a route-level 404 ("Not Found") when the endpoint itself is not deployed.
  if (isLive && response.status === 404) {
    const firstErr = await response
      .clone()
      .json()
      .catch(() => ({}));
    const expired =
      typeof firstErr.detail === "string" &&
      /expired|unavailable/i.test(firstErr.detail);
    if (expired) {
      response = await send({
        target: scan.target,
        report: compactReport(scan),
        ...extra,
      });
    }
  }
  if (response.status === 429) {
    throw new Error("AI request limit reached. Please wait a minute and retry.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 404 && data.detail === "Not Found") {
      throw new Error(
        "AI reasoning endpoint is not deployed on the scanner backend yet. Deploy the latest backend commit to enable Gemini analysis.",
      );
    }
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "AI reasoning service is unavailable right now.",
    );
  }
  return data as T;
}

export default function PublicAssistant({
  scan,
  origin,
  isLive,
}: {
  scan: Scan;
  origin: string;
  isLive: boolean;
}) {
  const [tab, setTab] = useState<"audit" | "assistant">("audit");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [audit, setAudit] = useState<AuditResult | null>(null);

  async function runAudit() {
    setError("");
    setBusy(true);
    try {
      const result = await callPublicAI<AuditResult>(
        origin,
        "/v1/ai/analyze",
        scan,
        isLive,
        {},
      );
      setAudit(result);
      setTab("audit");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to run Gemini analysis.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function ask(text: string) {
    const trimmed = text.trim();
    if (trimmed.length < 2 || busy) return;
    setError("");
    setBusy(true);
    const history = messages.slice(-6).map((item) => ({
      role: item.role,
      content: item.content.slice(0, 1200),
    }));
    setMessages((prev) => [...prev, { role: "user", content: trimmed }]);
    setQuestion("");
    try {
      const reply = await callPublicAI<AssistantReply>(
        origin,
        "/v1/ai/assistant",
        scan,
        isLive,
        { question: trimmed, history },
      );
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: reply.answer, meta: reply },
      ]);
    } catch (err) {
      // Remove the unanswered user turn and restore the input so retry is one click.
      setMessages((prev) => prev.slice(0, -1));
      setQuestion(trimmed);
      setError(
        err instanceof Error ? err.message : "Unable to reach AI assistant.",
      );
    } finally {
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(question);
  }

  return (
    <section className="panel mt-5 print:hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div>
          <p className="label mb-1">Gemini reasoning engine</p>
          <h2>AI Audit &amp; Assistant</h2>
          <p className="muted text-sm">
            Server-side Gemini reasoning over verified AgentReady tools.
            Deterministic scores are always read-only.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={tab === "audit" ? "" : "outlineButton"}
            aria-pressed={tab === "audit"}
            onClick={() => setTab("audit")}
          >
            AI audit
          </button>
          <button
            type="button"
            className={tab === "assistant" ? "" : "outlineButton"}
            aria-pressed={tab === "assistant"}
            onClick={() => setTab("assistant")}
          >
            Ask assistant
          </button>
          <button
            type="button"
            className="outlineButton"
            disabled={busy}
            onClick={() => void runAudit()}
          >
            {busy && tab === "audit" ? "Analyzing…" : "Run AI audit"}
          </button>
        </div>
      </div>

      {error && (
        <p role="alert" className="text-sm mb-4">
          {error}
        </p>
      )}

      {tab === "audit" && (
        <div className="grid gap-4">
          {!audit ? (
            <p className="muted text-sm">
              Run the AI audit to execute AgentReady&apos;s controlled tool
              loop, identify accessibility, metadata, and extraction issues,
              simulate agent navigation, and verify every citation against
              deterministic evidence.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap gap-2 items-center text-xs">
                <span className="pill capitalize">{audit.provider}</span>
                <span className="pill">{audit.model}</span>
                <span className="pill capitalize">
                  Verdict: {audit.readiness_verdict.replaceAll("_", " ")}
                </span>
                <span className="pill">
                  Grounded:{" "}
                  {audit.groundedness.score == null
                    ? "n/a"
                    : `${Math.round(audit.groundedness.score * 100)}%`}
                </span>
                <span className="pill">
                  {audit.usage.tool_calls} tools · {audit.usage.total_tokens}{" "}
                  tokens · ${audit.usage.estimated_cost_usd.toFixed(6)}
                </span>
              </div>
              <p className="text-sm">{audit.summary}</p>
              <p className="muted text-sm">{audit.site_purpose_assessment}</p>
              <p className="muted text-sm">{audit.readiness_rationale}</p>
              {audit.injection_signals.length > 0 && (
                <p className="text-xs">
                  Security: detected {audit.injection_signals.length} suspected
                  prompt-injection marker(s) in site content; treated as
                  untrusted data.
                </p>
              )}
              {audit.provider === "fallback" && audit.fallback_reason && (
                <p className="text-xs">
                  Fallback reason: {audit.fallback_reason}
                </p>
              )}
              {audit.warnings.length > 0 && (
                <p className="muted text-xs">
                  Notices: {audit.warnings.join(" · ")}
                </p>
              )}
              {audit.issues.length > 0 && (
                <div>
                  <p className="label mb-2">
                    Verified issues ({audit.issues.length})
                  </p>
                  {audit.issues.map((issue, idx) => (
                    <div className="check" key={idx}>
                      <div className="flex-1">
                        <b>
                          [{issue.severity}] {issue.title}
                        </b>
                        <p className="text-sm">{issue.evidence}</p>
                        {issue.affected_paths.length > 0 && (
                          <small className="muted">
                            {issue.affected_paths.join(" · ")}
                          </small>
                        )}
                      </div>
                      <small className="capitalize">
                        {issue.area.replaceAll("_", " ")}
                      </small>
                    </div>
                  ))}
                </div>
              )}
              {audit.recommendations.length > 0 && (
                <div>
                  <p className="label mb-2">
                    Grounded recommendations ({audit.recommendations.length})
                  </p>
                  {audit.recommendations.map((rec, idx) => (
                    <div className="check" key={idx}>
                      <div className="flex-1">
                        <b>
                          [{rec.priority}] {rec.title}
                        </b>
                        <p className="text-sm">{rec.action}</p>
                        <small className="muted">{rec.rationale}</small>
                      </div>
                      <small className="capitalize">{rec.effort} effort</small>
                    </div>
                  ))}
                </div>
              )}
              {audit.navigation_simulation.length > 0 && (
                <div>
                  <p className="label mb-2">
                    Simulated agent navigation (
                    {audit.navigation_simulation.length})
                  </p>
                  {audit.navigation_simulation.map((step) => (
                    <div className="check" key={step.step}>
                      <div className="flex-1">
                        <b>
                          {step.step}. {step.action}
                        </b>
                        <p className="muted text-sm">{step.reasoning}</p>
                      </div>
                      <small className="capitalize">
                        {step.outcome.replaceAll("_", " ")}
                      </small>
                    </div>
                  ))}
                </div>
              )}
              {audit.tool_trace.length > 0 && (
                <small className="muted">
                  Tool trace:{" "}
                  {audit.tool_trace
                    .map((t) => `${t.tool} (${t.status})`)
                    .join(" → ")}
                </small>
              )}
            </>
          )}
        </div>
      )}

      {tab === "assistant" && (
        <div className="grid gap-4">
          {messages.length === 0 && (
            <div className="flex flex-wrap gap-2">
              {STARTERS.map((item) => (
                <button
                  key={item}
                  type="button"
                  className="outlineButton"
                  disabled={busy}
                  onClick={() => void ask(item)}
                >
                  {item}
                </button>
              ))}
            </div>
          )}
          {messages.length > 0 && (
            <div className="grid gap-3 max-h-96 overflow-auto">
              {messages.map((turn, index) => (
                <div
                  key={index}
                  className="check"
                  style={{ flexDirection: "column", alignItems: "stretch" }}
                >
                  <small className="label">
                    {turn.role === "user"
                      ? "You"
                      : turn.meta?.provider === "gemini"
                        ? `Gemini · ${turn.meta.model}`
                        : "Deterministic fallback"}
                  </small>
                  <p className="text-sm mt-1">{turn.content}</p>
                  {turn.meta && (
                    <div className="mt-2 grid gap-1">
                      {(turn.meta.cited_paths.length > 0 ||
                        turn.meta.cited_checks.length > 0) && (
                        <small className="muted">
                          Citations:{" "}
                          {[
                            ...turn.meta.cited_checks,
                            ...turn.meta.cited_paths,
                          ].join(" · ")}
                        </small>
                      )}
                      {turn.meta.suggested_actions.length > 0 && (
                        <ul className="text-xs muted mt-1">
                          {turn.meta.suggested_actions.map((action, i) => (
                            <li key={i}>• {action}</li>
                          ))}
                        </ul>
                      )}
                      <small className="muted">
                        {turn.meta.usage.tool_calls} tool call(s) ·{" "}
                        {turn.meta.usage.total_tokens} tokens · $
                        {turn.meta.usage.estimated_cost_usd.toFixed(6)}
                        {turn.meta.rejected_citations > 0
                          ? ` · ${turn.meta.rejected_citations} ungrounded citation(s) filtered`
                          : ""}
                      </small>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
          <form onSubmit={onSubmit} className="flex flex-wrap gap-2">
            <input
              className="flex-1 min-w-0"
              value={question}
              disabled={busy}
              onChange={(event) => setQuestion(event.target.value)}
              aria-label="Ask about this scan"
              placeholder="Ask about findings, retrieval tasks, or prioritized fixes…"
              maxLength={1200}
            />
            <button type="submit" disabled={busy || question.trim().length < 2}>
              {busy ? "Thinking…" : "Ask"}
            </button>
          </form>
        </div>
      )}
    </section>
  );
}
