"use client";

import { animate, motion, useReducedMotion } from "framer-motion";
import { useEffect, useState } from "react";
import Evidence, { Example } from "./evidence";
import {
  average,
  fixes,
  previous,
  compareChecks,
  type Scan,
  type Summary,
} from "./report";
import ExportControls from "./exports";

const date = (value: string) =>
  new Date(value).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
const round = (value: number | null) =>
  value === null ? "—" : Math.round(value);

function Gauge({ score }: { score: number | null }) {
  const reduced = useReducedMotion();
  const [value, setValue] = useState(0);
  useEffect(() => {
    if (reduced || !score) return;
    const control = animate(0, score, {
      duration: 0.85,
      ease: "easeOut",
      onUpdate: setValue,
    });
    return () => control.stop();
  }, [score, reduced]);
  return (
    <div className="ringScore">
      <svg viewBox="0 0 120 120" fill="none" strokeWidth="8" aria-hidden="true">
        <circle cx="60" cy="60" r="54" stroke="var(--wash)" />
        <motion.circle
          cx="60"
          cy="60"
          r="54"
          stroke="currentColor"
          strokeLinecap="round"
          initial={{ pathLength: 0 }}
          animate={{ pathLength: (score ?? 0) / 100 }}
          transition={{ duration: reduced ? 0 : 0.85, ease: "easeOut" }}
        />
      </svg>
      <strong>{score === null ? "—" : round(reduced ? score : value)}</strong>
      <small>/ 100</small>
    </div>
  );
}

