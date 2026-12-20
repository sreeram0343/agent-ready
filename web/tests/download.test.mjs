import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { exportData } from "../app/download.ts";

function example() {
  return JSON.parse(readFileSync("app/demo.json", "utf8"))[0];
}

test("downloads omit credentials, queries and unrecognized fields", () => {
  const scan = example();
  scan.target =
    "https://user:private-marker@site.example/profile?token=private-marker";
  scan.report.pages[0].path = "/profile?query=private-marker";
  scan.report.pages[0].html = "private-marker";
  scan.report.evaluation.trials[0].answer = "private-marker";
  scan.report.evaluation.trials[0].inspected = [
    "/profile?secret=private-marker",
  ];
  const json = exportData(scan, "json");
  assert.ok(!json.includes("private-marker"));
  assert.ok(!exportData(scan, "csv").includes("private-marker"));
  assert.equal(JSON.parse(json).target, "https://site.example/profile");
  assert.equal(
    JSON.parse(json).report.evaluation.checks.length,
    scan.report.evaluation.checks.length,
  );
  assert.equal(scan.report.pages[0].path, "/profile?query=private-marker");
});

test("CSV escapes quotes and neutralizes formula and row injection", () => {
  const scan = example();
  const finding = scan.report.pages[0].score.findings[0];
  finding.evidence = ' "quoted", example\r\n=untrusted';
  for (const prefix of ["=", "+", "-", "@", "＝", "＠"]) {
    finding.recommendation = "\t\u200b" + prefix + "SUM(1,2)";
    const csv = exportData(scan, "csv");
    assert.ok(csv.includes("\"'  " + prefix + 'SUM(1,2)"'));
    assert.ok(csv.includes('" ""quoted"", example  =untrusted"'));
    assert.ok(csv.includes('"task",'));
    assert.ok(csv.includes('"check",'));
    assert.ok(!csv.includes("\n="));
  }
});

test("exports work for partial scans without a score or task data", () => {
  const scan = example();
  scan.score = null;
  scan.report.pages = [];
  scan.report.evaluation = null;
  scan.report.stop_reason = "policy_unavailable";
  const csv = exportData(scan, "csv");
  assert.ok(csv.includes('"policy_unavailable",""'));
  assert.equal(JSON.parse(exportData(scan, "json")).score, null);
});
