"use client";

import { useEffect, useState } from "react";

export function Brand() {
  return (
    <span className="inline-flex items-center gap-2 text-xl font-semibold tracking-[-.055em]">
      <svg width="39" height="32" viewBox="0 0 44 36" aria-hidden="true">
        <path
          d="M31 13C23 13 16 29 9.8 29a8 8 0 0 1 0-16C17 13 24 29 31 29a8 8 0 0 0 8-9"
          stroke="currentColor"
          fill="none"
          strokeWidth="3.5"
          strokeLinecap="round"
        />
        <path d="M38 1q0 8 7 9-7 1-7 9-1-8-8-9 7-1 8-9" fill="currentColor" />
      </svg>
      AgentReady
    </span>
  );
}

export function ThemeButton() {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    try {
      setDark(localStorage.getItem("theme") === "dark");
    } catch {
      /* Storage is optional. */
    }
  }, []);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  return (
    <button
      className="theme"
      aria-label={dark ? "Light mode" : "Dark mode"}
      onClick={() => {
        setDark(!dark);
        try {
          localStorage.setItem("theme", dark ? "light" : "dark");
        } catch {
          /* Private browsing. */
        }
      }}
    >
      <svg
        width="18"
        height="18"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        fill="none"
        aria-hidden="true"
      >
        {dark ? (
          <>
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
          </>
        ) : (
          <path d="M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z" />
        )}
      </svg>
    </button>
  );
}