export default function Dashboard({
  current,
  history,
  select,
  busy,
}: {
  current: Scan;
  history: Summary[];
  select: (key: string) => void;
  busy: boolean;
}) {
  const reduced = useReducedMotion();
  const [metric, setMetric] = useState("");
  const [active, setActive] = useState(0);
  const { pages, failed, attempted, blocked } = current.report;
  const prior = previous(history, current);
  const [reference, setReference] = useState("");
  const alternatives = history.filter(
    (s): s is Scan => s.id !== current.id && "report" in s,
  );
  const comparison = alternatives.find((s) => s.id === reference);
  const changes = comparison ? compareChecks(current, comparison) : [];
  const delta =
    current.score != null && prior?.score != null
      ? current.score - prior.score
      : null;
  const groups = fixes(pages);
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
        <div>
          <p className="label mb-2">Website readiness</p>
          <h1>{new URL(current.target).host}</h1>
        </div>
        {history.length > 1 && (
          <label className="flex flex-col gap-1.5 text-sm">
            Scan history
            <select
              disabled={busy}
              value={current.id}
              onChange={(e) => select(e.target.value)}
            >
              {history.map((s) => (
                <option key={s.id} value={s.id}>
                  {new URL(s.target).host} · {date(s.created_at)} ·{" "}
                  {round(s.score)} pts · {s.id.slice(0, 6)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-4 mb-5 print:hidden">
        <ExportControls scan={current} />
        {alternatives.length > 0 && (
          <select
            aria-label="Compare with"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
          >
            <option value="">Compare with…</option>
            {alternatives.map((row) => (
              <option key={row.id} value={row.id}>
                {new URL(row.target).host} · {date(row.created_at)} ·{" "}
                {row.id.slice(0, 6)}
              </option>
            ))}
          </select>
        )}
      </div>
      {comparison && (
        <section className="panel mb-5">
          <h2>
            {current.target === comparison.target &&
            Date.parse(current.created_at) > Date.parse(comparison.created_at)
              ? "Regression check"
              : "Website comparison"}
          </h2>
          <p className="muted">
            Current minus {new URL(comparison.target).host} ·{" "}
            {date(comparison.created_at)}. Only shared measurements from the
            same rubric are shown. Page samples can differ.
          </p>
          <div className="flex flex-wrap gap-2 mt-4">
            {changes.length
              ? changes.map((c) => (
                  <span className="pill capitalize" key={c.category}>
                    {c.category.replaceAll("_", " ")} {c.delta > 0 ? "+" : ""}
                    {c.delta} pts
                  </span>
                ))
              : "No comparable measurements"}
          </div>
        </section>
      )}
      <section className="panel overview grid gap-7 md:grid-cols-[1fr_1fr_0.8fr]">
        <div className="flex items-center gap-5">
          <Gauge score={current.score} />
          <div>
            <h2>Site score</h2>
            {delta === null ? (
              <p className="muted">No comparison</p>
            ) : (
              <>
                <div className={delta >= 0 ? "gain" : "loss"}>
                  {delta > 0 ? "+" : ""}
                  {delta.toFixed(1)} points
                </div>
                <small>vs {date(prior!.created_at)}</small>
              </>
            )}
          </div>
        </div>
        <div className="grid content-center gap-5">
          <p className="label">Page diagnostics</p>
          {(["discoverability", "semantics"] as const).map((name) => {
            const score = average(pages, name);
            return (
              <button
                className="metric"
                key={name}
                aria-pressed={metric === name}
                onClick={() => setMetric(metric === name ? "" : name)}
              >
                <div className="flex justify-between capitalize text-sm font-semibold mb-2">
                  {name}
                  <span>{round(score)}</span>
                </div>
                <div className="bar">
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: (score ?? 0) + "%" }}
                    transition={{ duration: reduced ? 0 : 0.7 }}
                  />
                </div>
              </button>
            );
          })}
          {metric && (
            <p className="muted">
              {metric === "discoverability"
                ? "How easily agents can identify and navigate your pages."
                : "How clearly HTML describes structure and controls."}{" "}
              Worth 50% of the page diagnostic. The site score uses measured
              readiness checks.
            </p>
          )}
        </div>
        <div className="stats grid content-center gap-2">
          {[
            ...(current.report.discovered != null
              ? [
                  ["Discovered", current.report.discovered],
                  ["Skipped", current.report.skipped ?? 0],
                ]
              : []),
            ["Pages scored", pages.length + " / " + attempted],
            ["Failed attempts", failed],
            ["Blocked URLs", blocked],
          ].map(([label, value]) => (
            <div key={label} className="flex justify-between">
              <span>{label}</span>
              <b>{value}</b>
            </div>
          ))}
        </div>
      </section>
      <Evidence
        scan={current}
        inspect={(index) => {
          setActive(index);
          document
            .getElementById("page-evidence")
            ?.scrollIntoView({ behavior: "smooth" });
        }}
      />
      <div className="grid lg:grid-cols-[1.2fr_1fr] gap-5 mt-5 items-start">
        <section className="panel">
          <h2>
            Priority fixes <span className="pill">{groups.length}</span>
          </h2>
          <p className="muted">Page diagnostics ranked by reach</p>
          {!groups.length && (
            <p className="mt-6">
              {pages.length
                ? "All applicable checks passed."
                : "No pages scored."}
            </p>
          )}
          {groups.map(({ finding, examples }, i) => (
            <details key={finding.rule} open={i === 0}>
              <summary>
                <span className="rank">{String(i + 1).padStart(2, "0")}</span>
                <span className="flex-1">{finding.recommendation}</span>
                <small>
                  {examples.length} {examples.length === 1 ? "page" : "pages"}
                </small>
              </summary>
              <ul className="examples">
                {examples.map((item, j) => (
                  <li key={j}>{item}</li>
                ))}
              </ul>
              <Example rule={finding.rule} />
            </details>
          ))}
        </section>
        <section className="panel">
          <h2 id="page-evidence">Page evidence</h2>
          <p className="muted">Inspect the checks behind each page score</p>
          {pages.length > 0 && (
            <>
              {pages.length > 1 && (
                <div className="pageBars" role="group" aria-label="Page scores">
                  {pages.map((p, i) => (
                    <button
                      key={i}
                      aria-label={"Inspect " + p.path}
                      title={p.path + " · " + round(p.score.overall)}
                      aria-pressed={active === i}
                      onClick={() => setActive(i)}
                    >
                      <motion.span
                        initial={{ height: 0 }}
                        animate={{ height: p.score.overall + "%" }}
                        transition={{ duration: reduced ? 0 : 0.55 }}
                      />
                    </button>
                  ))}
                </div>
              )}
              <select
                className="w-full my-4"
                aria-label="Page path"
                value={active}
                onChange={(e) => setActive(Number(e.target.value))}
              >
                {pages.map((p, i) => (
                  <option key={i} value={i}>
                    {p.path} · {round(p.score.overall)} / 100
                  </option>
                ))}
              </select>
              {pages[active].score.findings.map((f) => (
                <div className="check" key={f.rule}>
                  <span className={f.passed ? "ok" : "warn"}>
                    {f.passed ? "Pass" : "Fix"}
                  </span>
                  <span className="capitalize">
                    {f.rule.replaceAll("_", " ")}
                  </span>
                  <small>{f.evidence}</small>
                </div>
              ))}
            </>
          )}
        </section>
      </div>
    </>
  );
}
