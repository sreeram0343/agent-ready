import type { Scan } from "./report";

// Copy only report fields. Even an unexpected response containing cookies,
// raw answers or private HTML must never turn into an export of that data.
export function snapshot(scan: Scan): Scan {
  const target = new URL(scan.target);
  const report = scan.report;
  const evaluation = report.evaluation;
  const path = (value: string) => value.split(/[?#]/, 1)[0];
  return {
    id: scan.id,
    target: target.origin + target.pathname,
    created_at: scan.created_at,
    score: scan.score,
    notice: scan.notice,
    timeline: scan.timeline,
    report: {
      discovered: report.discovered,
      attempted: report.attempted,
      skipped: report.skipped,
      failed: report.failed,
      blocked: report.blocked,
      duplicates: report.duplicates,
      retries: report.retries,
      crawl_ms: report.crawl_ms,
      stop_reason: report.stop_reason,
      urls: report.urls?.map((item) => ({
        path: path(item.path),
        outcome: item.outcome,
        status: item.status,
        reason: item.reason,
      })),
      pages: report.pages.map((page) => ({
        path: path(page.path),
        score: {
          overall: page.score.overall,
          discoverability: page.score.discoverability,
          semantics: page.score.semantics,
          findings: page.score.findings.map(
            ({ rule, category, passed, evidence, recommendation }) => ({
              rule,
              category,
              passed,
              evidence,
              recommendation,
            }),
          ),
        },
      })),
      evaluation: evaluation && {
        version: evaluation.version,
        classification: evaluation.classification,
        purpose: evaluation.purpose,
        architecture: evaluation.architecture,
        coverage: evaluation.coverage,
        task_success: evaluation.task_success,
        task_coverage: evaluation.task_coverage,
        sampled: evaluation.sampled.map(path),
        limitations: evaluation.limitations,
        latency_ms: evaluation.latency_ms,
        model_tokens: evaluation.model_tokens,
        provider_cost_usd: evaluation.provider_cost_usd,
        rejected_candidates: evaluation.rejected_candidates,
        signals: evaluation.signals,
        checks: evaluation.checks.map(
          ({ category, state, evidence, paths, fraction }) => ({
            category,
            state,
            evidence,
            paths: paths.map(path),
            fraction,
          }),
        ),
        trials: evaluation.trials.map((trial) => ({
          task: trial.task,
          status: trial.status,
          inspected: trial.inspected.map(path),
          path: trial.path ? path(trial.path) : null,
          passage: trial.passage,
          baseline_rank: trial.baseline_rank,
          supported_value: trial.supported_value,
          elapsed_ms: trial.elapsed_ms,
          comparison: trial.comparison,
          digest: trial.digest,
        })),
      },
    },
  };
}

type Cell = string | number | null | undefined;

function cell(value: Cell): string {
  // Quoting alone does not prevent formulas. Check compatibility variants
  // and invisible prefixes while retaining the original display characters.
  const text = String(value ?? "").replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ");
  const prefix = /^[=+@-]/.test(text.normalize("NFKC").trimStart()) ? "'" : "";
  return '"' + prefix + text.replaceAll('"', '""') + '"';
}

export function exportData(scan: Scan, format: "json" | "csv"): string {
  const clean = snapshot(scan);
  if (format === "json") return JSON.stringify(clean, null, 2);
  const r = clean.report;
  const e = r.evaluation;
  const rows: Cell[][] = [
    ["type", "name", "path", "status", "value", "evidence", "recommendation"],
    [
      "scan",
      clean.created_at,
      clean.target,
      r.stop_reason,
      clean.score,
      clean.notice,
    ],
  ];
  for (const name of [
    "discovered",
    "attempted",
    "skipped",
    "failed",
    "blocked",
    "duplicates",
    "retries",
    "crawl_ms",
  ] as const) {
    if (r[name] != null) rows.push(["crawl", name, "", "", r[name]]);
  }
  if (e) {
    rows.push([
      "profile",
      e.classification,
      "",
      e.architecture,
      e.version,
      e.purpose,
    ]);
    for (const name of [
      "coverage",
      "task_success",
      "task_coverage",
      "latency_ms",
      "model_tokens",
      "provider_cost_usd",
      "rejected_candidates",
    ] as const) {
      rows.push(["metric", name, "", "", e[name]]);
    }
    for (const note of e.limitations) rows.push(["limitation", note]);
    for (const c of e.checks)
      rows.push([
        "check",
        c.category,
        c.paths.join(" | "),
        c.state,
        c.fraction == null ? null : c.fraction * 100,
        c.evidence,
      ]);
    for (const t of e.trials)
      rows.push([
        "task",
        t.task,
        t.path,
        t.status,
        t.elapsed_ms,
        t.inspected.join(" → ") +
          (t.passage ? " · node " + t.passage : "") +
          (t.comparison ? " · " + t.comparison : ""),
      ]);
  }
  for (const item of r.urls ?? [])
    rows.push(["url", "", item.path, item.outcome, item.status, item.reason]);
  for (const page of r.pages) {
    rows.push(["page", "overall", page.path, "", page.score.overall]);
    for (const f of page.score.findings)
      rows.push([
        "finding",
        f.rule,
        page.path,
        f.passed ? "PASS" : "FAIL",
        "",
        f.evidence,
        f.recommendation,
      ]);
  }
  return (
    rows
      .map((row) => Array.from({ length: 7 }, (_, i) => cell(row[i])).join(","))
      .join("\r\n") + "\r\n"
  );
}

export function download(scan: Scan, format: "json" | "csv") {
  const type = format === "json" ? "application/json" : "text/csv";
  const file = new Blob([exportData(scan, format)], {
    type: type + ";charset=utf-8",
  });
  const anchor = document.createElement("a");
  anchor.href = URL.createObjectURL(file);
  anchor.download = "agentready-report." + format;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  // Let the browser start reading before releasing the in-memory file.
  window.setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
}
