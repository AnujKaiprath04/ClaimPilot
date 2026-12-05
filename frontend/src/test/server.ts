import { vi } from "vitest";

type Handler = (req: Request) => Response | Promise<Response>;

/** A tiny fake API: route "METHOD /path" to a handler; records every request. */
export function fakeFetch(routes: Record<string, Handler>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(new URL(String(input), "http://test"), init);
    const url = new URL(req.url);
    const text = req.method === "GET" ? "" : await req.clone().text();
    calls.push({ method: req.method, path: url.pathname, body: text ? safeJson(text) : null });
    const handler = routes[`${req.method} ${url.pathname}`];
    if (!handler) return json({ detail: "not found" }, 404);
    return handler(req);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}
