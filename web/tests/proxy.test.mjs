import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import test from "node:test";
import { GET, POST } from "../app/api/scans/route.ts";
import config from "../next.config.mjs";

const endpoint = "https://dashboard.example/api/scans";
const headers = {
  authorization: "Bearer " + randomBytes(32).toString("hex"),
  "content-type": "application/json",
};
const post = (body) => new Request(endpoint, { method: "POST", body, headers });

test("rejects unsupported requests without forwarding them", async (t) => {
  const outbound = t.mock.method(globalThis, "fetch", async () =>
    Response.json([]),
  );
  assert.equal((await GET(new Request(endpoint))).status, 401);
  assert.equal(
    (await GET(new Request(endpoint + "?id=invalid", { headers }))).status,
    400,
  );
  assert.equal((await POST(post("é".repeat(4097)))).status, 413);
  const plain = post("text");
  plain.headers.delete("content-type");
  assert.equal((await POST(plain)).status, 415);
  assert.equal(outbound.mock.callCount(), 0);
});

test("only forwards to an approved transport and preserves cooldowns", async (t) => {
  const prior = process.env.API_BASE_URL;
  t.after(() => {
    if (prior === undefined) delete process.env.API_BASE_URL;
    else process.env.API_BASE_URL = prior;
  });
  const outbound = t.mock.method(globalThis, "fetch", async () =>
    Response.json({}, { status: 429, headers: { "Retry-After": "30" } }),
  );
  process.env.API_BASE_URL = "http://other.example";
  assert.equal((await POST(post("{}"))).status, 502);
  assert.equal(outbound.mock.callCount(), 0);
  process.env.API_BASE_URL = "http://api:8000";
  const response = await POST(post("{}"));
  const [url, options] = outbound.mock.calls[0].arguments;
  assert.equal(url, "http://api:8000/scans");
  assert.equal(options.redirect, "error");
  assert.equal(response.headers.get("retry-after"), "30");
  assert.equal(response.headers.get("cache-control"), "no-store");
});

test("refuse framing and third-party browser connections", async () => {
  const [{ headers }] = await config.headers();
  const csp = headers.find((h) => h.key === "Content-Security-Policy").value;
  assert.match(csp, /frame-ancestors 'none'/);
  assert.match(csp, /connect-src 'self'/);
});
