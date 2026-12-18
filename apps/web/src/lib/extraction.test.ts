import { afterEach, expect, it, vi } from "vitest";
import { getAttributeGroups, getGroupCandidates, getReviewIssues, getReviewObservations } from "./extraction";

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

it("scopes Direct groups and observations to the run and forwards exact filters and cursors", async () => {
  const fetcher = vi.fn<(url: string) => Promise<Response>>(async () =>
    new Response('{"items":[{"canonical_value":{"value":9007199254740993}}]}'));
  vi.stubGlobal("fetch", fetcher);
  const scope = { projectId: "p", revisionId: "r", documentId: "d" };
  const filters = { search: "600 V", page_id: "page", owner_mode: "INDIVIDUAL" };
  const groups = await getAttributeGroups(scope, "run", filters, "snapshot");
  const observations = await getReviewObservations(scope, "run", "attribute-groups", "group", filters, "observations");
  await getReviewIssues(scope, "run", "issue-snapshot");
  const [group, observation, issues] = fetcher.mock.calls.map(([url]) => new URL(url));
  expect(group.pathname).toBe("/api/projects/p/revisions/r/documents/d/extraction/runs/run/attribute-groups");
  expect(observation.pathname).toBe(group.pathname + "/group/observations");
  expect([...observation.searchParams]).toEqual([
    ["search", "600 V"], ["page_id", "page"], ["owner_mode", "INDIVIDUAL"], ["cursor", "observations"],
  ]);
  expect([...issues.searchParams]).toEqual([["cursor", "issue-snapshot"]]);
  expect(groups.items[0].canonical_value?.value).toBe(BigInt("9007199254740993"));
  expect(observations.items[0].canonical_value?.value).toBe(BigInt("9007199254740993"));
});
