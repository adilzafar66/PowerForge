import { expect, it } from "vitest";
import { readExtractionValues } from "./extraction";

it("never rounds unsafe JSON integers in source or normalized values", async () => {
  const body = new Response('{"value":9007199254740993,"canonical_value":9007199254740993,"ordinary":10}');
  const result = await readExtractionValues(body) as { value: unknown; canonical_value: unknown; ordinary: number };
  expect(result.value).toBe(result.canonical_value);
  expect([BigInt("9007199254740993"), "Integer precision unavailable"]).toContain(result.value);
  expect(result.ordinary).toBe(10);
});
