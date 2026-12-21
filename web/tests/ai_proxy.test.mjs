import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import test from "node:test";
import { GET, POST } from "../app/api/ai/route.ts";

const scanId = "12345678-1234-4234-8234-123456789abc";
const base = "https://dashboard.example/api/ai";
const headers = {
  authorization: "Bearer " + randomBytes(32).toString("hex"),
  "content-type": "application/json",
};

test("rejects unauthorized or malformed AI proxy requests", async (t) => {
  const outbound = t.mock.method(globalThis, "fetch", async () =>
    Response.json({}),
  );
  assert.equal((await GET(new Request(base))).status, 401);
  assert.equal(
    (
      await POST(
        new Request(`${base}?id=bad&mode=analyze`, {
          method: "POST",
          headers,
          body: "{}",
        }),
      )
    ).status,
    400,
  );
  assert.equal(
    (
      await POST(
        new Request(`${base}?id=${scanId}&mode=unknown`, {
          method: "POST",
          headers,
          body: "{}",
        }),
      )
    ).status,
    400,
  );
  assert.equal(
    (
      await POST(
        new Request(`${base}?id=${scanId}&mode=assistant`, {
          method: "POST",
          headers,
          body: "x".repeat(8193),
        }),
      )
    ).status,
    413,
  );
  assert.equal(outbound.mock.callCount(), 0);
});

test("forwards valid operator AI calls with no-store and Retry-After", async (t) => {
  const prior = process.env.API_BASE_URL;
  t.after(() => {
    if (prior === undefined) delete process.env.API_BASE_URL;
    else process.env.API_BASE_URL = prior;
  });
  process.env.API_BASE_URL = "http://api:8000";
  const outbound = t.mock.method(globalThis, "fetch", async () =>
    Response.json(
      { provider: "fallback" },
      { status: 429, headers: { "Retry-After": "12" } },
    ),
  );
  const statusResp = await GET(new Request(base, { headers }));
  assert.equal(outbound.mock.calls[0].arguments[0], "http://api:8000/ai/status");
  assert.equal(statusResp.headers.get("cache-control"), "no-store");

  const assistResp = await POST(
    new Request(`${base}?id=${scanId}&mode=assistant`, {
      method: "POST",
      headers,
      body: JSON.stringify({ question: "What should I fix?" }),
    }),
  );
  assert.equal(
    outbound.mock.calls[1].arguments[0],
    `http://api:8000/scans/${scanId}/assistant`,
  );
  assert.equal(assistResp.headers.get("retry-after"), "12");
  assert.equal(assistResp.headers.get("cache-control"), "no-store");
});
