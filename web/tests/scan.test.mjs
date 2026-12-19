import test from "node:test";
import assert from "node:assert/strict";
import { readScan } from "../showcase/scan.ts";

test("progress survives arbitrary stream boundaries", async () => {
  const events = [
    { stage: "checking_policy" },
    { stage: "parsed" },
    {
      stage: "complete",
      scan: {
        target: "https://example.org",
        report: { pages: [{ path: "/é" }] },
      },
    },
  ];
  const bytes = new TextEncoder().encode(
    events.map((e) => JSON.stringify(e) + "\n").join(""),
  );
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const seen = [];
  assert.deepEqual(
    await readScan(new Response(stream), (s) => seen.push(s)),
    events[2].scan,
  );
  assert.deepEqual(seen, [
    "Checking robots.txt",
    "Page parsed · 1 of up to 3 pages",
  ]);
});
test("surface throttling, blocked scans and truncated streams", async () => {
  for (const [response, message] of [
    [new Response("", { status: 429 }), /limit/],
    [new Response('{"stage":"error","message":"Blocked"}\n'), /Blocked/],
    [new Response(""), /early/],
  ]) {
    await assert.rejects(
      readScan(response, () => {}),
      message,
    );
  }
});
