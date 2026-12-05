/**
 * Typed ClaimPilot API client.
 *
 * `schema.d.ts` is generated from the API's OpenAPI document (`make client`),
 * so a renamed field or a changed type in the backend becomes a TypeScript
 * error here instead of a runtime bug in the browser.
 */
import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type ClaimEvent = Schemas["ClaimEvent"];
export type ClaimDetail = Schemas["ClaimDetail"];
export type ClaimantClaim = Schemas["ClaimantClaim"];
export type QueueItem = Schemas["QueueItem"];
export type ReviewRequest = Schemas["ReviewRequest"];

export interface ApiOptions {
  baseUrl?: string;
  /** Returns the current login token, or null when signed out. */
  getToken: () => string | null;
}

export function createApi({ baseUrl = "", getToken }: ApiOptions) {
  const auth: Middleware = {
    onRequest({ request }) {
      const token = getToken();
      if (token) request.headers.set("Authorization", `Bearer ${token}`);
      return request;
    },
  };
  const client = createClient<paths>({ baseUrl });
  client.use(auth);
  return { client, streamClaimEvents: (claimNumber: string, onEvent: (e: ClaimEvent) => void,
                                       signal?: AbortSignal) =>
    streamClaimEvents(baseUrl, getToken, claimNumber, onEvent, signal) };
}

/**
 * Follow a claim's progress (server-sent events). Uses fetch rather than
 * EventSource so the login token travels in a header, never in the URL.
 * Resolves after the final event (decided, waiting for review, or failed).
 */
export async function streamClaimEvents(
  baseUrl: string,
  getToken: () => string | null,
  claimNumber: string,
  onEvent: (event: ClaimEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const token = getToken();
  const response = await fetch(
    `${baseUrl}/api/claims/${encodeURIComponent(claimNumber)}/events`,
    {
      headers: { Accept: "text/event-stream", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal,
    },
  );
  if (!response.ok || !response.body) {
    throw new Error(`event stream failed: HTTP ${response.status}`);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const data = block
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (!data) continue; // keep-alive comment
      const event = JSON.parse(data) as ClaimEvent;
      onEvent(event);
      if (event.final) return;
    }
  }
}
