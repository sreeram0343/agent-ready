"use client";
import { useState } from "react";
import type { Scan } from "./report";
const words = (s: string) => s.replaceAll("_", " ");
const samples: Record<string, [string, string]> = {
  title: ["<title></title>", "<title>Installation guide</title>"],
  description: [
    "<head>…</head>",
    '<meta name="description" content="Install and configure the client.">',
  ],
  canonical: [
    "<head>…</head>",
    '<link rel="canonical" href="https://example.org/guide">',
  ],
  links: [
    '<span onclick="openGuide()">Go</span>',
    '<a href="/guide">Read the guide</a>',
  ],
  main: ["<div>…</div>", "<main>…</main>"],
  h1: ["<b>Installation</b>", "<h1>Installation</h1>"],
  language: ["<html>", '<html lang="en">'],
  alt: [
    '<img src="route.svg">',
    '<img src="route.svg" alt="Path from entrance to lift">',
  ],
  heading_order: [
    "<h1>Guide</h1><h3>Start</h3>",
    "<h1>Guide</h1><h2>Start</h2>",
  ],
};
export function Example({ rule }: { rule: string }) {
  const pair = samples[rule];
  if (!pair) return null;
  return (
    <div className="muted mb-5">
      <b>
        {["main", "h1", "links", "alt"].includes(rule) ? "High" : "Medium"}{" "}
        priority · Example markup
      </b>
      <pre className="examples whitespace-pre-wrap mt-2">
        {"Before  " + pair[0] + "\nAfter   " + pair[1]}
      </pre>
      Adapt the example to the page, rescan and verify that {words(rule)} passes
      on each affected path.
    </div>
  );
}

const advice: Record<string, string> = {
  crawl_access: "Check HTTP failures and permitted routes before retrying.",
  accessibility:
    "Associate each input with a label and describe meaningful images.",
  metadata_relevance:
    "Align page titles and descriptions with the main subject.",
  structured_data: "Validate each JSON-LD block and remove malformed entries.",
  citation_readiness:
    "Provide a stable canonical address, descriptive title and publication time for articles.",
  semantic_html:
    "Expose the primary content in a single main landmark with a clear H1.",
  internal_navigation: "Give each internal destination a descriptive anchor.",
  machine_readability: "Declare the document language and title.",
  retrieval:
    "Link important facts from relevant entry pages using descriptive labels.",
  static_availability: "Publish essential content in the initial HTML.",
  browser_navigation:
    "Check the link name, destination and heading in an isolated browser.",
  content_extraction: "Expose meaningful text in the page body.",
};

const stopReasons: Record<string, string> = {
  frontier_exhausted: "Finished all discovered same-origin pages.",
  page_limit: "Reached configured page budget.",
  deadline: "Stopped when the scan time limit elapsed.",
  robots_denied: "Blocked by the site's robots.txt policy.",
  access_restricted: "Stopped at an authentication screen or bot challenge.",
  policy_unavailable: "Could not verify the site's robots.txt policy.",
  rate_limited: "Stopped after the site requested slower crawling.",
  redirect_blocked: "Stopped after a disallowed cross-origin redirect.",
  response_size_limit: "Stopped after reaching the response size ceiling.",
  discovery_size_limit: "Stopped after reaching the URL discovery limit.",
};

