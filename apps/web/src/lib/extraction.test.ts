import { afterEach, expect, it, vi } from "vitest";
import { getGroupCandidates } from "./extraction";

afterEach(() => vi.unstubAllGlobals());

it("reads integer proposals beyond Number precision without changing other primitives", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(
    '{"items":[{"value":9007199254740993},{"value":7},' +
    '{"value":false},{"value":"015.750"},{"value":null}]}',
  )));
  const candidates = await getGroupCandidates(
    { projectId: "project", revisionId: "revision", documentId: "document" },
    "run", "group", {}, null,
  );
  expect(candidates.items).toEqual([
    { value: BigInt("9007199254740993") }, { value: 7 },
    { value: false }, { value: "015.750" }, { value: null },
  ]);
});
