export type Summary = {
  id: string;
  target: string;
  created_at: string;
  score: number | null;
};
export type Finding = {
  rule: string;
  category: string;
  passed: boolean;
  evidence: string;
  recommendation: string | null;
};
type Page = {
  path: string;
  score: {
    overall: number;
    semantics: number;
    discoverability: number;
    findings: Finding[];
  };
};
export type Scan = Summary & {
  report: {
    attempted: number;
    failed: number;
    blocked: number;
    duplicates: number;
    pages: Page[];
  };
};

// History is newest first. Never compare different sites or unscored attempts.
export function previous(history: Summary[], current: Summary) {
  const index = history.findIndex((item) => item.id === current.id);
  if (index < 0) return undefined;
  return history
    .slice(index + 1)
    .find((item) => item.target === current.target && item.score !== null);
}

export function fixes(pages: Page[]) {
  const groups = new Map<string, { finding: Finding; examples: string[] }>();
  for (const page of pages) {
    for (const finding of page.score.findings) {
      if (finding.passed) continue;
      const group = groups.get(finding.rule) ?? {
        finding,
        examples: [] as string[],
      };
      group.examples.push(page.path + " · " + finding.evidence);
      groups.set(finding.rule, group);
    }
  }
  // Breadth is reproducible and explainable. Equal counts retain rubric order.
  return Array.from(groups.values()).sort(
    (a, b) => b.examples.length - a.examples.length,
  );
}

export function average(
  pages: Page[],
  category: "semantics" | "discoverability",
) {
  return pages.length
    ? Math.round(
        pages.reduce((sum, page) => sum + page.score[category], 0) /
          pages.length,
      )
    : null;
}
