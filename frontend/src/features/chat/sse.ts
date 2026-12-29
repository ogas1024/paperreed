import type { components } from "@/shared/api/generated/schema";

export type TurnEvent = components["schemas"]["TurnEvent"];

export interface CitationSegment {
  kind: "text" | "citation";
  text: string;
  refNumber?: number;
}

/** Split markdown/plain text into text and inline `[n]` citation tokens (ignoring markdown links `[n](...)`). */
export function parseCitationSegments(content: string): CitationSegment[] {
  const segments: CitationSegment[] = [];
  const regex = /\[(\d+)\](?!\()/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null = regex.exec(content);
  while (match !== null) {
    if (match.index > lastIdx) {
      segments.push({ kind: "text", text: content.slice(lastIdx, match.index) });
    }
    const refNumber = Number(match[1]);
    segments.push({ kind: "citation", text: match[0], refNumber });
    lastIdx = match.index + match[0].length;
    match = regex.exec(content);
  }
  if (lastIdx < content.length) {
    segments.push({ kind: "text", text: content.slice(lastIdx) });
  }
  return segments;
}

/** Parse complete SSE frames from a buffer and return { events, remainder }. */
export function parseSseFrames(buffer: string): { events: TurnEvent[]; remainder: string } {
  const normalized = buffer.replace(/\r\n/g, "\n");
  const parts = normalized.split("\n\n");
  const remainder = parts.pop() ?? "";
  const events: TurnEvent[] = [];

  for (const frame of parts) {
    const lines = frame.split("\n");
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) continue;
    const rawJson = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawJson) as TurnEvent;
      if (parsed && typeof parsed === "object" && "type" in parsed) {
        events.push(parsed);
      }
    } catch {
      // Ignore malformed SSE frames
    }
  }

  return { events, remainder };
}

export async function consumeTurnEventStream(
  turnId: string,
  options: {
    lastEventId?: number;
    signal?: AbortSignal;
    onEvent: (ev: TurnEvent) => void;
  },
): Promise<void> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (options.lastEventId !== undefined) {
    headers["Last-Event-ID"] = String(options.lastEventId);
  }

  const resp = await fetch(`/api/v1/turns/${turnId}/events`, {
    method: "GET",
    credentials: "include",
    headers,
    signal: options.signal,
  });
  if (!resp.ok || !resp.body) {
    throw new Error(`SSE stream failed with HTTP ${resp.status}`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, remainder } = parseSseFrames(buffer);
    buffer = remainder;
    for (const ev of events) {
      options.onEvent(ev);
    }
  }
  if (buffer.trim()) {
    const { events } = parseSseFrames(`${buffer}\n\n`);
    for (const ev of events) {
      options.onEvent(ev);
    }
  }
}