export default function Evidence({
  scan,
  inspect,
}: {
  scan: Scan;
  inspect: (index: number) => void;
}) {
  const [tab, setTab] = useState("Checks");
  const [filter, setFilter] = useState("");
  const r = scan.report,
    e = r.evaluation;
  if (!e) return null;
  // Older reports could present an unobservable search as a 0% failure.
  const success = e.task_coverage === 0 ? null : e.task_success;
  const rows = r.urls?.length
    ? r.urls
    : r.pages.map((p) => ({
        path: p.path,
        outcome: "analyzed",
        status: null,
        reason: null,
      }));
  const visible = rows.filter((row) =>
    (row.path + " " + row.outcome).toLowerCase().includes(filter.toLowerCase()),
  );
  return (
    <section className="panel mt-5 evidence">
      <div className="flex flex-wrap gap-6 justify-between">
        <div>
          <p className="label">Readiness v{e.version}</p>
          <h2 className="capitalize">
            {e.classification} · {words(e.architecture)}
          </h2>
          <p className="muted">
            {e.purpose} / {e.sampled.length} sampled
            {!!r.discovered && (
              <span className="block">
                Page coverage {((100 * r.pages.length) / r.discovered).toFixed(2)}%
                {" "}({r.pages.length} analyzed / {r.discovered} discovered)
              </span>
            )}
          </p>
          {e.signals.length > 0 && (
            <small>Matched terms · {e.signals.join(", ")}</small>
          )}
        </div>
        <div>
          <p className="label">Check coverage</p>
          <h2>{e.coverage}%</h2>
          <small>
            {e.checks.filter((c) => c.fraction != null).length} measured /{" "}
            {e.checks.filter((c) => c.state !== "NOT_APPLICABLE").length}{" "}
            eligible
          </small>
        </div>
        <div>
          <p className="label">Verified share of planned tasks</p>
          <h2>{success == null ? "Unmeasured" : success + "%"}</h2>
          <small>
            {e.trials.filter((t) => t.status === "verified").length} verified /{" "}
            {e.trials.length} attempted
            {e.task_coverage != null &&
              " · " + e.task_coverage + "% measurable"}
          </small>
        </div>
      </div>
      <div className="mt-5 text-sm">
        <b>
          {scan.score === null ? "Score withheld · " : ""}
          {stopReasons[r.stop_reason ?? ""] ?? words(r.stop_reason ?? "")}
        </b>
        {scan.score === null && (
          <p className="muted mt-1">
            A site score requires a recognized site purpose, at least one
            measurable retrieval task, 40+ characters of extractable body text,
            and at least 4 measured check categories.
          </p>
        )}
        <p className="muted">
          Retrieval searches saved pages without model inference. Unverified answers
          are inconclusive unless the reference search found supporting evidence.
        </p>
        {r.sitemap && (
          <p className="muted">
            Sitemaps: {r.sitemap.parsed} parsed / {r.sitemap.attempted} attempted,
            {" "}{r.sitemap.missing} missing, {r.sitemap.entries} page entries before filtering.
          </p>
        )}
        {scan.notice && <p>{scan.notice}</p>}
        {e.limitations.length > 0 && (
          <p className="muted">
            Limitations · {e.limitations.map(words).join(" · ")}
          </p>
        )}
      </div>
      <div className="flex gap-2 flex-wrap my-5">
        {["Checks", "Agent trace", "Site paths"].map((name) => (
          <button
            key={name}
            aria-pressed={tab === name}
            className={tab === name ? "" : "outlineButton"}
            onClick={() => setTab(name)}
          >
            {name}
          </button>
        ))}
      </div>
      {tab === "Checks" && (
        <div className="breakdown">
          {e.checks.map((c) => (
            <div className="check" key={c.category}>
              <div className="flex-1">
                <b className="capitalize">{words(c.category)}</b>
                <p className="muted">{c.evidence}</p>
                {c.paths.length > 0 && <small>{c.paths.join(" · ")}</small>}
                {c.fraction != null && c.fraction < 1 && (
                  <p className="mt-2">{advice[c.category]}</p>
                )}
              </div>
              <b className="text-xs text-right">
                {words(c.state)}
                {c.fraction != null
                  ? " · " + Math.round(c.fraction * 100) + "%"
                  : ""}
              </b>
            </div>
          ))}
        </div>
      )}
      {tab === "Agent trace" && (
        <>
          <p className="muted">{scan.timeline?.join(" → ")}</p>
          <p className="text-sm my-3">
            Local retrieval · {e.model_tokens} LLM tokens · $
            {e.provider_cost_usd} provider cost · {e.rejected_candidates}{" "}
            rejected candidates
            {e.latency_ms != null &&
              " · " +
                r.crawl_ms +
                " ms crawl · " +
                e.latency_ms +
                " ms evaluation"}
          </p>
          {e.trials.map((t) => (
            <div key={t.task} className="check">
              <div>
                <b className="capitalize">
                  {words(t.task)} · {words(t.status)}
                </b>
                <p>
                  {t.inspected.length} snapshots
                  {t.elapsed_ms != null
                    ? " · " + t.elapsed_ms + " ms"
                    : ""} · {t.inspected.join(" → ")}
                </p>
                {t.status !== "verified" && (
                  <p className="muted">
                    {t.baseline_rank != null
                      ? "Support was present in the sample but retrieval missed it."
                      : "No support found in the sample. The answer may exist outside it."}
                  </p>
                )}
                {t.path && (
                  <p className="muted">
                    {t.comparison ??
                      "Source " + t.path + " · text node " + t.passage}
                  </p>
                )}
                {t.digest && <small>Answer SHA-256 · {t.digest}</small>}
                {t.supported_value && (
                  <p>Verified value · {t.supported_value}</p>
                )}
                {t.baseline_rank != null && (
                  <p className="muted">
                    First support in sample order · snapshot {t.baseline_rank}
                  </p>
                )}
              </div>
            </div>
          ))}
          <p className="muted">
            Verification checks source support. Factual accuracy needs
            independent labels. Paths show snapshot inspections, not browser
            clicks.
          </p>
        </>
      )}
      {tab === "Site paths" && (
        <>
          <input
            aria-label="Filter paths"
            placeholder="Filter by path or outcome"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
          <p className="muted">
            {visible.length} matching · {r.duplicates} duplicate references ·{" "}
            {r.retries ?? 0} retries
          </p>
          <div className="max-h-80 overflow-auto mt-3">
            {visible.map((row, i) => {
              const index = r.pages.findIndex((p) => p.path === row.path);
              return (
                <div className="check" key={i}>
                  {index >= 0 ? (
                    <button
                      className="outlineButton"
                      onClick={() => inspect(index)}
                    >
                      {row.path}
                    </button>
                  ) : (
                    <b>{row.path}</b>
                  )}
                  <small>
                    {row.outcome} {row.status} {words(row.reason ?? "")}
                  </small>
                </div>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
