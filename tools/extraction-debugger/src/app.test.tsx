// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./main";
import { AssertionFields, JsonTree, parseInspectorJson } from "./inspector";
import type { Attempt, Detail } from "./api";

const id = "10000000-0000-4000-8000-000000000001";
const attempt: Attempt = {
  attempt_id: id, run_id: "20000000-0000-4000-8000-000000000001", document: "Siemens fixture.pdf", page: null, pages: [1],
  attempt_number: 1, status: "COMPLETED", provider: "openai", model: "test", validation: "partial",
  received: 3, accepted: 2, quarantined: 1, output_bytes: 120, output_sha256: "digest",
  finished_at: "2026-01-01T10:00:00Z", expires_at: "2099-01-01T10:00:00Z",
  retained: true, duration_ms: 78600, input_tokens: 100, cached_input_tokens: null,
  output_tokens: 50, cost: null, pricing_basis: null, published: 2, error_code: null,
};
const detail: Detail = {
  attempt, request_sha256: "request", result_sha256: "result",
  schema_version: "test", prompt_version: "test", fatal: [], validated: null,
  rejections: [{ collection: "assertions", index: 24,
    issues: [{ category: "FIELD_CONSTRAINT", error_type: "string_too_short", path: ["assertions", 24, "proposal"] }] }],
};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function serve(record = detail, raw = '{"assertions":[{"expression":"<img src=x onerror=alert(1)> Ω"}]}', error?: string) {
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith("/original")) return error ? Response.json({ detail: error }, { status: 409 }) : new Response(raw);
    if (url.startsWith("/api/attempts?")) return Response.json({ items: [record.attempt], next_cursor: null });
    return Response.json(record);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

it("shows when historical model information is unavailable", async () => {
  serve({ ...detail, attempt: { ...attempt, model: null } });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture.*Model unavailable/ }));
  const model = await screen.findByText("Provider and model");
  expect(model.parentElement?.textContent).toContain("openai · Model unavailable");
});

it("navigates to the original index and reveals raw only on request", async () => {
  const fetch = serve();
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  expect(await screen.findByText("assertions[24].proposal")).toBeTruthy();
  expect(fetch.mock.calls.some(([url]) => url.endsWith("/original"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Reveal original response" }));
  await screen.findByRole("button", { name: "Original response verified" });
  for (const label of ["assertions", "0"]) {
    const node = screen.getByText(label, { selector: "code" }).closest("details")!;
    node.open = true;
    fireEvent(node, new Event("toggle", { bubbles: false }));
  }
  expect(screen.getByText(/<img src=x onerror=alert/)).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
  fireEvent.change(screen.getByLabelText("Admission"), { target: { value: "partial" } });
  expect(fetch.mock.calls.some(([url]) => url.includes("validation=partial"))).toBe(true);
});

it("denies reveal for expired output and reports missing objects separately", async () => {
  const expired = { ...detail, attempt: { ...attempt, retained: false } };
  serve(expired);
  const first = render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  expect((await screen.findByRole("button", { name: "Reveal original response" }) as HTMLButtonElement).disabled).toBe(true);
  first.unmount();
  serve(detail, "", "object_missing");
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Reveal original response" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "The original audit object is unexpectedly missing.");
});

it("renders malformed JSON as literal original text", async () => {
  serve({ ...detail, attempt: { ...attempt, validation: "fatal" } }, "{unfinished Ω");
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Reveal original response" }));
  await screen.findByRole("button", { name: "Original response verified" });
  expect(screen.getByText("{unfinished Ω")).toBeTruthy();
});

it("expands JSON without rendering source content as HTML", () => {
  const view = render(<JsonTree value={{ nested: { name: "<script>test</script>", long: "Ω".repeat(500) } }} />);
  const node = within(view.container).getByText("nested").closest("details")!;
  expect(node.open).toBe(false);
  node.open = true;
  fireEvent(node, new Event("toggle", { bubbles: false }));
  expect(within(node).getByText(/<script>test<\/script>/)).toBeTruthy();
  expect(view.container.querySelector("script")).toBeNull();
});

it("shows admitted batch owners and keeps the original response restricted", async () => {
  const fetch = serve({ ...detail, validated: { owners: [{ unit_id: "unit-1", status: "completed" }] } });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  expect(await screen.findByText("Admitted document result")).toBeTruthy();
  expect(screen.getByText("owners")).toBeTruthy();
  expect(fetch.mock.calls.some(([url]) => url.endsWith("/original"))).toBe(false);
});

it("disables export after an integrity failure", async () => {
  serve(detail, "", "integrity_failed");
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Reveal original response" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "The audit object failed its size or checksum verification.");
  expect((screen.getByRole("button", { name: "Export original" }) as HTMLButtonElement).disabled).toBe(true);
});

it.each([
  ["false", "false", "(boolean)"],
  ['"false"', '"false"', "(string)"],
  ["9007199254740993", "9007199254740993", "(integer)"],
  ["1.0", "1.0", "(number)"],
  ['"015.750"', '"015.750"', "(string)"],
  ['"400/600"', '"400/600"', "(string)"],
])("distinguishes the recorded JSON proposal %s", (literal, shown, type) => {
  const assertion = parseInspectorJson(`{"proposal":{"value":${literal}}}`);
  const view = render(<><AssertionFields value={assertion} /><JsonTree value={assertion} /></>);
  const fields = within(screen.getByLabelText("Recorded assertion fields"));
  expect(fields.getByText(shown)).toBeTruthy();
  expect(fields.getByText(type)).toBeTruthy();
  expect(view.container.querySelector("dl")).toBeTruthy();
});

it("filters recognition and shows the admitted document inventory", async () => {
  const fetch = serve({
    ...detail,
    attempt: { ...attempt, stage: "EQUIPMENT_RECOGNITION", validation: "validated",
      received: null, accepted: null, quarantined: 0 },
    validated: { inventory: [{ equipment_type: "LV_BREAKER", tag: "CB-01" }] },
  });
  render(<App />);
  await screen.findByRole("button", { name: /Siemens fixture.*Equipment recognition/ });
  fireEvent.change(screen.getByLabelText("Stage"), { target: { value: "EQUIPMENT_RECOGNITION" } });
  expect(fetch.mock.calls.some(([url]) => url.includes("stage=EQUIPMENT_RECOGNITION"))).toBe(true);
  fireEvent.click(await screen.findByRole("button", { name: /Siemens fixture/ }));
  expect(await screen.findByText("Document inventory")).toBeTruthy();
  expect(screen.getByText("Published equipment")).toBeTruthy();
  expect(screen.getByText("inventory")).toBeTruthy();
});
