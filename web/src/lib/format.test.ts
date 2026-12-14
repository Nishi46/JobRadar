import { describe, expect, it } from "vitest";

import { formatSalary } from "./format";

describe("formatSalary", () => {
  it("shows annual ranges compactly with the pay type and location", () => {
    expect(
      formatSalary({ location: "", min: 182500, max: 220000, currency: "USD", payType: "ote" }),
    ).toBe("$182.5K–$220K OTE");
  });

  it("shows hourly pay in full and a single figure when min equals max", () => {
    expect(
      formatSalary({
        location: "Remote - US",
        min: 75,
        max: 75,
        currency: "USD",
        payType: "hourly",
      }),
    ).toBe("$75 / hour · Remote - US");
  });

  it("falls back to the code for a currency Intl doesn't know", () => {
    expect(
      formatSalary({ location: "", min: 100, max: 200, currency: "ZZ1", payType: "hourly" }),
    ).toBe("ZZ1 100–ZZ1 200 / hour");
  });
});
