"use client";

import { useEffect, useState } from "react";
import { createPortal, flushSync } from "react-dom";
import { download, snapshot } from "./download";
import type { Scan } from "./report";

function PrintReport({ scan }: { scan: Scan }) {
  const r = scan.report,
    e = r.evaluation;
  return (
    <article className="printSheet hidden">
      <p className="label">AgentReady · {scan.created_at}</p>
      <h1>{scan.target}</h1>
      <h2>
        {scan.score == null
          ? "Score withheld (insufficient evidence)"
          : "Readiness " + scan.score + " / 100"}
      </h2>
      {scan.score == null && (
        <p>
          A site score requires a recognized site purpose, at least one
          measurable retrieval task, 40+ characters of extractable text, and at
          least 4 measured check categories.
        </p>
      )}
      <p>
        {r.pages.length} analyzed · {r.attempted} attempted · {r.failed} failed
        · {r.blocked} blocked
        {r.discovered != null && " · " + r.discovered + " discovered"}
        {r.skipped != null && " · " + r.skipped + " skipped"}
      </p>
      <p>
        {r.stop_reason?.replaceAll("_", " ")} {scan.notice}
      </p>
      {e && (
        <>
          <p>
            Version {e.version} · {e.classification} · {e.architecture} ·{" "}
            {e.purpose}
          </p>
          <p>
            Check coverage {e.coverage}% · Task success{" "}
            {e.task_success == null ? "unmeasured" : e.task_success + "%"}
            {e.task_coverage != null &&
              " · Task coverage " + e.task_coverage + "%"}
          </p>
          {e.limitations.length > 0 && (
            <p>
              Limitations · {e.limitations.join(" · ").replaceAll("_", " ")}
            </p>
          )}
          <h2>Checks</h2>
          {e.checks.map((c) => (
            <section key={c.category}>
              <b>
                {c.category.replaceAll("_", " ")} · {c.state}
              </b>{" "}
              — {c.evidence}
              {c.paths.length > 0 && <p>{c.paths.join(" · ")}</p>}
            </section>
          ))}
          <h2>Agent trace</h2>
          {scan.timeline && <p>{scan.timeline.join(" → ")}</p>}
          {!e.trials.length && <p>No tasks executed.</p>}
          {e.trials.map((t) => (
            <section key={t.task}>
              <b>
                {t.task} · {t.status}
              </b>
              {t.elapsed_ms != null && " · " + t.elapsed_ms + " ms"}
              <p>{t.inspected.join(" → ")}</p>
              {t.path && (
                <p>
                  Source · {t.path} · text node {t.passage}
                </p>
              )}
              {t.comparison && <p>{t.comparison}</p>}
              {t.digest && <small>Answer SHA-256 · {t.digest}</small>}
            </section>
          ))}
        </>
      )}
      {r.pages.map((page, index) => (
        <div key={index}>
          <h2>
            {page.path} · {page.score.overall} / 100
          </h2>
          {page.score.findings.map((f) => (
            <section key={f.rule}>
              <b>
                {f.rule} · {f.passed ? "Pass" : "Fix"}
              </b>{" "}
              — {f.evidence}
              {f.recommendation && <p>{f.recommendation}</p>}
            </section>
          ))}
        </div>
      ))}
    </article>
  );
}

export default function ExportControls({ scan }: { scan: Scan }) {
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    // Print from the full snapshot regardless of the selected dashboard tab.
    // Mounting on demand avoids duplicating large reports in the screen DOM.
    const media = window.matchMedia("print");
    const prepare = () => flushSync(() => setPrinting(true));
    const restore = () => setPrinting(false);
    const change = () => setPrinting(media.matches);
    change();
    window.addEventListener("beforeprint", prepare);
    window.addEventListener("afterprint", restore);
    media.addEventListener("change", change);
    return () => {
      window.removeEventListener("beforeprint", prepare);
      window.removeEventListener("afterprint", restore);
      media.removeEventListener("change", change);
    };
  }, []);
  return (
    <div
      className="flex flex-wrap gap-2"
      role="group"
      aria-label="Export report"
    >
      <button
        type="button"
        className="outlineButton"
        onClick={() => download(scan, "json")}
      >
        JSON
      </button>
      <button
        type="button"
        className="outlineButton"
        onClick={() => download(scan, "csv")}
      >
        CSV
      </button>
      <button
        type="button"
        className="outlineButton"
        onClick={() => window.print()}
      >
        Print / PDF
      </button>
      {printing &&
        createPortal(<PrintReport scan={snapshot(scan)} />, document.body)}
    </div>
  );
}
