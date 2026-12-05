import { afterEach, describe, expect, it, vi } from "vitest";
import { streamClaimEvents, type ClaimEvent } from "./client";

function sse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
  return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("streamClaimEvents", () => {
  it("parses events split across chunks, skips keep-alives and stops at the final event", async () => {
    const step = { kind: "step", claim_number: "CP-1", status: "processing", final: false };
    const last = { kind: "status", claim_number: "CP-1", status: "in_review", final: true };
    const fetchMock = vi.fn(async () =>
      sse([`: ping\n\n`, `data: ${JSON.stringify(step).slice(0, 10)}`, `${JSON.stringify(step).slice(10)}\n\n`,
           `data: ${JSON.stringify(last)}\n\n`, `data: {"never":"read"}\n\n`]),
    );
    vi.stubGlobal("fetch", fetchMock);
    const seen: ClaimEvent[] = [];
    await streamClaimEvents("http://test", () => "tok", "CP-1", (e) => seen.push(e));
    expect(seen.map((e) => e.status)).toEqual(["processing", "in_review"]);
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("throws on an HTTP error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("no", { status: 404 })));
    await expect(streamClaimEvents("http://test", () => null, "CP-X", () => {})).rejects.toThrow("HTTP 404");
  });
});
