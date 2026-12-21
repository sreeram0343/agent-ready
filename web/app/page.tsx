"use client";

import { useState, type FormEvent } from "react";
import { Brand, ThemeButton } from "./brand";
import AssistantPanel from "./assistant";
import demo from "./demo.json";
import Dashboard from "./dashboard";
import type { Scan, Summary } from "./report";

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
          <Brand />
          <span className="ml-auto text-xs ">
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
          <ThemeButton />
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
          <p role="alert" className="mb-6 ">
            {error}
          </p>
        )}
        {current ? (
          <>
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
            <AssistantPanel
              key={`ai-${current.id}`}
              scanId={current.id}
              token={token}
            />
          </>
        ) : (
          <p>No scans yet. Enter an approved origin to start.</p>
        )}
        <footer className="mt-6 text-xs">
          {token ? "Latest 100 scans · " : "Synthetic scans · "}Readiness
          averages measured categories. Page diagnostics are separate.
        </footer>
      </main>
    </>
  );
}
