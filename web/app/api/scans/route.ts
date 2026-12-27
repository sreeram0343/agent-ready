const maximum = 8192;

function reject(status: number, detail: string) {
  return Response.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

async function boundedBody(request: Request) {
  if (Number(request.headers.get("content-length")) > maximum) return null;
  const reader = request.body?.getReader();
  if (!reader) return "";
  const bytes = new Uint8Array(maximum);
  let used = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done)
      return new TextDecoder("utf-8", { fatal: true }).decode(
        bytes.subarray(0, used),
      );
    if (used + value.length > maximum) {
      void reader.cancel().catch(() => {});
      return null;
    }
    bytes.set(value, used);
    used += value.length;
  }
}

// The operator supplies a bearer token. Never inject server credentials into the app.
async function forward(request: Request) {
  const id = new URL(request.url).searchParams.get("id");
  const post = request.method === "POST";
  if (
    id !== null &&
    (post || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(id))
  ) {
    return reject(400, "Invalid scan.");
  }
  const path = id ? "/scans/" + id : post ? "/scans" : "/scans?limit=100";
  const token = request.headers.get("authorization");
  if (!token || !/^Bearer [a-z0-9]{32,}$/i.test(token))
    return reject(401, "Token required.");
  if (
    post &&
    (request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !==
      "application/json" ||
      request.headers.has("content-encoding"))
  )
    return reject(415, "Expected uncompressed JSON.");
  try {
    const base = new URL(process.env.API_BASE_URL || "http://127.0.0.1:8000");
    const internal = [
      "http://api:8000",
      "http://127.0.0.1:8000",
      "http://localhost:8000",
    ];
    if (
      (base.protocol !== "https:" && !internal.includes(base.origin)) ||
      base.username ||
      base.password ||
      base.pathname !== "/" ||
      base.search ||
      base.hash
    )
      return reject(502, "Invalid service configuration.");
    const body = post ? await boundedBody(request) : undefined;
    if (body === null) return reject(413, "Request too large.");
    const response = await fetch(base.origin + path, {
      method: request.method,
      redirect: "error",
      cache: "no-store",
      headers: { Authorization: token, "Content-Type": "application/json" },
      body,
      signal: AbortSignal.timeout(100000),
    });
    const headers = new Headers({ "Cache-Control": "no-store" });
    const retry = response.headers.get("retry-after");
    if (retry && /^\d+$/.test(retry)) headers.set("Retry-After", retry);
    const text = await response.text();
    let payload: unknown;
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      payload = { detail: response.ok ? "Invalid upstream response." : "Upstream error." };
    }
    return Response.json(payload, {
      status: response.status,
      headers,
    });
  } catch {
    return reject(502, "Scan service unavailable.");
  }
}

export { forward as GET, forward as POST };
