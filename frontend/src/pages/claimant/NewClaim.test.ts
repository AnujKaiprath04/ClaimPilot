import { describe, expect, it } from "vitest";
import { validateDraft } from "./NewClaim";

const file = (name: string, size = 1000) => new File([new Uint8Array(size)], name);

describe("validateDraft", () => {
  it("accepts a complete draft", () => {
    expect(validateDraft({ policyNumber: "P", memberId: "M", files: [file("bill.pdf")] })).toEqual({});
  });
  it("explains what is missing", () => {
    const e = validateDraft({ policyNumber: "", memberId: " ", files: [] });
    expect(Object.keys(e).sort()).toEqual(["files", "memberId", "policyNumber"]);
  });
  it("rejects other file types", () => {
    expect(validateDraft({ policyNumber: "P", memberId: "M", files: [file("notes.docx")] }).files).toMatch(/notes.docx/);
  });
});
