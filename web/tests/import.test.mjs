import test from "node:test";
import assert from "node:assert/strict";
import { importReport } from "../showcase/import.ts";
import { readFileSync } from "node:fs";

function example() {
  const data = JSON.parse(readFileSync("app/demo.json", "utf8"))[0].report;
  for (const page of data.pages)
    page.url = "https://site.example" + page.path + "?key=private-marker";
  return data;
}

test("keep evidence and discard queries and free text", () => {
  const data = example();
  data.pages[0].title = "private-marker";
  const scan = importReport(JSON.stringify(data), 0);
  assert.equal(scan.target, "https://site.example");
  assert.equal(scan.report.pages[0].score.overall, 100);
  assert.ok(!JSON.stringify(scan).includes("private-marker"));
});

test("reject invalid origins and malformed report fields", () => {
  for (const url of [
    "file:///tmp",
    "https://another.example",
    "https://user@site.example",
  ]) {
    const data = example();
    data.pages[1].url = url;
    assert.throws(() => importReport(JSON.stringify(data), 0));
  }
  const data = example();
  data.pages[0].score.overall = 101;
  assert.throws(() => importReport(JSON.stringify(data), 0));
  assert.throws(() => importReport("{}", 0));
});
