// The operator supplies a bearer token. Never inject server credentials into the app.
async function forward(request: Request) {
  const base = process.env.API_BASE_URL || "http://127.0.0.1:8000";
  const id = new URL(request.url).searchParams.get("id");
  if (id !== null && !/^[a-f0-9-]{36}$/i.test(id)) {
    return Response.json({ detail: "Invalid scan." }, { status: 400 });
  }
  const post = request.method === "POST";
  const path = id ? "/scans/" + id : post ? "/scans" : "/scans?limit=100";
  const token = request.headers.get("authorization");
  if (!token)
    return Response.json({ detail: "Token required." }, { status: 401 });
  try {
    const response = await fetch(base + path, {
      method: request.method,
      redirect: "error",
      cache: "no-store",
      headers: { Authorization: token, "Content-Type": "application/json" },
      body: post ? await request.text() : undefined,
      signal: AbortSignal.timeout(100000),
    });
    return Response.json(await response.json(), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return Response.json(
      { detail: "Scan service unavailable." },
      { status: 502 },
    );
  }
}

export { forward as GET, forward as POST };
