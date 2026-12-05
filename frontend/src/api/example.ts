/** Compile-time check that the generated types line up with how the app will call the API. */
import { createApi, type ReviewRequest } from "./client";

export async function example(): Promise<void> {
  let token: string | null = null;
  const api = createApi({ baseUrl: "http://localhost:8000", getToken: () => token });

  const login = await api.client.POST("/api/auth/login", {
    body: { email: "reviewer@claimpilot.local", password: "claimpilot-dev" },
  });
  if (!login.data) throw new Error("login failed");
  token = login.data.access_token;

  const queue = await api.client.GET("/api/review-queue");
  const first = queue.data?.[0];
  if (!first) return;

  const detail = await api.client.GET("/api/claims/{claim_number}", {
    params: { path: { claim_number: first.claim_number } },
  });
  const reasons: string[] = detail.data?.decision?.route_reasons ?? [];
  console.info(first.claim_number, reasons.join("; "));

  const review: ReviewRequest = { action: "accept", note: "" };
  await api.client.POST("/api/claims/{claim_number}/review", {
    params: { path: { claim_number: first.claim_number } },
    body: review,
  });

  await api.streamClaimEvents(first.claim_number, (e) => console.info(e.kind, e.step?.node));
}
