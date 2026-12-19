"use client";

import { useState } from "react";
import { average, fixes, previous, type Scan, type Summary } from "./report";

const date = (value: string) =>
  new Date(value).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
const round = (value: number | null) =>
  value === null ? "—" : Math.round(value);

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
  const [active, setActive] = useState(0);
  const { pages, failed, attempted, blocked } = current.report;
  const prior = previous(history, current);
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
      </div>
      <section className="panel overview grid gap-7 md:grid-cols-[1fr_1fr_0.8fr]">
        <div className="flex items-center gap-5">
          <div
            className="ringScore"
            style={{
              background:
                "conic-gradient(#087769 " +
                (current.score ?? 0) +
                "%, #e6eeec 0)",
            }}
          >
            <div>
              <strong>{round(current.score)}</strong>
              <small>/ 100</small>
            </div>
          </div>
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
          {(["discoverability", "semantics"] as const).map((name) => {
            const score = average(pages, name);
            return (
              <div key={name}>
                <div className="flex justify-between capitalize text-sm font-semibold mb-2">
                  {name}
                  <span>{round(score)}</span>
                </div>
                <div className="bar">
                  <div style={{ width: (score ?? 0) + "%" }} />
                </div>
              </div>
            );
          })}
        </div>
        <div className="stats grid content-center gap-2">
          {[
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
      <div className="grid lg:grid-cols-[1.2fr_1fr] gap-5 mt-5 items-start">
        <section className="panel">
          <h2>
            Priority fixes <span className="pill">{groups.length}</span>
          </h2>
          <p className="muted">Ranked by the number of affected pages</p>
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
            </details>
          ))}
        </section>
        <section className="panel">
          <h2>Page evidence</h2>
          <p className="muted">Inspect the checks behind each page score</p>
          {pages.length > 0 && (
            <>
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
