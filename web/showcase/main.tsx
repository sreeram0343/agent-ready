import { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import Dashboard from "../app/dashboard";
import { Brand, ThemeButton } from "../app/brand";
import demo from "../app/demo.json";
import type { Scan } from "../app/report";
import { importReport } from "./import";

import { motion, MotionConfig } from "framer-motion";
import { Orbit } from "./orbit";
import PublicAssistant from "./public_ai";
import { readScan, ScanError } from "./scan";

declare const __SCAN_ORIGIN__: string;
declare const __VERIFY__: boolean;

// A random same-origin channel avoids exposing the report window to widget code.
function verifyScan(signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const id = crypto.randomUUID();
    const channel = new BroadcastChannel(id);
    const abort = () => {
      channel.close();
      reject(new ScanError("Verification timed out. Allow pop-ups and try again."));
    };
    signal.addEventListener("abort", abort, { once: true });
    channel.onmessage = ({ data }) => {
      if (typeof data !== "string" || !data || data.length > 2048) return;
      signal.removeEventListener("abort", abort);
      channel.close();
      resolve(data);
    };
    window.open("./verify.html#" + id, "_blank", "noopener,noreferrer");
  });
}

const repo = "https://github.com/sreeram0343/agent-ready";

function Showcase() {
  const [current, setCurrent] = useState<Scan | null>(null);
  // Public history lives in this tab's memory. Never persist targets or imported files.
  const [history, setHistory] = useState<Scan[]>([]);
  const [error, setError] = useState("");
  const [value, setValue] = useState("");
  const [status, setStatus] = useState("");
  const controller = useRef<AbortController | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const sample = demo.some((item) => item.id === current?.id);
  const local = current?.id === "local";
  function show(scan: Scan | null) {
    controller.current?.abort();
    controller.current = null;
    setCurrent(scan);
    setStatus("");
    setError("");
    window.scrollTo(0, 0);
  }
  async function analyze() {
    const input = value.trim();
    const url = /^https?:\/\//i.test(input) ? input : "https://" + input;
    if (
      !URL.canParse(url) ||
      !new URL(url).hostname.includes(".") ||
      /[?#@\\\s]/.test(input) ||
      new URL(url).port
    ) {
      setError(
        "Enter a public website address without credentials, parameters or custom ports.",
      );
      return;
    }
    const task = new AbortController();
    controller.current = task;
    setError("");
    setStatus("Connecting to scanner");
    const timer = setTimeout(() => task.abort(), 120000);
    try {
      if (__VERIFY__) setStatus("Complete verification in the new window");
      const turnstile_token = __VERIFY__ ? await verifyScan(task.signal) : undefined;
      setStatus("Connecting to scanner");
      const response = await fetch(__SCAN_ORIGIN__ + "/v1/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, turnstile_token }),
        credentials: "omit",
        redirect: "error",
        signal: task.signal,
      });
      const scan = await readScan(response, (msg) => {
        if (controller.current === task) setStatus(msg);
      });
      if (controller.current === task) {
        setHistory((rows) => [scan, ...rows].slice(0, 10));
        show(scan);
      }
    } catch (err) {
      if (controller.current === task) {
        show(null);
        setError(
          err instanceof ScanError
            ? err.message
            : "Could not reach the scanner. Please try again.",
        );
      }
    } finally {
      clearTimeout(timer);
    }
  }
  async function open(file?: File) {
    if (!file) return;
    setError("");
    try {
      if (file.size > 5 * 1024 * 1024) throw Error();
      show(importReport(await file.text(), file.lastModified));
    } catch {
      setError(
        "Choose a UTF-8 AgentReady CLI JSON report with scored pages, up to 5 MiB.",
      );
    }
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className={current ? "report" : "landing"}>
        <header>
          <nav className="flex items-center justify-between">
            <button
              className="plain flex"
              aria-label="AgentReady home"
              onClick={() => show(null)}
            >
              <Brand />
            </button>
            <div className="flex items-center gap-3 sm:gap-6">
              <input
                hidden
                ref={picker}
                disabled={!!status}
                type="file"
                accept=".json,application/json"
                aria-label="CLI report"
                onChange={(e) => {
                  void open(e.currentTarget.files?.[0]);
                  e.currentTarget.value = "";
                }}
              />
              {current && (
                <button className="plain" onClick={() => show(null)}>
                  New scan
                </button>
              )}
              {!current && !status && history.length > 0 && (
                <button className="plain" onClick={() => show(history[0])}>
                  History
                </button>
              )}
              {!status && (
                <button
                  className="outlineButton"
                  onClick={() =>
                    local ? show(demo[0]) : picker.current?.click()
                  }
                >
                  {local ? "Close report" : "Open report"}
                </button>
              )}
              <ThemeButton />
            </div>
          </nav>
        </header>
        {current ? (
          <motion.main
            className="frame py-9"
            key={current.id}
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
          >
            <p className="muted mb-5">
              {sample
                ? "Interactive demo · Sample data"
                : local
                  ? "Local report · File date shown"
                  : "Live analysis · " +
                    new Date(current.created_at).toLocaleString()}
            </p>
            {error && <p role="alert">{error}</p>}
            {!sample && !local && (
              <div className="mb-6 flex flex-wrap items-center gap-4 text-xs">
                <span>Last 10 scans in this tab · Reload to clear</span>
                <button
                  className="outlineButton"
                  onClick={() => {
                    setHistory([]);
                    setValue("");
                    show(null);
                  }}
                >
                  Clear history
                </button>
              </div>
            )}
            <Dashboard
              current={current}
              history={sample ? demo : local ? [current] : history}
              busy={false}
              select={(id) =>
                show((sample ? demo : history).find((s) => s.id === id)!)
              }
            />
            <PublicAssistant
              key={`ai-${current.id}`}
              scan={current}
              origin={__SCAN_ORIGIN__}
              isLive={!sample && !local}
            />
            <p className="muted py-6">
              Site scores average measured categories. Page diagnostics use
              equal weights for discovery and semantics.
            </p>
          </motion.main>
        ) : (
          <main className="hero">
            <Orbit busy={!!status} />
            {status ? (
              <motion.div
                key="progress"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
              >
                <h1>Analyzing your website</h1>
                <p role="status">{status}</p>
                <div className="pulse" />
                <p className="muted">
                  {status === "Connecting to scanner"
                    ? "The free server may take a minute to wake up."
                    : "Checking public pages on " + value}
                </p>
                <button
                  className="outlineButton mt-6"
                  onClick={() => show(null)}
                >
                  Cancel
                </button>
              </motion.div>
            ) : (
              <motion.div
                key="form"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.45 }}
              >
                <h1>Is your website ready for AI?</h1>
                <p>
                  See how AI agents discover, understand, and navigate your
                  site.
                </p>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void analyze();
                  }}
                >
                  <svg
                    viewBox="0 0 24 24"
                    width="22"
                    height="22"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.55"
                    aria-hidden="true"
                  >
                    <circle cx="12" cy="12" r="10" />
                    <ellipse cx="12" cy="12" rx="4.5" ry="10" />
                    <path d="M2 12h20" />
                  </svg>
                  <input
                    aria-label="Website URL"
                    placeholder="Enter your website URL"
                    required
                    maxLength={2048}
                    autoComplete="off"
                    inputMode="url"
                    spellCheck={false}
                    value={value}
                    onChange={(e) => {
                      setError("");
                      setValue(e.target.value);
                    }}
                  />
                  <button className="flex items-center gap-3">
                    Analyze{" "}
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      aria-hidden="true"
                    >
                      <path d="M3 12h17m-7-7 7 7-7 7" />
                    </svg>
                  </button>
                </form>
                {error && <p role="alert">{error}</p>}
                <button className="plain demo" onClick={() => show(demo[0])}>
                  <svg
                    aria-hidden="true"
                    width="17"
                    height="17"
                    viewBox="0 0 18 18"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.4"
                  >
                    <rect x="2" y="2" width="14" height="14" rx="3" />
                    <path d="M6 12V9m3 3V5m3 7V7" />
                  </svg>
                  View demo report
                </button>
              </motion.div>
            )}
          </main>
        )}
        <footer className="flex flex-wrap items-center justify-between gap-3">
          <span>Only scan sites you have permission to test.</span>
          <div className="flex gap-5">
            <a href={repo + "#website-discovery"}>CLI reports ↗</a>
            <a href={repo}>GitHub ↗</a>
          </div>
        </footer>
      </div>
    </MotionConfig>
  );
}
createRoot(document.getElementById("app")!).render(<Showcase />);
