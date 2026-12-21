import { describe, expect, it } from "vitest";
import type { OrderDetail } from "../types";
import { detailParts } from "./OrderDetailRow";

const blank: OrderDetail = {
  route: null,
  form: null,
  quantity: null,
  refills: null,
  days_supply: null,
  ndc: null,
  page: 1,
  source_text: "",
  from_line_below: [],
  line_below: null,
};

describe("order details on a medication", () => {
  it("lists only what the line says, in a fixed order", () => {
    expect(detailParts(blank)).toEqual([]);
    expect(detailParts({ ...blank, refills: "0", route: "by mouth", form: "tablet" })).toEqual([
      "Route: by mouth",
      "Form: tablet",
      "Refills: 0",
    ]);
  });

  it("says when a detail came from the line under the order", () => {
    const detail = { ...blank, refills: "3", from_line_below: ["refills"], line_below: "Refills: 3" };
    expect(detailParts(detail)).toEqual(["Refills: 3 (line below)"]);
  });
});
