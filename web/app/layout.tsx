import "@fontsource-variable/geist/index.css";
import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "AgentReady · AI website readiness",
  description:
    "Evaluate how AI agents discover, understand, and navigate your website with verifiable evidence.",
  openGraph: {
    title: "AgentReady · AI website readiness",
    description:
      "Evaluate how AI agents discover, understand, and navigate your website with verifiable evidence.",
    type: "website",
  },
  twitter: {
    card: "summary",
    title: "AgentReady · AI website readiness",
    description:
      "Evaluate how AI agents discover, understand, and navigate your website with verifiable evidence.",
  },
};

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
