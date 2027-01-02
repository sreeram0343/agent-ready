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
  timeline?: string[];
  notice?: string;
  ai_token?: string;
  report: {
    evaluation?: {
      version: string;
      classification: string;
      purpose: string;
      architecture: string;
      signals: string[];
      coverage: number;
      task_success: number | null;
      task_coverage?: number | null;
      sampled: string[];
      limitations: string[];
      latency_ms?: number | null;
      provider_cost_usd: number;
      model_tokens: number;
      rejected_candidates: number;
      checks: {
        category: string;
        state: string;
        evidence: string;
        paths: string[];
        fraction: number | null;
      }[];
      trials: {
        task: string;
        status: string;
        inspected: string[];
        path: string | null;
        passage: number | null;
        baseline_rank?: number | null;
        supported_value?: string | null;
        elapsed_ms?: number | null;
        comparison?: string | null;
        digest?: string | null;
      }[];
    } | null;
    sitemap?: { attempted: number; parsed: number; missing: number; entries: number } | null;
    discovered?: number | null;
    skipped?: number | null;
    crawl_ms?: number;
    retries?: number;
    stop_reason?: string | null;
    urls?: {
      path: string;
      outcome: string;
      reason: string | null;
      status: number | null;
    }[];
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

export function compareChecks(current: Scan, reference: Scan) {
  const a = current.report.evaluation;
  const b = reference.report.evaluation;
  if (!a || !b || a.version !== b.version) return [];
  return a.checks.flatMap((check) => {
    const prior = b.checks.find((item) => item.category === check.category);
    if (prior?.fraction == null || check.fraction == null) return [];
    return [
      {
        category: check.category,
        delta: Math.round((check.fraction - prior.fraction) * 1000) / 10,
      },
    ];
  });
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
