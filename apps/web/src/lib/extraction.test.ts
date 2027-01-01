import { expect, it } from "vitest";
import { readExtractionValues, runState, type DocumentRunSummary } from "./extraction";

it("never rounds unsafe JSON integers in source or normalized values", async () => {
  const body = new Response('{"value":9007199254740993,"canonical_value":9007199254740993,"ordinary":10}');
  const result = await readExtractionValues(body) as { value: unknown; canonical_value: unknown; ordinary: number };
  expect(result.value).toBe(result.canonical_value);
  expect([BigInt("9007199254740993"), "Integer precision unavailable"]).toContain(result.value);
  expect(result.ordinary).toBe(10);
});

const outcomes = [
  ["COMPLETED", "Completed"],
  ["COMPLETED_WITH_WARNINGS", "Completed with warnings"],
  ["PARTIALLY_COMPLETED", "Partially completed"],
  ["FAILED", "Failed"],
  ["BLOCKED", "Blocked"],
  ["CANCELLED", "Cancelled"],
] as const;

it.each(outcomes)("presents %s as %s even when the stored run status differs", (outcome, label) => {
  const summary: DocumentRunSummary = {
    outcome, recognition_status: null, eligible_equipment: 0, review_equipment: 2,
    excluded_equipment: 0, unresolved_notes: 1, extraction_requests: 0, completed_requests: 0,
    failed_requests: 0, held_requests: 0, operational_holds: 0, partial_admission: false,
    rejected_assertions: 0, issues: [],
  };
  expect(runState({ status: "COMPLETED", document_summary: summary }).label).toBe(label);
});
