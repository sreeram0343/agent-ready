import { build } from "esbuild";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile, readdir } from "node:fs/promises";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";

// A separate entry point keeps the operator code and API routes out of the artifact.
const revision = process.env.GITHUB_SHA || "local";
if (!/^(local|[0-9a-f]{40})$/.test(revision)) throw Error("Invalid revision");
const result = await build({
  entryPoints: ["showcase/main.tsx"],
  bundle: true,
  minify: true,
  write: false,
  metafile: true,
  platform: "browser",
  jsx: "automatic",
  target: "es2022",
  define: { "process.env.NODE_ENV": '"production"' },
});
const inputs = Object.keys(result.metafile.inputs);
if (
  inputs.some(
    (path) =>
      !path.startsWith("node_modules/") &&
      ![
        "showcase/main.tsx",
        "showcase/import.ts",
        "app/report.ts",
        "app/brand.tsx",
        "app/dashboard.tsx",
        "app/demo.json",
      ].includes(path),
  )
)
  throw Error("Unexpected public dependency");

const style = await postcss([tailwind({ optimize: true })]).process(
  await readFile("app/globals.css", "utf8"),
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
if (
  (await readdir(dir)).some(
    (name) => !["index.html", "report.js", "report.css"].includes(name),
  )
)
  throw Error("Unexpected file in web/dist");
const script = result.outputFiles[0].contents;
const hash = (bytes) =>
  "sha384-" + createHash("sha384").update(bytes).digest("base64");
const js = hash(script),
  css = hash(stylesheet);
await writeFile(dir + "/report.js", script);
await writeFile(dir + "/report.css", stylesheet);
await writeFile(
  dir + "/index.html",
  `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src '${js}'; style-src 'self' 'unsafe-inline'; font-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="revision" content="${revision}">
<meta name="description" content="Compare AgentReady scans and inspect evidence behind each website readiness score. Open reports locally in your browser.">
<title>AgentReady · Website readiness reports</title>
<link rel="stylesheet" href="./report.css?v=${revision}" integrity="${css}">
<script defer src="./report.js?v=${revision}" integrity="${js}"></script>
</head><body><div id="app"></div><noscript>Enable JavaScript to view the interactive report.</noscript></body></html>`,
);
