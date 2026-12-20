import type { Finding, Scan } from "../app/report";

// Retain only the fields the UI needs. Never render imported HTML or fetch page URLs.
function number(value: unknown, max = Number.MAX_SAFE_INTEGER) {
  if (
    typeof value !== "number" ||
    !Number.isFinite(value) ||
    value < 0 ||
    value > max
  )
    throw Error("Invalid metric");
  return value;
}

function text(value: unknown) {
  if (typeof value !== "string" || value.length > 2048)
    throw Error("Invalid field");
  return value;
}

function finding(value: Finding): Finding {
  if (typeof value.passed !== "boolean") throw Error("Invalid check");
  return {
    passed: value.passed,
    category: text(value.category),
    rule: text(value.rule),
    evidence: text(value.evidence),
    recommendation: value.passed ? null : text(value.recommendation),
  };
}

export function importReport(json: string, timestamp: number): Scan {
  const data = JSON.parse(json);
  if (
    !Array.isArray(data.pages) ||
    !data.pages.length ||
    data.pages.length > 5000
  )
    throw Error("Expected 1–5000 scored pages");
  const target = new URL(text(data.pages[0].url)).origin;
  const pages = data.pages.map(
    (page: {
      url: string;
      score: Scan["report"]["pages"][number]["score"];
    }) => {
      const url = new URL(text(page.url));
      if (
        !["http:", "https:"].includes(url.protocol) ||
        url.origin !== target ||
        url.username ||
        url.password
      )
        throw Error("Expected a single website");
      const s = page.score;
      if (!Array.isArray(s.findings) || s.findings.length > 32)
        throw Error("Invalid findings");
      return {
        path: url.pathname,
        score: {
          overall: number(s.overall, 100),
          discoverability: number(s.discoverability, 100),
          semantics: number(s.semantics, 100),
          findings: s.findings.map(finding),
        },
      };
    },
  );
  return {
    id: "local",
    target,
    created_at: new Date(timestamp).toISOString(),
    score: data.site_score === null ? null : number(data.site_score, 100),
    report: {
      pages,
      attempted: number(data.attempted),
      failed: number(data.failed),
      blocked: number(data.blocked),
      duplicates: number(data.duplicates),
    },
  };
}
