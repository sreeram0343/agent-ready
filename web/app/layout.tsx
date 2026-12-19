import "@fontsource-variable/geist/index.css";
import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "AgentReady · Scan reports",
  description:
    "Compare website readiness and inspect evidence behind each score.",
};

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
