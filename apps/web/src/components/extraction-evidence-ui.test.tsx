import { describe, expect, it } from "vitest";

import { attributeBrowserName, attributeSummaryValue } from "./extraction-evidence-ui";

describe("attribute summary precision", () => {
  it("prefers the normalized value and unit after conversion without rounding", () => {
    const attribute = {
      source: { kind: "LITERAL", expression: "3Hp" },
      proposal: { value: "3", unit: "hp" },
      canonical_value: { value_type: "NUMBER", value: "2.23709961474681066", unit: "kW" },
    } as const;
    expect(attributeSummaryValue(attribute)).toBe("2.23709961474681066 kW");
    expect(attribute.canonical_value.value).toBe("2.23709961474681066");
    expect(attribute.proposal.value).toBe("3");
  });

  it("uses recorded precision and falls back to unresolved proposals or source text", () => {
    const attribute = {
      proposal: { value: "0.11", unit: "p.u." },
      canonical_value: { value_type: "NUMBER", value: "0.11", unit: "p.u." },
    } as const;
    expect(attributeSummaryValue({
      ...attribute, source: { kind: "LITERAL", expression: "0.110 p.u." },
    })).toBe("0.11 p.u.");
    expect(attributeSummaryValue({
      ...attribute, canonical_value: null, source: { kind: "LITERAL", expression: "0.110 p.u." },
    })).toBe("0.11 p.u.");
    expect(attributeSummaryValue({
      ...attribute, source: { kind: "LITERAL", expression: "≤ 10 A / 0.01 kA" },
      canonical_value: null, proposal: null,
    })).toBe("≤ 10 A / 0.01 kA");
  });

  it("presents a derived value at its recorded precision without a rounding rule", () => {
    expect(attributeSummaryValue({
      source: null,
      proposal: { value: "1800", unit: "rpm" },
      canonical_value: { value_type: "NUMBER", value: "1800", unit: "rpm" },
    })).toBe("1800 rpm");
  });
});

describe("attribute browser names", () => {
  const normalized = (unit: string | null) => ({
    canonical_value: { value: "600", unit }, proposal: { value: "0.6", unit: "kV" }, normalization: "NORMALIZED" as const,
  });
  const voltage = { canonical_unit: "kV", supported_input_units: ["V", "kV"] };

  it.each([
    ["Rated Speed (rpm)", "rpm", "rpm", "Rated Speed"],
    ["Alternator Base Power (kVA)", "kVA", "kVA", "Alternator Base Power"],
    ["Rated Voltage (kV)", "V", "kV", "Rated Voltage"],
    ["Rated Voltage (Line-to-line) (kV)", "V", "kV", "Rated Voltage (Line-to-line)"],
  ])("removes only the redundant unit from %s when showing %s", (name, unit, canonical, expected) => {
    expect(attributeBrowserName(name, [normalized(unit)], {
      canonical_unit: canonical, supported_input_units: [unit],
    })).toBe(expected);
  });

  it("keeps meaningful parentheses and preserves units when compatibility is unknown", () => {
    const name = "Rated Voltage (kV)";
    expect(attributeBrowserName("Rated Voltage (Line-to-line)", [normalized("V")], voltage)).toBe("Rated Voltage (Line-to-line)");
    expect(attributeBrowserName(name, [normalized(null)], voltage)).toBe(name);
    expect(attributeBrowserName(name, [normalized("mV")], voltage)).toBe(name);
    expect(attributeBrowserName(name, [normalized("V")])).toBe(name);
    expect(attributeBrowserName(name, [{ ...normalized("V"), canonical_value: null, normalization: "UNRESOLVED" }], voltage)).toBe(name);
  });

  it("requires every value in a group to show a compatible unit", () => {
    const name = "Rated Voltage (kV)";
    expect(attributeBrowserName(name, [normalized("kV"), normalized("V")], voltage)).toBe("Rated Voltage");
    expect(attributeBrowserName(name, [normalized("kV"), normalized(null)], voltage)).toBe(name);
  });
});
