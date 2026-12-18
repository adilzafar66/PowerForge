import assert from "node:assert/strict";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { mkdir, readFile, writeFile, access } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";
import { PNG } from "pngjs";
import pixelmatch from "pixelmatch";
import { fixtureAsset, fixtureResponse } from "./fixtures.mjs";
import { resetOperationsFixture, showExtractionHistoryVariants } from "./extraction-fixtures.mjs";

const mode = process.argv[2];
assert(["capture", "compare"].includes(mode), "Use capture or compare");
const root = path.resolve(process.env.VISUAL_ARTIFACTS || ".visual-artifacts");
const baseline = path.join(root, "baseline");
const output = path.join(root, mode === "capture" ? "baseline" : "actual");
if (mode === "capture") {
  try {
    await access(path.join(baseline, "manifest.json"));
    throw new Error(
      "Baseline already exists; choose a new VISUAL_ARTIFACTS directory.",
    );
  } catch (e) {
    if (e.code !== "ENOENT") throw e;
  }
}
await mkdir(output, { recursive: true });
let scenario = "normal";
const failures = [];
const apiPort = Number(process.env.VISUAL_API_PORT || 4311),
  appPort = Number(process.env.VISUAL_APP_PORT || 4310);
const api = `http://127.0.0.1:${apiPort}`,
  base = `http://127.0.0.1:${appPort}`;
