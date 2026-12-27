const maximum = 8192;
const uuidPattern =
  /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;

function reject(status: number, detail: string) {
  return Response.json(
    { detail },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

function apiOrigin() {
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
      return null;
    return base.origin;
  } catch {
    return null;
  }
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

// Forward authenticated operator requests to server-side Gemini endpoints.
// Never store or inject GEMINI_API_KEY in the browser or Next.js route.
async function forward(request: Request) {
  const params = new URL(request.url).searchParams;
  const token = request.headers.get("authorization");
  if (!token || !/^Bearer [a-z0-9]{32,}$/i.test(token))
    return reject(401, "Token required.");

  const origin = apiOrigin();
  if (!origin) return reject(502, "Invalid service configuration.");

  if (request.method === "GET") {
    const mode = params.get("mode");
    const targetPath = mode === "usage" ? "/ai/usage" : "/ai/status";
    try {
      const response = await fetch(origin + targetPath, {
        method: "GET",
        redirect: "error",
        cache: "no-store",
        headers: { Authorization: token },
        signal: AbortSignal.timeout(15000),
      });
      const text = await response.text();
      let payload: unknown;
      try {
        payload = text ? JSON.parse(text) : {};
      } catch {
        payload = { detail: "Upstream error." };
      }
      return Response.json(payload, {
        status: response.status,
        headers: { "Cache-Control": "no-store" },
      });
    } catch {
      return reject(502, "AI service unavailable.");
    }
  }

  const id = params.get("id");
  const mode = params.get("mode");
  if (!id || !uuidPattern.test(id)) return reject(400, "Invalid scan.");
  if (mode !== "analyze" && mode !== "assistant" && mode !== "fixes")
    return reject(400, "Invalid AI mode.");
  if (
    request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !==
      "application/json" ||
    request.headers.has("content-encoding")
  )
    return reject(415, "Expected uncompressed JSON.");

  try {
    const body = await boundedBody(request);
    if (body === null) return reject(413, "Request too large.");
    const response = await fetch(`${origin}/scans/${id}/${mode}`, {
      method: "POST",
      redirect: "error",
      cache: "no-store",
      headers: { Authorization: token, "Content-Type": "application/json" },
      body: mode === "assistant" ? body || "{}" : "{}",
      signal: AbortSignal.timeout(90000),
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
    return reject(502, "AI service unavailable.");
  }
}

export { forward as GET, forward as POST };
