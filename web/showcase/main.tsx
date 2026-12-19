import { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import Dashboard from "../app/dashboard";
import { Brand, ThemeButton } from "../app/brand";
import demo from "../app/demo.json";
import type { Scan } from "../app/report";
import { importReport } from "./import";

function Showcase() {
  const [current, setCurrent] = useState<Scan>(demo[0]);
  const [error, setError] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const local = current.id === "local";
  async function open(file?: File) {
    if (!file) return;
    setError("");
    try {
      if (file.size > 5 * 1024 * 1024) throw Error();
      setCurrent(importReport(await file.text(), file.lastModified));
    } catch {
      setError(
        "Choose a UTF-8 AgentReady CLI JSON report with scored pages, up to 5 MiB.",
      );
    }
  }

  return (
    <>
      <header>
        <div className="frame flex items-center gap-3 py-4">
          <Brand />
          <a
            className="ml-auto text-sm  underline"
            href="https://github.com/sreeram0343/agent-ready"
          >
            GitHub
          </a>
          <input
            hidden
            ref={picker}
            type="file"
            accept=".json,application/json"
            aria-label="CLI report"
            onChange={(e) => {
              void open(e.currentTarget.files?.[0]);
              e.currentTarget.value = "";
            }}
          />
          <button
            className="outlineButton"
            onClick={() => {
              if (local) {
                setCurrent(demo[0]);
                setError("");
              } else picker.current?.click();
            }}
          >
            {local ? "Close report" : "Open report"}
          </button>
          <ThemeButton />
        </div>
      </header>
      <main className="frame py-9">
        <p className="muted mb-5">
          {local
            ? "Local report · File date shown. Close to clear this report."
            : "Interactive demo · Compare two sample scans or open a CLI report. Files stay in your browser."}
        </p>
        {error && (
          <p className="mb-4 " role="alert">
            {error}
          </p>
        )}
        <Dashboard
          key={current.id}
          current={current}
          history={local ? [current] : demo}
          busy={local}
          select={(id) => setCurrent(demo.find((s) => s.id === id)!)}
        />
        <footer className="mt-6 text-xs">
          Scores average successfully parsed pages. Each category contributes
          50%.{" "}
          <a
            className="underline"
            href="https://github.com/sreeram0343/agent-ready#website-discovery"
          >
            Generate a CLI report
          </a>
        </footer>
      </main>
    </>
  );
}

createRoot(document.getElementById("app")!).render(<Showcase />);
