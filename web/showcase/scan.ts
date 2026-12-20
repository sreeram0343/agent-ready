import type { Scan } from "../app/report";

const stages: Record<string, string> = {
  checking_policy: "Checking robots.txt",
  policy_checked: "Fetching public HTML",
  downloaded: "Reading page structure",
  parsed: "Page parsed",
  classified: "Website classified",
  task_checked: "Retrieval task checked",
  verified: "Evidence verified",
  scoring: "Calculating readiness",
};

export class ScanError extends Error {}

export async function readScan(
  response: Response,
  progress: (message: string) => void,
): Promise<Scan> {
  if (response.status === 429)
    throw new ScanError("Scan limit reached. Please try again in a minute.");
  if (response.status === 422 || response.status === 400)
    throw new ScanError(
      "Enter a public website without credentials, query parameters or custom ports.",
    );
  if (!response.ok || !response.body)
    throw new ScanError("The scanner is unavailable. Please try again.");
  // Network chunks can split a Unicode character or contain several JSON events.
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const timeline: string[] = [];
  let pending = "",
    count = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      const lines = pending.split("\n");
      pending = lines.pop()!;
      for (const line of lines) {
        const event = JSON.parse(line);
        if (event.stage === "error") {
          if (event.scan?.report?.evaluation && URL.canParse(event.scan.target))
            return { ...event.scan, notice: event.message, timeline };
          throw new ScanError(event.message);
        }
        if (
          event.stage === "complete" &&
          event.scan?.report?.pages?.length &&
          URL.canParse(event.scan.target)
        )
          return event.scan.report.evaluation
            ? { ...event.scan, timeline }
            : event.scan;
        if (event.stage === "parsed") count++;
        if (Object.hasOwn(stages, event.stage)) {
          if (!["parsed", "downloaded"].includes(event.stage) || count <= 1)
            timeline.push(stages[event.stage]);
          progress(
            stages[event.stage] +
              (count ? " · " + count + (count === 1 ? " page" : " pages") : ""),
          );
        }
      }
    }
    throw new ScanError("The scan ended early. Please try again.");
  } finally {
    await reader.cancel().catch(() => {});
  }
}
