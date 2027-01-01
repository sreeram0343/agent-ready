import { build } from "esbuild";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile, readdir } from "node:fs/promises";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";

// A separate entry point keeps the operator code and API routes out of the artifact.
const revision =
  process.env.GITHUB_SHA || process.env.VERCEL_GIT_COMMIT_SHA || "local";
if (!/^(local|[0-9a-f]{40})$/.test(revision)) throw Error("Invalid revision");
const origin =
  process.env.PUBLIC_SCAN_ORIGIN ??
  "https://agentready-scanner-ot4y.onrender.com";
if (
  new URL(origin).origin !== origin ||
  !/^https:\/\/[a-z0-9.-]+$/.test(origin)
)
  throw Error("Expected an HTTPS scanner origin");
const siteKey = process.env.PUBLIC_TURNSTILE_SITE_KEY || "";
if (siteKey && !/^[A-Za-z0-9_-]{3,100}$/.test(siteKey))
  throw Error("Invalid public site key");
const result = await build({
  entryPoints: ["showcase/main.tsx"],
  bundle: true,
  minify: true,
  write: false,
  metafile: true,
  platform: "browser",
  jsx: "automatic",
  target: "es2022",
  define: {
    __SCAN_ORIGIN__: JSON.stringify(origin),
    __VERIFY__: JSON.stringify(Boolean(siteKey)),
    "process.env.NODE_ENV": '"production"',
  },
});
const inputs = Object.keys(result.metafile.inputs);
if (
  inputs.some(
    (path) =>
      !path.startsWith("node_modules/") &&
      ![
        "showcase/main.tsx",
        "showcase/import.ts",
        "showcase/scan.ts",
        "showcase/orbit.tsx",
        "showcase/public_ai.tsx",
        "app/report.ts",
        "app/brand.tsx",
        "app/dashboard.tsx",
        "app/evidence.tsx",
        "app/exports.tsx",
        "app/download.ts",
        "app/demo.json",
      ].includes(path),
  )
)
  throw Error("Unexpected public dependency");

const style = await postcss([tailwind({ optimize: true })]).process(
  (await readFile("app/globals.css", "utf8")) +
    (await readFile("showcase/site.css", "utf8")),
  { from: "app/globals.css" },
);
const font = await readFile(
  "node_modules/@fontsource-variable/geist/files/geist-latin-wght-normal.woff2",
);
const stylesheet =
  `@font-face{font-family:"Geist Variable";font-weight:100 900;font-display:swap;src:url(data:font/woff2;base64,${font.toString("base64")}) format("woff2")}` +
  style.css;
const dir = "dist";
await mkdir(dir, { recursive: true });
const allowedDist = [
  "index.html",
  "report.js",
  "report.css",
  "robots.txt",
  "sitemap.xml",
  "llms.txt",
  "favicon.svg",
  "verify.html",
];
if ((await readdir(dir)).some((name) => !allowedDist.includes(name)))
  throw Error("Unexpected file in web/dist");
const script = result.outputFiles[0].contents;
const hash = (bytes) =>
  "sha384-" + createHash("sha384").update(bytes).digest("base64");
// Isolate the third-party widget from report data and the viewer CSP.
// A disabled build replaces any earlier verification page.
const relay = `window.done = token => {
  const id = location.hash.slice(1);
  if (!/^[0-9a-f-]{36}$/.test(id)) return;
  const channel = new BroadcastChannel(id);
  channel.postMessage(token);
  channel.close();
  window.close();
};`;
await writeFile(dir + "/verify.html", siteKey ? `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src '${hash(relay)}' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; base-uri 'none'; form-action 'none'">
<title>Verify your scan | AgentReady</title></head>
<body><main><h1>Verify your scan</h1>
<p>This window closes after verification.</p>
<div class="cf-turnstile" data-sitekey="${siteKey}" data-action="agentready_scan" data-callback="done"></div>
<script>${relay}</script>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" defer></script>
</main></body></html>` : "<!doctype html><title>Verification disabled</title>");
const js = hash(script),
  css = hash(stylesheet);
const publicSite = "https://agentready-sreeram.vercel.app/";
const application = JSON.stringify({
  "@context": "https://schema.org",
  "@type": "WebApplication",
  name: "AgentReady",
  url: publicSite,
  applicationCategory: "DeveloperApplication",
  operatingSystem: "Any",
  description: "Check public pages for discoverability and semantic HTML.",
});
await writeFile(dir + "/report.js", script);
await writeFile(dir + "/report.css", stylesheet);
await writeFile(
  dir + "/robots.txt",
  `User-agent: *\nAllow: /\nSitemap: ${publicSite}sitemap.xml\n`,
);
await writeFile(
  dir + "/sitemap.xml",
  `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  <url><loc>${publicSite}</loc></url>\n</urlset>\n`,
);
await writeFile(
  dir + "/llms.txt",
  `# AgentReady\n\n> Evidence-based evaluation of how AI agents discover, understand, and navigate websites.\n\n- [Live Scanner](${publicSite})\n- [Source Code & Docs](https://github.com/sreeram0343/agent-ready)\n`,
);
await writeFile(
  dir + "/favicon.svg",
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#111"/><circle cx="16" cy="16" r="8" fill="none" stroke="#fff" stroke-width="2.5"/></svg>\n`,
);
await writeFile(
  dir + "/index.html",
  `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src '${js}'; style-src 'self' 'unsafe-inline'; font-src data:; img-src 'self' data:; connect-src ${origin}; base-uri 'none'; form-action 'none'; object-src 'none'">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#111111">
<meta name="revision" content="${revision}">
<meta name="description" content="Find out how AI agents discover and understand your website. Analyze public pages and get prioritized fixes.">
<meta property="og:type" content="website">
<meta property="og:site_name" content="AgentReady">
<meta property="og:title" content="AgentReady · AI website readiness">
<meta property="og:description" content="Evaluate how AI agents discover, understand, and navigate your website with verifiable evidence.">
<meta property="og:url" content="${publicSite}">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="AgentReady · AI website readiness">
<meta name="twitter:description" content="Evaluate how AI agents discover, understand, and navigate your website with verifiable evidence.">
<link rel="icon" type="image/svg+xml" href="./favicon.svg">
<link rel="canonical" href="${publicSite}">
<title>AgentReady · AI website readiness</title>
<link rel="stylesheet" href="./report.css?v=${revision}" integrity="${css}">
<script type="application/ld+json">${application}</script>
<script defer src="./report.js?v=${revision}" integrity="${js}"></script>
</head><body><div id="app">
<main class="frame py-9">
<h1>Is your website ready for AI?</h1>
<p class="my-4">AgentReady checks public pages for discoverability and semantic HTML. Review evidence and prioritize fixes for your site.</p>
<noscript>Enable JavaScript to scan or open a report.</noscript>
<a class="underline" href="https://github.com/sreeram0343/agent-ready#website-discovery">Analyze a website with the AgentReady CLI</a>
</main>
</div></body></html>`,
);
