import { describe, expect, it } from "vitest";
import { fieldLabel, formatCost, formatINR, formatPct } from "./format";

describe("format", () => {
  it("groups rupees the Indian way", () => {
    expect(formatINR("123456")).toBe("₹1,23,456");
    expect(formatINR(null)).toBe("—");
    expect(formatINR("abc")).toBe("—");
  });
  it("keeps paise for small costs", () => {
    expect(formatCost("0.047")).toBe("₹0.05");
  });
  it("formats ratios as percentages", () => {
    expect(formatPct(0.456, 1)).toBe("45.6%");
    expect(formatPct(null)).toBe("—");
  });
  it("turns field paths into readable labels", () => {
    expect(fieldLabel("bill.line_items[2].amount")).toBe("Bill › line items 3 › amount");
  });
});
