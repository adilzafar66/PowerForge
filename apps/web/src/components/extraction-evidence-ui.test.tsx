import { describe, expect, it } from "vitest";

import { attributeSummaryValue } from "./extraction-evidence-ui";

describe("attribute summary precision", () => {
  it("uses the original printing for a unit conversion and leaves full values intact", () => {
    const attribute = {
      origin: "EXTRACTED",
      source: { kind: "LITERAL", expression: "3Hp" },
      proposal: { value: "3", unit: "hp" },
      canonical_value: { value_type: "NUMBER", value: "2.23709961474681066", unit: "kW" },
    } as const;
    expect(attributeSummaryValue(attribute)).toBe("3Hp");
    expect(attribute.canonical_value.value).toBe("2.23709961474681066");
    expect(attribute.proposal.value).toBe("3");
  });

  it("preserves significant source zeros, paired printings and bounds", () => {
    const attribute = {
      origin: "EXTRACTED",
      proposal: { value: "0.11", unit: "p.u." },
      canonical_value: { value_type: "NUMBER", value: "0.11", unit: "p.u." },
    } as const;
    expect(attributeSummaryValue({
      ...attribute, source: { kind: "LITERAL", expression: "0.110 p.u." },
    })).toBe("0.110 p.u.");
    expect(attributeSummaryValue({
      ...attribute, source: { kind: "LITERAL", expression: "≤ 10 A / 0.01 kA" },
      canonical_value: null, proposal: null,
    })).toBe("≤ 10 A / 0.01 kA");
  });

  it("presents a derived value at its recorded precision without a rounding rule", () => {
    expect(attributeSummaryValue({
      origin: "CALCULATED", source: null,
      proposal: { value: "1800", unit: "rpm" },
      canonical_value: { value_type: "NUMBER", value: "1800", unit: "rpm" },
    })).toBe("1800 rpm");
  });
});
