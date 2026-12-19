import test from "node:test";
import assert from "node:assert/strict";
import { average, fixes, previous } from "../app/report.ts";

test("skip newer scans, failed scans and other origins", () => {
  const rows = ["a", "a", "b", "a", "a"].map((target, id) => ({
    id,
    target,
    score: id === 3 ? null : 50,
  }));
  assert.equal(previous(rows, rows[1]), rows[4]);
  assert.equal(previous(rows, rows[4]), undefined);
});
test("rank fixes by affected pages and preserve the evidence", () => {
  const pages = [["title", "main"], ["main"]].map((rules, i) => ({
    path: "/" + i,
    score: {
      semantics: i * 100,
      findings: rules.map((rule) => ({
        rule,
        passed: false,
        evidence: "missing",
      })),
    },
  }));
  assert.deepEqual(fixes(pages)[0].examples, ["/0 · missing", "/1 · missing"]);
  assert.equal(average(pages, "semantics"), 50);
  assert.equal(average([], "semantics"), null);
});