const server = createServer(async (req, res) => {
  res.setHeader("Access-Control-Allow-Origin", base);
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");
  res.setHeader("Access-Control-Allow-Methods", "GET,POST,OPTIONS");
  if (req.method === "OPTIONS") {
    res.writeHead(204);
    res.end();
    return;
  }
  const url = new URL(req.url, api);
  const operationsPost = process.env.VISUAL_EXTRACTION_OPERATIONS && req.method === "POST"
    && /^\/api\/projects\/p\/revisions\/r\/extraction\/operations(?:\/(?:sources|preview))?$/.test(url.pathname);
  if (req.method !== "GET" && !operationsPost) {
    failures.push(`Unexpected ${req.method} ${req.url}`);
    res.writeHead(500);
    res.end("{}");
    return;
  }
  const asset = fixtureAsset(url);
  if (asset) {
    res.setHeader("Content-Type", asset.type);
    res.end(asset.body);
    return;
  }
  let requestBody;
  if (operationsPost) {
    let data = "";
    for await (const chunk of req) data += chunk;
    requestBody = JSON.parse(data);
  }
  const body = fixtureResponse(url, scenario, requestBody);
  if (body === undefined) {
    failures.push(`Missing fixture ${req.url}`);
    res.writeHead(500);
    res.end("{}");
    return;
  }
  res.setHeader("Content-Type", "application/json");
  if (scenario === "error" && url.pathname === "/api/projects") {
    res.writeHead(503);
    res.end(JSON.stringify({ detail: "Fixture service unavailable" }));
    return;
  }
  if (body.__status) {
    res.writeHead(body.__status);
    res.end(JSON.stringify({ detail: body.detail }));
    return;
  }
  res.end(JSON.stringify(body));
});
await new Promise((resolve, reject) => {
  server.once("error", reject);
  server.listen(apiPort, "127.0.0.1", resolve);
});
const appRoot = path.resolve(process.env.VISUAL_APP_ROOT || ".");
const child = spawn(
  process.execPath,
  [
    path.resolve("node_modules/next/dist/bin/next"),
    process.env.VISUAL_PRODUCTION ? "start" : "dev",
    "--hostname",
    "127.0.0.1",
    "--port",
    String(appPort),
  ],
  {
    cwd: appRoot,
    env: {
      ...process.env,
      NEXT_PUBLIC_API_URL: api,
      API_INTERNAL_URL: api,
      TZ: "UTC",
      NODE_OPTIONS: `${process.env.NODE_OPTIONS || ""} --require=${path.resolve("visual/fixed-date.cjs")}`,
      NEXT_TELEMETRY_DISABLED: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  },
);
let logs = "";
child.stdout.on("data", (x) => (logs += x));
child.stderr.on("data", (x) => (logs += x));
let browser;
try {
  for (let i = 0; i < 120; i++) {
    if (child.exitCode !== null) throw Error(logs);
    try {
      if ((await fetch(base)).ok) break;
    } catch {}
    await new Promise((r) => setTimeout(r, 500));
    if (i === 119) throw Error("App did not start\n" + logs);
  }
  browser = await chromium.launch({
    ...(process.env.VISUAL_BROWSER_PATH
      ? { executablePath: process.env.VISUAL_BROWSER_PATH }
      : {}),
    args: ["--disable-gpu", "--force-color-profile=srgb", "--disable-lcd-text"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    deviceScaleFactor: 1,
    locale: "en-US",
    timezoneId: "UTC",
    colorScheme: "light",
  });
  // Cache the exact font responses once. Comparisons must use those bytes.
  await context.route(
    /https:\/\/(fonts.googleapis.com|fonts.gstatic.com)\//,
    async (route) => {
      const key = Buffer.from(route.request().url()).toString("base64url");
      const file = path.join(root, "fonts", key + ".json");
      let saved;
      try {
        saved = JSON.parse(await readFile(file, "utf8"));
      } catch (e) {
        if (mode !== "capture" || e.code !== "ENOENT") throw e;
        const response = await route.fetch();
        assert(response.ok(), "Font request failed");
        saved = {
          status: response.status(),
          headers: response.headers(),
          body: (await response.body()).toString("base64"),
        };
        await mkdir(path.dirname(file), { recursive: true });
        await writeFile(file, JSON.stringify(saved));
      }
      await route.fulfill({
        ...saved,
        body: Buffer.from(saved.body, "base64"),
      });
    },
  );
  const page = await context.newPage();
  await page.clock.setFixedTime(new Date("2026-01-20T12:00:00Z"));
  page.on("pageerror", (e) => failures.push(e.message));
  const manifest = {
    browser: browser.version(),
    viewport: { desktop: [1440, 1000], mobile: [390, 844] },
    locale: "en-US",
    timezone: "UTC",
    captures: {},
  };
  const old =
    mode === "compare"
      ? JSON.parse(await readFile(path.join(baseline, "manifest.json"), "utf8"))
      : null;
  if (old)
    assert.equal(manifest.browser, old.browser, "Browser version changed");
  async function settle() {
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(350);
    await page.addStyleTag({
      content: "nextjs-portal{display:none!important}",
    });
  }
  async function shot(name, fullPage = true) {
    await settle();
    await page.screenshot({
      path: path.join(output, name + ".png"),
      fullPage,
      animations: "disabled",
      caret: "hide",
    });
    const geometry = await page
      .locator(
        'h1, main, table, [role="dialog"], input:not([type="hidden"]), textarea, [role="combobox"]',
      )
      .evaluateAll((es) =>
        es
          .filter((e) => e.getBoundingClientRect().width)
          .map((e) => {
            const r = e.getBoundingClientRect(),
              s = getComputedStyle(e);
            return {
              tag: e.tagName,
              x: r.x,
              y: r.y,
              w: r.width,
              h: r.height,
              font: s.font,
              lineHeight: s.lineHeight,
              color: s.color,
              background: s.backgroundColor,
            };
          }),
      );
    manifest.captures[name] = geometry;
    if (old && !old.captures[name]) {
      failures.push(`${name}: no baseline capture`);
    } else if (old) {
      const a = PNG.sync.read(
          await readFile(path.join(baseline, name + ".png")),
        ),
        b = PNG.sync.read(await readFile(path.join(output, name + ".png")));
      if (a.width !== b.width || a.height !== b.height) {
        failures.push(`${name}: image dimensions changed`);
        return;
      }
      const diff = new PNG({ width: a.width, height: a.height });
      const n = pixelmatch(a.data, b.data, diff.data, a.width, a.height, {
        threshold: 0,
        includeAA: true,
      });
      if (n) {
        await writeFile(
          path.join(output, name + ".diff.png"),
          PNG.sync.write(diff),
        );
        failures.push(`${name}: ${n} changed pixels`);
      }
      if (JSON.stringify(geometry) !== JSON.stringify(old.captures[name]))
        failures.push(`${name}: geometry/computed styles changed`);
    }
    console.log(name);
  }
  const p = "/projects/p",
    r = p + "/revisions/r",
    model = r + "?workspace=model",
    edit = (tab) =>
      `${model}&equipment=e1&equipmentMode=edit&equipmentTab=${tab}`;
  async function go(url) {
    await page.goto(base + url);
    await page.waitForLoadState("networkidle");
    await settle();
  }
  async function equipmentStates(prefix) {
    await go(model + "&equipment=e1");
    await page
      .getByRole("complementary", { name: "Equipment quick details" })
      .getByText("LINE ↔ Main bus")
      .first()
      .waitFor();
    await shot(`${prefix}-equipment-quick`);
    for (const tab of ["general", "attributes", "terminals"]) {
      await go(edit(tab));
      await page
        .getByRole("tab", { name: tab[0].toUpperCase() + tab.slice(1) })
        .waitFor();
      await shot(`${prefix}-equipment-edit-${tab}`);
    }
  }
  if (process.env.VISUAL_DIRECT_REVIEW) {
    async function directShot(name) {
      await page.mouse.move(1, 1);
      await shot(name);
    }
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 1440 ? 1000 : 844 });
      await go(r + "/documents/doc?mode=evidence");
      const sidebar = page.getByRole("complementary", { name: "Extraction sidebar" });
      await sidebar.getByRole("heading", { name: "TX-01" }).waitFor();
      await sidebar.getByText("4 groups · 5 original observations", { exact: true }).waitFor();
      await sidebar.getByRole("button", { name: "Current page", exact: true }).click();
      await sidebar.getByText("1 group · 1 original observation", { exact: true }).waitFor();
      await sidebar.getByRole("button", { name: "All pages", exact: true }).click();
      await sidebar.getByText("4 groups · 5 original observations", { exact: true }).waitFor();
      await sidebar.getByText("Attribute filters", { exact: true }).click();
      await sidebar.getByRole("combobox", { name: "Attribute origin" }).click();
      await page.getByRole("option", { name: "Inferred", exact: true }).click();
      await sidebar.getByText("No attributes match these filters.", { exact: true }).waitFor();
      await sidebar.getByRole("button", { name: "Clear filters" }).click();
      await sidebar.getByText("Attribute filters", { exact: true }).click();
      await sidebar.getByText("4 groups · 5 original observations", { exact: true }).waitFor();
      const equivalent = sidebar.locator("summary").filter({ hasText: "2 equivalent observations" });
      await equivalent.focus();
      await page.keyboard.press("Enter");
      await sidebar.getByRole("heading", { name: "750000 VA" }).waitFor();
      await sidebar.getByText("Normalized proposal · 750 kVA", { exact: true }).waitFor();
      const evidenceActions = sidebar.getByRole("button", { name: "Locate evidence", exact: true });
      await page.keyboard.press("Tab");
      assert.equal(await evidenceActions.first().evaluate((element) => document.activeElement === element), true);
      await page.keyboard.press("Tab");
      assert.equal(await evidenceActions.last().evaluate((element) => document.activeElement === element), true);
      await page.keyboard.press("Enter");
      await page.getByRole("img", { name: "Pinned source page 2" }).waitFor({ state: "attached" });
      await page.getByRole("img", { name: "Approximate visual region" }).waitFor({ state: "attached" });
      if (width === 390) {
        const toggle = page.getByRole("button", { name: "Toggle viewer sidebar" });
        assert.equal(await toggle.getAttribute("aria-pressed"), "false");
        assert.equal(await toggle.evaluate((element) => document.activeElement === element), true);
        await page.getByRole("img", { name: "Approximate visual region" }).waitFor({ state: "visible" });
        await directShot("direct-source-evidence-390");
        await page.keyboard.press("Enter");
      }
      await directShot(`direct-grouped-attributes-${width}`);

      const search = sidebar.getByRole("searchbox", { name: "Search tag, attribute or value" });
      await search.fill("forced-air");
      await sidebar.getByText("1 group · 1 original observation", { exact: true }).waitFor();
      await sidebar.getByText("Forced-air cooling (ONAF) · Extracted · Specified", { exact: true }).waitFor();
      await search.fill("");
      await sidebar.getByText("Alternate fan package · Extracted · Alternative", { exact: true }).waitFor();
      await sidebar.getByRole("button", { name: "Review issues", exact: true }).click();
      await sidebar.getByText(/^Potential conflict/).click();
      await sidebar.getByRole("heading", { name: "800 kVA" }).waitFor();
      assert.equal(await sidebar.getByRole("heading", { name: "1000 kVA" }).count(), 0);
      await directShot(`direct-conflict-${width}`);
      await sidebar.getByText("Secondary equipment", { exact: true }).click();
      await sidebar.getByText(/Location 2 could not be used/).waitFor();
      await sidebar.getByRole("button", { name: "Locate reported region 1" }).click();
      await page.waitForURL(/reviewLocator=/);
      await page.getByRole("img", { name: "Approximate visual region" }).waitFor({ state: "attached" });
      await directShot(`direct-reported-issue-${width}`);
      if (width === 390) {
        assert.equal(await page.getByRole("button", { name: "Toggle viewer sidebar" }).getAttribute("aria-pressed"), "false");
        await page.getByRole("button", { name: "Toggle viewer sidebar" }).click();
      }
      await page.getByRole("tab", { name: "Run Logs" }).click();
      await sidebar.getByText("Run details", { exact: true }).click();
      const review = sidebar.getByRole("region", { name: "Classification comparison" });
      await review.getByText(/Review recommended/).waitFor();
      await review.getByText("Standard", { exact: true }).waitFor();
      await sidebar.getByRole("button", { name: "Re-extract", exact: true }).waitFor({ state: "visible" });
      await review.scrollIntoViewIfNeeded();
      await directShot(`direct-run-logs-${width}`);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    }
  } else if (process.env.VISUAL_EXTRACTION_OPERATIONS || process.env.VISUAL_EXTRACTION) {
    for (const width of [1440, 390]) {
      resetOperationsFixture();
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      if (process.env.VISUAL_EXTRACTION_OPERATIONS) {
        await go(r);
        await page.getByRole("checkbox", { name: "Select eligible visible documents" }).check();
        await page.getByRole("button", { name: "Start extraction", exact: true }).click();
        const dialog = page.getByRole("dialog", { name: "Start extraction" });
        await dialog.getByRole("textbox", { name: "Pages for Substation_SLD.pdf" }).waitFor();
        await dialog.getByText("Extraction summary").waitFor();
        await shot(`documents-start-extraction-${width}`);
        const submit = dialog.getByRole("button", { name: "Start extraction", exact: true });
        assert(await submit.isDisabled());
        await dialog.getByRole("checkbox", { name: /I authorize sending/ }).check();
        await submit.click();
        await page.getByText("Batch extraction", { exact: true }).waitFor();
        await shot(`documents-batch-progress-${width}`);
        await page.getByRole("row", { name: /Substation_SLD.pdf/ }).click();
        await page.getByRole("button", { name: "View results", exact: true }).waitFor();
        await shot(`documents-inspector-${width}`);
        await page.getByRole("button", { name: "Close details" }).click();
        await page.getByRole("row", { name: /Panel_Schedules_Level2.pdf/ }).click();
        await page.getByText("Preparing sources", { exact: true }).last().waitFor();
        await shot(`documents-inspector-active-${width}`);
        await page.getByRole("button", { name: "Run Logs", exact: true }).click();
        await page.getByText("Current operation", { exact: true }).waitFor();
        await shot(`extraction-history-active-${width}`);
        await go(r);
        await page.getByRole("row", { name: /Substation_SLD.pdf/ }).click();
        await page.getByRole("button", { name: "View results", exact: true }).waitFor();
        await page.getByRole("button", { name: "View results", exact: true }).click();
        await page.getByRole("heading", { name: "Equipment observations" }).waitFor();
        assert.match(page.url(), /\/documents\/doc\?.*extractionRun=/);
      }
      if (process.env.VISUAL_EXTRACTION) {
        resetOperationsFixture();
        await go(r + "/documents/doc");
        await page.getByText("29 equipment · 32 attributes").waitFor();
        await shot(`equipment-browser-${width}`);
        await page.getByRole("button", { name: "Load more equipment" }).click();
        await page.getByRole("button", { name: /TX-030/ }).waitFor();
        assert.equal(await page.getByText("29 equipment · 32 attributes").count(), 1);
        await page.getByRole("button", { name: "Current page" }).click();
        try {
          await page.getByText("29 of 29 equipment · 31 attributes").waitFor({ timeout: 6000 });
        } catch (error) {
          await page.screenshot({ path: path.join(output, "scope-failure.png") });
          console.error(page.url(), (await page.locator("#viewer-equipment").innerText()).slice(0, 900));
          throw error;
        }
        await page.getByRole("button", { name: "All pages" }).click();
        await page.getByText("29 equipment · 32 attributes", { exact: true }).waitFor();
        const candidate = page.getByRole("button", { name: /Rated Apparent Power/ });
        await page.getByRole("button", { name: /TX-001/ }).click();
        await page.waitForURL(/equipmentGroup=/);
        await candidate.waitFor();
        await shot(`equipment-detail-${width}`);
        const assembly = page.getByRole("region", { name: "Parent assembly" });
        assert.equal(await assembly.getByRole("button", { name: "Next evidence region" }).count(), 0);
        await assembly.getByRole("button", { name: "Locate relationship evidence" }).click();
        await page.getByRole("img", { name: "Approximate visual region" }).waitFor();
        await assembly.getByText("Region 1 of 2").waitFor();
        await assembly.getByRole("button", { name: "Next evidence region" }).click();
        await assembly.getByText("Region 2 of 2").waitFor();
        await page.getByRole("img", { name: "Approximate visual region" }).waitFor();
        await shot(`equipment-assembly-evidence-${width}`);
        await assembly.getByRole("button", { name: "SWBD-01 Bus" }).click();
        await page.getByRole("heading", { name: "SWBD-01" }).waitFor();
        assert.equal(await assembly.count(), 0);
        await shot(`equipment-assembly-absent-${width}`);
        await page.getByRole("button", { name: "Back to equipment" }).click();
        await page.getByRole("button", { name: /TX-001/ }).click();
        await candidate.click();
        await page.waitForURL(/candidate=/);
        await page.getByText("Attribute details", { exact: true }).click();
        await page.getByText("Normalized proposal", { exact: true }).waitFor();
        const image = page.getByRole("img", { name: "Pinned source page 1" });
        await image.waitFor();
        const visual = page.getByRole("img", { name: "Approximate visual region" });
        await page.getByText(/Reported page context/).waitFor();
        assert.equal(await visual.count(), 0);
        await shot(`extraction-page-context-${width}`);
        const link = page.url();
        await page.reload();
        assert.equal(page.url(), link);
        await page.getByText(/Reported page context/).waitFor();
        await page.getByRole("button", { name: "Back to equipment" }).click();
        await page.getByRole("button", { name: /TX-003/ }).click();
        await assembly.getByRole("button", { name: "SWBD-01 Bus" }).waitFor();
        assert.equal(await assembly.getByRole("button", { name: "Locate relationship evidence" }).count(), 0);
        await shot(`equipment-assembly-no-evidence-${width}`);
        await page.getByText("· 3 values", { exact: true }).waitFor();
        const attributeList = page.getByRole("region", { name: "Equipment attributes" });
        assert.equal(await attributeList.getByRole("button", { name: /750 kVA/ }).count(), 2);
        assert(await attributeList.evaluate((list) => list.scrollWidth <= list.clientWidth));
        await shot(`attribute-group-${width}`);
        await page.getByRole("button", { name: /750 kVA.*At 480 V AC/ }).click();
        await visual.waitFor();
        assert.equal(await visual.count(), 1);
        await page.getByText("Region 1 of 2", { exact: true }).waitFor();
        await page.getByRole("button", { name: "Next evidence region" }).click();
        await page.getByText("Region 2 of 2", { exact: true }).waitFor();
        await page.getByText("Owner not established; plausible equipment only.").waitFor();
        await page.getByText("Attribute details").click();
        await page.getByRole("list", { name: "Calculation inputs" }).waitFor();
        await shot(`extraction-approximate-${width}`);
        await page.getByRole("button", { name: /With forced-air cooling/ }).click();
        await page.getByText("Cited value differs from the reported value.", { exact: true }).waitFor();
        await page.getByText("Region 1 of 1", { exact: true }).waitFor();
        await shot(`attribute-group-and-mismatch-${width}`);
        await page.getByRole("button", { name: "Back to equipment" }).click();
        await page.getByRole("button", { name: /TX-002/ }).click();
        await assembly.getByText("Unresolved reference").waitFor();
        assert.equal(await assembly.getByRole("button", { name: "External Assembly A" }).count(), 0);
        await shot(`equipment-assembly-unresolved-${width}`);
        await assembly.getByRole("button", { name: "Locate relationship evidence" }).click();
        await page.getByRole("img", { name: "Approximate visual region" }).waitFor();
        assert.equal(await assembly.getByRole("button", { name: "Next evidence region" }).count(), 0);
        await shot(`equipment-assembly-single-${width}`);
        await candidate.click();
        await page.getByText("Attribute details").click();
        await page.getByText("Proposed from the named configuration.", { exact: false }).waitFor();
        await shot(`extraction-inferred-${width}`);
        await page.getByRole("button", { name: "Back to equipment" }).click();
        await page.getByRole("button", { name: /TX-003/ }).click();
        await page.getByText("· 3 values", { exact: true }).waitFor();
        await page.getByRole("button", { name: /750 kVA.*At 480 V AC/ }).click();
        await visual.waitFor();
        const tab = page.getByRole("tab", { name: "Equipment" });
        await tab.focus();
        await tab.press("ArrowRight");
        await page.getByText("Latest run").waitFor();
        await page.getByText("Run details", { exact: true }).click();
        await page.getByText("Equipment recognition", { exact: true }).waitFor();
        await page.getByText("Assertions quarantined", { exact: true }).waitFor();
        assert(!await page.getByText("Run identifier", { exact: true }).isVisible());
        await page.getByText("Technical details", { exact: true }).click();
        await page.getByText("Run identifier", { exact: true }).waitFor();
        await shot(`extraction-history-${width}`);
        await page.getByRole("tab", { name: "Equipment" }).click();
        await visual.waitFor();
        assert.match(page.url(), /candidate=/);
        await page.getByRole("button", { name: "Back to equipment" }).click();
        await page.getByRole("button", { name: /Ungrouped observations/ }).click();
        await candidate.click();
        await page.getByText("No equipment owner assigned.", { exact: false }).waitFor();
        await go(p + "/revisions/old/documents/doc");
        assert(await page.getByRole("button", { name: "Run extraction" }).isDisabled());
        await page.getByRole("heading", { name: "Equipment observations" }).waitFor();
        await shot(`extraction-read-only-${width}`);
        showExtractionHistoryVariants();
        await go(r + "/documents/doc?mode=evidence&evidenceTab=history");
        await page.getByText("Partially completed", { exact: true }).first().waitFor();
        await page.getByText("Failed pages 1–2", { exact: true }).waitFor();
        await shot(`extraction-history-outcomes-${width}`);
        await go(r + "?document=doc");
        await page.getByText("View previous results", { exact: true }).waitFor();
        await shot(`documents-inspector-failed-${width}`);
      }
    }
  } else {
  for (const width of process.env.VISUAL_QUICK ? [1440] : [1440, 390]) {
    const prefix = width === 1440 ? "desktop" : "mobile";
    await page.setViewportSize({ width, height: width === 1440 ? 1000 : 844 });
    for (const [name, url] of [
      ["projects", "/"],
      ["create", "/projects/new"],
      ["project", p],
      ["revisions", p + "/revisions"],
      ["revision", r + "?view=overview"],
    ]) {
      await go(url);
      await shot(`${prefix}-${name}`);
      if (name === "project" || name === "revision") {
        await page
          .getByRole("button", {
            name:
              name === "project" ? "Edit details" : "Edit revision information",
            exact: true,
          })
          .click();
        await shot(`${prefix}-${name}-editor`);
        const field = page.getByRole("textbox", {
          name: name === "project" ? "Project Name" : "Description",
          exact: true,
        });
        await field.fill("Unsaved fixture draft");
        await page.keyboard.press("Escape");
        await shot(`${prefix}-${name}-discard`);
        await page
          .getByRole("button", { name: "Cancel", exact: true })
          .last()
          .click();
        assert.equal(await field.inputValue(), "Unsaved fixture draft");
        await page.keyboard.press("Escape");
        await page
          .getByRole("button", { name: "Discard changes", exact: true })
          .click();
      }
      if (name === "revisions") {
        await page.getByRole("button", { name: /^Draft / }).click();
        await shot(`${prefix}-revision-filter`);
        await page
          .getByRole("button", { name: "New revision", exact: true })
          .click();
        await shot(`${prefix}-revision-create`);
        await page
          .getByRole("combobox", { name: "Based on", exact: true })
          .click();
        await shot(`${prefix}-revision-select`);
        await page.keyboard.press("Escape");
        await page.keyboard.press("Escape");
      }
    }
    if (!process.env.VISUAL_QUICK) {
      await go(p);
      await page.getByRole("button", { name: "Pause", exact: true }).click();
      await shot(`${prefix}-lifecycle-dialog`);
      await page.keyboard.press("Escape");
      if (width === 390) {
        await page.getByRole("button", { name: "Open navigation" }).click();
        await shot("mobile-navigation");
        await page.keyboard.press("Escape");
      }
      for (const [name, url] of [
        ["documents", r],
        ["equipment", r + "?workspace=model"],
        ["topology", r + "?workspace=model&view=topology"],
        ["status", "/status"],
      ]) {
        await go(url);
        await shot(`${prefix}-${name}`);
      }
      await equipmentStates(prefix);
    }
  }
  if (!process.env.VISUAL_QUICK) {
    await page.setViewportSize({ width: 1024, height: 1000 });
    await go(model);
    await shot("tablet-equipment");
    await equipmentStates("tablet");
    await page.setViewportSize({ width: 1440, height: 1000 });
    await go(r + "?document=doc");
    await page
      .getByRole("dialog")
      .filter({ has: page.getByRole("button", { name: "Close details" }) })
      .waitFor();
    await shot("document-drawer");
    await page.getByRole("button", { name: "Remove", exact: true }).click();
    await shot("document-remove-dialog");
    await page.keyboard.press("Escape");
    for (const width of [1440, 1024, 390]) {
      const prefix = `documents-${width}`;
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await go(r);
      await shot(`${prefix}-register`);
      await page.getByRole("button", { name: "Filters", exact: true }).click();
      await shot(`${prefix}-filters`);
      await page.keyboard.press("Escape");
      const addMenu = () =>
        page
          .getByRole("button", { name: "Add documents", exact: true })
          .first()
          .click();
      await addMenu();
      await shot(`${prefix}-add-menu`);
      await page.getByRole("menuitem", { name: "Upload files" }).click();
      await shot(`${prefix}-upload`);
      await page.keyboard.press("Escape");
      await addMenu();
      await page
        .getByRole("menuitem", { name: "Add from another revision" })
        .click();
      await page.getByText("Panel_Schedules_Level2.pdf").last().waitFor();
      await shot(`${prefix}-reuse`);
      await page.keyboard.press("Escape");
      await go(r + "?document=doc-panels");
      await page
        .getByRole("dialog")
        .filter({ has: page.getByRole("button", { name: "Close details" }) })
        .waitFor();
      await shot(`${prefix}-inspector`);
      const viewer = r + "/documents/doc";
      await go(viewer);
      await page.getByRole("img", { name: "Page 1" }).waitFor();
      await shot(`${prefix}-viewer`);
      await go(viewer + "?mode=evidence");
      await page.getByRole("img", { name: "Page 1" }).waitFor();
      await shot(`${prefix}-evidence`);
      if (width !== 390) {
        await go(viewer + "?page=2");
        await page
          .getByRole("button", { name: "Page thumbnails", exact: true })
          .click();
        await page.getByRole("img", { name: "Page 2" }).waitFor();
        await shot(`${prefix}-thumbs-collapsed`);
      }
      await go(r + "/documents/doc-tx");
      await shot(`${prefix}-viewer-processing`);
      scenario = "readonly";
      await go(r);
      await shot(`${prefix}-readonly`);
      scenario = "normal";
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await go(r + "?document=doc-panels");
    await page
      .getByRole("textbox", { name: "Description", exact: true })
      .fill("Unsaved fixture draft");
    await page.getByRole("button", { name: "Close details", exact: true }).click();
    await page
      .getByRole("dialog", { name: "Discard unsaved changes?" })
      .waitFor();
    await shot("documents-unsaved-dialog");
    await page
      .getByRole("button", { name: "Keep editing", exact: true })
      .click();
    await go(edit("general"));
    await page
      .getByRole("textbox", { name: "Equipment tag", exact: true })
      .fill("SWGR-1A");
    await page
      .getByRole("button", { name: "Back to Equipment", exact: true })
      .click();
    await page.getByRole("dialog", { name: "Unsaved changes" }).waitFor();
    await shot("equipment-unsaved-dialog");
    await page
      .getByRole("button", { name: "Discard changes", exact: true })
      .click();
    await page.waitForURL((u) => !u.search.includes("equipmentMode"));
    await go(edit("general"));
    await page
      .getByRole("button", { name: "Remove equipment", exact: true })
      .click();
    await shot("equipment-remove-dialog");
    await page.keyboard.press("Escape");
    await go(r + "?workspace=model&view=topology");
    await page
      .getByRole("button", { name: "Add Electrical Node", exact: true })
      .click();
    await shot("topology-editor");
    await page.keyboard.press("Escape");
    for (const width of [1440, 1024, 390]) {
      const prefix = `topology-${width}`;
      await page.setViewportSize({
        width,
        height: width === 390 ? 844 : 1000,
      });
      const topology = r + "?workspace=model&view=topology";
      await go(topology);
      await page.getByRole("table", { name: "Nodes" }).waitFor();
      await shot(`${prefix}-overview`);
      await go(`${topology}&node=t1`);
      await page
        .getByRole("dialog")
        .filter({ has: page.getByRole("button", { name: "Close inspector" }) })
        .waitFor();
      await shot(`${prefix}-node-inspector`);
      await go(`${topology}&connection=c1`);
      await page.getByRole("button", { name: "Edit connection" }).waitFor();
      await shot(`${prefix}-connection-inspector`);
      await page.getByRole("button", { name: "Edit connection" }).click();
      await page.getByRole("dialog", { name: "Edit Connection" }).waitFor();
      await shot(`${prefix}-edit-connection`);
      await page.keyboard.press("Escape");
      await go(topology);
      await page.getByRole("button", { name: "Add Electrical Node" }).click();
      await page.getByRole("dialog", { name: "Add Electrical Node" }).waitFor();
      await shot(`${prefix}-add-node`);
      await page.keyboard.press("Escape");
      await go(`${topology}&node=n1`);
      await page.getByRole("button", { name: "Remove" }).click();
      await page.getByRole("dialog", { name: "Remove node?" }).waitFor();
      await shot(`${prefix}-remove-confirm`);
      await page.keyboard.press("Escape");
      scenario = "readonly";
      await go(topology);
      await page.getByRole("table", { name: "Nodes" }).waitFor();
      await shot(`${prefix}-readonly`);
      scenario = "normal";
      await go(topology);
      await page.getByLabel("Search topology").fill("zzzzz");
      await page.getByText("No nodes match this filter.").waitFor();
      await shot(`${prefix}-empty`);
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
    await go("/");
    const rowLink = page.locator("tbody a").first();
    await rowLink.focus();
    await shot("project-link-focus");
    await page.keyboard.press("Enter");
    await page.waitForURL(base + p);
    await go(p);
    await page
      .getByRole("button", { name: "Edit details", exact: true })
      .click();
    await page.keyboard.press("Escape");
    await page.waitForFunction(
      () => document.activeElement?.textContent?.trim() === "Edit details",
    );
    assert.equal(
      await page
        .getByRole("button", { name: "Edit details", exact: true })
        .evaluate((e) => e === document.activeElement),
      true,
      "Restore editor trigger focus",
    );
    await go("/projects/new");
    await page.locator("input[type=checkbox]").first().uncheck();
    await shot("create-checkbox-unchecked");
    for (const state of ["empty", "error", "readonly"]) {
      scenario = state;
      await go(state === "readonly" ? p : "/");
      await shot(state);
    }
    scenario = "readonly";
    await go(edit("general"));
    await shot("equipment-readonly");
    scenario = "normal";
    await go(p);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await shot("reduced-motion");
    await page.emulateMedia({ reducedMotion: "no-preference" });
    for (const width of [529, 530, 767, 768, 789, 790, 1119, 1120]) {
      await page.setViewportSize({ width, height: 1000 });
      await go(p);
      await shot(`breakpoint-${width}`);
    }
  }
  }
  await writeFile(
    path.join(output, "manifest.json"),
    JSON.stringify(manifest, null, 2),
  );
  await writeFile(
    path.join(output, "result.json"),
    JSON.stringify(
      { captures: Object.keys(manifest.captures).length, failures },
      null,
      2,
    ),
  );
  assert.deepEqual(failures, []);
  console.log(
    `${mode}: ${Object.keys(manifest.captures).length} captures passed`,
  );
} finally {
  if (browser) await browser.close();
  child.kill("SIGTERM");
  server.closeAllConnections();
  server.close();
  await writeFile(path.join(output, "server.log"), logs);
}
