"use client";

import { useState, type FormEvent } from "react";
import demo from "./demo.json";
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

function Dashboard({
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

export default function Home() {
  const [token, setToken] = useState("");
  const [history, setHistory] = useState<Summary[]>(demo);
  const [current, setCurrent] = useState<Scan | null>(demo[0]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [connecting, setConnecting] = useState(false);

  async function request(key: string, id?: string, url?: string) {
    const response = await fetch(
      "/api/scans" + (id ? "?id=" + encodeURIComponent(id) : ""),
      {
        method: url ? "POST" : "GET",
        headers: {
          Authorization: "Bearer " + key,
          "Content-Type": "application/json",
        },
        body: url ? JSON.stringify({ url }) : undefined,
      },
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Request failed.");
    return data;
  }

  async function load(key: string, id?: string, url?: string) {
    setError("");
    setBusy(true);
    try {
      if (id) {
        setCurrent(await request(key, id));
        return;
      }
      const created: Scan | null = url
        ? await request(key, undefined, url)
        : null;
      const rows: Summary[] = await request(key);
      const latest =
        created || (rows.length ? await request(key, rows[0].id) : null);
      setToken(key);
      setHistory(rows);
      setCurrent(latest);
      setConnecting(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load reports.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("value")).trim();
    if (value) void (token ? load(token, undefined, value) : load(value));
  }

  return (
    <>
      <header>
        <div className="frame flex items-center gap-3 py-4">
          <svg width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
            <rect width="36" height="36" rx="11" fill="#7ae7c4" />
            <path
              d="M8 25 18 8l10 17M13 20h10"
              stroke="#103438"
              strokeWidth="3.5"
              fill="none"
              strokeLinejoin="round"
            />
          </svg>
          <b className="text-xl tracking-tight">AgentReady</b>
          <span className="ml-auto text-xs text-emerald-100">
            {token ? "Connected" : "Offline demo"}
          </span>
          <button
            className="outlineButton"
            disabled={busy}
            onClick={() => {
              setError("");
              if (token) {
                setToken("");
                setHistory(demo);
                setCurrent(demo[0]);
              } else setConnecting(!connecting);
            }}
          >
            {token ? "Disconnect" : connecting ? "Cancel" : "Connect API"}
          </button>
        </div>
      </header>
      <main className="frame py-9">
        {(connecting || token) && (
          <form
            key={token ? "url" : "token"}
            className="panel mb-6 flex flex-wrap gap-3"
            onSubmit={submit}
          >
            <input
              className="flex-1 min-w-0"
              name="value"
              required
              type={token ? "url" : "password"}
              autoComplete="off"
              aria-label={token ? "Approved website origin" : "API token"}
              placeholder={
                token
                  ? "Approved website origin, e.g. https://example.org"
                  : "API token · kept in memory only"
              }
            />
            <button disabled={busy}>
              {busy ? "Working…" : token ? "Run scan" : "Connect"}
            </button>
            {token && (
              <button type="button" disabled={busy} onClick={() => load(token)}>
                Refresh
              </button>
            )}
          </form>
        )}
        {error && (
          <p role="alert" className="mb-6 text-red-800">
            {error}
          </p>
        )}
        {current ? (
          <Dashboard
            key={current.id}
            current={current}
            history={history}
            busy={busy}
            select={(id) =>
              token
                ? void load(token, id)
                : setCurrent(demo.find((item) => item.id === id)!)
            }
          />
        ) : (
          <p>No scans yet. Enter an approved origin to start.</p>
        )}
        <footer className="mt-6 text-xs">
          {token ? "Latest 100 scans · " : "Synthetic scans · "}Scores average
          successfully parsed pages. Each category contributes 50%.
        </footer>
      </main>
    </>
  );
}
