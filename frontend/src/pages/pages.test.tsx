import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { detail, queueItem, reviewer } from "../test/fixtures";
import { renderApp } from "../test/render";
import { fakeFetch, json } from "../test/server";

beforeEach(() => {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:preview", revokeObjectURL: () => {} }));
});
afterEach(() => vi.unstubAllGlobals());

describe("app", () => {
  it("signs a reviewer in and lands on the review queue", async () => {
    const api = fakeFetch({
      "POST /api/auth/login": () => json({ access_token: "t", expires_at: "2026-12-06T00:00:00Z", token_type: "bearer", user: reviewer }),
      "GET /api/review-queue": () => json([queueItem]),
    });
    renderApp(<App />, { route: "/login" });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: reviewer.email } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Review queue" })).toBeTruthy();
    expect(await screen.findByText(queueItem.claim_number)).toBeTruthy();
    expect(screen.getByText("Confidence 72% is below 85%")).toBeTruthy();
    expect(api.calls[0]?.body).toEqual({ email: reviewer.email, password: "pw" });
  });

  it("keeps a claimant out of staff pages", async () => {
    fakeFetch({ "GET /api/my/claims": () => json([]) });
    renderApp(<App />, { route: "/review", user: { ...reviewer, role: "claimant" } });
    expect(await screen.findByRole("heading", { name: "My claims" })).toBeTruthy();
  });

  it("shows the workbench and blocks an incomplete override before it reaches the API", async () => {
    const api = fakeFetch({
      [`GET /api/claims/${detail.claim_number}`]: () => json(detail),
      [`GET /api/claims/${detail.claim_number}/documents/d-1/preview`]: () => new Response("png", { headers: { "Content-Type": "image/png" } }),
      [`POST /api/claims/${detail.claim_number}/review`]: () =>
        json({ ...detail, status: "partially_approved", awaiting_review: false, final_decision: "partial", final_payable_amount: "41500.00" }),
    });
    renderApp(<App />, { route: `/claims/${detail.claim_number}`, user: reviewer });

    expect(await screen.findByText("Co-payment")).toBeTruthy();
    expect(screen.getByText("Bill is 1.4× typical")).toBeTruthy();
    // The low-confidence field is drawn as a box on the page preview.
    const box = await screen.findByRole("button", { name: "Bill › total: 52000" });
    expect(box.style.left).toBe("10%");
    expect(box.className).toContain("low");

    fireEvent.click(screen.getByRole("radio", { name: "Override" }));
    fireEvent.click(screen.getByRole("button", { name: "Override" }));
    expect(await screen.findByText(/Explain the override/)).toBeTruthy();
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.click(screen.getByRole("radio", { name: "Accept AI decision" }));
    fireEvent.click(screen.getByRole("button", { name: "Accept AI decision" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/partially approved, paying ₹41,500/));
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({ action: "accept", note: "" });
  });
});
