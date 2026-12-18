"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Scan, TriangleAlert } from "lucide-react";

import { equipmentLabels } from "@/components/classification-fields";
import { docButtonClass, StatusChip } from "@/components/documents-ui";
import {
  attributeSummaryValue, EvidencePagination, EvidenceSearch, extractionWarning, PanelMessage, readableKey,
} from "@/components/extraction-evidence-ui";
import { clearEvidenceContext } from "@/components/extraction-run-history";
import type { Browser, UpdateEvidenceRoute } from "@/components/extraction-evidence-panel";
import { Disclosure } from "@/components/ui/disclosure";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { SidebarHeading } from "@/components/ui/sidebar-heading";
import { apiErrorOf } from "@/lib/api";
import { getEngineeringRegistry } from "@/lib/engineering-model";
import {
  activeExtractionRuns, getAttributeGroups, getReviewIssues, getReviewObservations, getRunDetail,
  type AssertionGroup, type AttributeObservation, type CursorPage, type DocumentScope,
  type EvidenceFilters, type LocatorDecision, type Region, type ReviewIssue,
} from "@/lib/extraction";
import { pageRanges } from "@/lib/extraction-operations";
import { jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

const card = "rounded-[var(--pf-radius-control)] border border-border bg-panel";
const summary = "flex cursor-pointer flex-wrap items-baseline justify-between gap-x-3 gap-y-1 p-3 text-workspace-label font-semibold text-ink [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent";

export type ReportedLocation = { key: string; runId: string; pageId: string; region: Region };

// The API rejects older publication snapshots. Keep the cursor local to this
// particular query scope and reload page one instead of retrying a stale cursor.
function useReviewPage<T extends CursorPage<unknown>>(
  key: readonly unknown[], fetchPage: (cursor: string | null, signal: AbortSignal) => Promise<T>,
  running: boolean, enabled = true,
) {
  const [cursor, setCursor] = useState<string | null>(null);
  const [refreshed, setRefreshed] = useState(false);
  const client = useQueryClient();
  const query = useQuery({
    queryKey: [...key, cursor],
    queryFn: ({ signal }) => fetchPage(cursor, signal),
    enabled,
    retry: (count, error) => apiErrorOf(error).status !== 409 && count < 1,
    refetchInterval: ({ state }) => jobInterval(running, state.fetchFailureCount),
  });
  const stale = apiErrorOf(query.error).code === "extraction_review_changed";
  const previouslyRunning = useRef(running);
  const refetch = query.refetch;
  useEffect(() => {
    if (previouslyRunning.current && !running && enabled) void refetch();
    previouslyRunning.current = running;
  }, [running, enabled, refetch]);
  useEffect(() => {
    if (!cursor || !stale) return;
    setCursor(null);
    setRefreshed(true);
    void client.invalidateQueries({ queryKey: [...key, null], exact: true });
  }, [client, cursor, key, stale]);
  return {
    data: stale ? undefined : query.data,
    error: stale ? null : query.error,
    pending: query.isPending || stale,
    retry: () => void query.refetch(),
    refreshed,
    onPage: (next: string) => { setRefreshed(false); setCursor(next); },
  };
}

type DirectProps = {
  scope: DocumentScope;
  runId: string;
  browser: Browser;
  params: Pick<URLSearchParams, "get">;
  update: UpdateEvidenceRoute;
  page: number;
  onLocate: () => void;
  onReportedLocation: (location: ReportedLocation | null) => void;
  selectedReport: string | null;
};

export function DirectExtractionReview({ scope, runId, browser, params, update, page, onLocate, onReportedLocation, selectedReport }: DirectProps) {
  const issuesTab = params.get("directTab") === "issues";
  const running = activeExtractionRuns(browser.status).some((run) => run.id === runId);
  const detail = useQuery({
    queryKey: [...browser.key, "run", runId],
    queryFn: ({ signal }) => getRunDetail(scope, runId, signal),
  });
  const registry = useQuery({ queryKey: keys.registry, queryFn: getEngineeringRegistry });
  const owner = detail.data?.confirmed_equipment;
  const decision = owner?.decision;
  const ownerKey = [decision?.registry_type, decision?.subtype].filter(Boolean).join("/");
  const equipment = registry.data?.equipment_types.find((entry) => entry.key === decision?.registry_type);
  const attributeName = (key: string) => equipment?.attributes.find((entry) => entry.key === key)?.display_name ?? readableKey(key);
  const pinnedPages = browser.sources.data?.items ?? [];
  const currentOnly = params.get("pageScope") === "current";
  const binding = pinnedPages.find((item) => item.page_number === page);
  const search = params.get("search")?.slice(0, 200) ?? "";
  const filterValue = (param: string, choices: string[]) => {
    const value = params.get(param);
    return value && choices.includes(value) ? value : undefined;
  };
  const review = filterValue("mapping", ["NORMALIZED", "UNRESOLVED"]);
  const filters: EvidenceFilters = {
    search: search.trim() || undefined,
    page_id: currentOnly ? binding?.page_id : undefined,
    normalization: review as EvidenceFilters["normalization"],
    review_only: params.get("review") === "only" || undefined,
    origin: filterValue("origin", ["EXTRACTED", "CALCULATED", "INFERRED"]),
    owner_mode: filterValue("ownership", ["INDIVIDUAL", "UNCERTAIN", "UNASSIGNED"]),
  };
  const earlier = runId !== browser.latest || activeExtractionRuns(browser.status).some((run) => run.id !== runId)
    || !!browser.status?.pending_operation || !!browser.status?.pre_admission_outcome
    || (!!browser.status?.extraction.latest_attempt && browser.status.extraction.latest_attempt.id !== runId);
  const accepted = pinnedPages.reduce((sum, item) => sum + (item.assertion_counts?.accepted ?? 0), 0);
  const quarantined = pinnedPages.reduce((sum, item) => sum + (item.assertion_counts?.quarantined ?? 0), 0);

  function locateObservation(observation: AttributeObservation, fragment: string | null) {
    const source = pinnedPages.find((item) => item.page_id === observation.page_id && item.page_number === observation.page_number);
    if (!source || (fragment && !observation.evidence_ids.includes(fragment))) return;
    const confirmed = owner && observation.owner_mode === "INDIVIDUAL" && observation.proposed_owners[0]?.equipment_id === owner.id;
    update({
      extractionRun: runId, page: source.page_number, reviewLocator: null,
      candidate: fragment ? observation.id : null, fragment,
      equipmentGroup: fragment ? confirmed ? owner.id : "unassigned" : null,
    });
    onLocate();
  }

  function locateReport(issue: Extract<ReviewIssue, { evidence: LocatorDecision[] }>, locator?: LocatorDecision) {
    const source = pinnedPages.find((item) => item.page_id === issue.page_id && item.page_number === issue.page_number);
    if (!source) return;
    const region = locator?.locator?.region;
    const location = region ? { region, runId, pageId: source.page_id, key: `${issue.id}-${locator.ordinal}` } : null;
    onReportedLocation(location);
    update({
      extractionRun: runId, page: source.page_number, equipmentGroup: null,
      candidate: null, fragment: null, reviewLocator: location?.key ?? null,
    });
    onLocate();
  }

  const context: ReviewContext = {
    scope, runId, key: browser.key, running: running && !browser.history,
    attributeName, locateObservation, selectedFragment: browser.selectedFragment,
    selectedReport, locateReport,
    canLocate: (pageId) => pinnedPages.some((item) => item.page_id === pageId),
  };
  return <>
    <SidebarHeading title="Equipment review" description="Direct extraction · Page-level assertions" />
    <div className="min-h-0 flex-1 space-y-3 overflow-auto px-4 py-3">
      {earlier && <PanelMessage>
        Reviewing a previous result. Evidence is pinned to this run.
        {browser.explicitRun && browser.latest !== runId && <button type="button" className={docButtonClass("ghost", "tiny")}
          onClick={() => update({ ...clearEvidenceContext, extractionRun: null })}>View latest</button>}
      </PanelMessage>}
      {detail.isPending && <p role="status" className="text-workspace-caption text-muted">Loading confirmed equipment…</p>}
      {detail.error && <PanelMessage error retry={() => void detail.refetch()}>The confirmed equipment could not be loaded.</PanelMessage>}
      {decision && <section aria-label="Confirmed equipment" className={cn(card, "space-y-1 p-3 [overflow-wrap:anywhere]")}>
        <p className="m-0 text-workspace-caption font-semibold text-muted">Confirmed equipment for this run</p>
        <h3 className="m-0 text-[18px] font-bold leading-tight text-ink">{decision.tag || equipmentLabels[ownerKey] || equipment?.display_name || readableKey(ownerKey)}</h3>
        <p className="m-0 text-workspace-caption text-muted">
          {(decision.tag ? [equipmentLabels[ownerKey] || equipment?.display_name || readableKey(ownerKey)] : ["No confirmed tag"])
            .concat(pinnedPages.length ? [`Pages ${pageRanges(pinnedPages.map((item) => item.page_number))}`] : []).join(" · ")}
        </p>
      </section>}
      {detail.isSuccess && !owner && <PanelMessage>Confirmed equipment details are unavailable for this run.</PanelMessage>}
      {quarantined > 0 && <PanelMessage>{accepted} assertions passed validation · {quarantined} quarantined. See Run Logs.</PanelMessage>}
      <SegmentedControl label="Direct review view" stretch value={issuesTab ? "issues" : "attributes"}
        options={[{ value: "attributes", label: "Attributes" }, { value: "issues", label: "Review issues" }]}
        onChange={(value) => update({ directTab: value === "issues" ? "issues" : null })} />
      <div hidden={issuesTab} className="space-y-3">
        <SegmentedControl label="Page scope" stretch value={currentOnly ? "current" : "all"}
          options={[{ value: "all", label: "All pages" }, { value: "current", label: "Current page" }]}
          onChange={(value) => update({ pageScope: value === "current" ? "current" : null }, "replace")} />
        <EvidenceSearch value={search} onCommit={(value) => update({ search: value || null }, "replace")} />
        <Disclosure label="Attribute filters" className={cn(card, "p-2.5")}>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <Select aria-label="Attribute origin" presentation="workspace" size="sm" value={filters.origin ?? "all"}
              onValueChange={(value) => update({ origin: value === "all" ? null : value }, "replace")}>
              <option value="all">All origins</option>
              {["EXTRACTED", "CALCULATED", "INFERRED"].map((value) => <option key={value} value={value}>{readableKey(value)}</option>)}
            </Select>
            <Select aria-label="Attribute ownership" presentation="workspace" size="sm" value={filters.owner_mode ?? "all"}
              onValueChange={(value) => update({ ownership: value === "all" ? null : value }, "replace")}>
              <option value="all">All ownership</option>
              {["INDIVIDUAL", "UNCERTAIN", "UNASSIGNED"].map((value) => <option key={value} value={value}>{readableKey(value)}</option>)}
            </Select>
            <Select aria-label="Attribute review" presentation="workspace" size="sm" value={filters.review_only ? "only" : review ?? "all"}
              onValueChange={(value) => update({
                review: value === "only" ? "only" : null,
                mapping: value === "NORMALIZED" || value === "UNRESOLVED" ? value : null,
              }, "replace")}>
              <option value="all">All review states</option><option value="only">Review only</option>
              <option value="NORMALIZED">Proposal normalized</option><option value="UNRESOLVED">Value unresolved</option>
            </Select>
            <button type="button" className={docButtonClass("ghost", "tiny")}
              onClick={() => update({ origin: null, ownership: null, mapping: null, review: null }, "replace")}>Clear filters</button>
          </div>
        </Disclosure>
        {currentOnly && !binding ? <PanelMessage>This page is outside the selected run.</PanelMessage>
          : <AttributeGroups key={JSON.stringify(filters)} context={context} filters={filters} visible={!issuesTab} />}
      </div>
      <div hidden={!issuesTab}><ReviewIssues context={context} visible={issuesTab} /></div>
      {browser.source.error && browser.candidateId && <PanelMessage error retry={browser.refresh}>The selected source evidence is unavailable.</PanelMessage>}
      {browser.source.data?.localization === "PAGE_REPORTED" && browser.pinned && <PanelMessage>{browser.source.data.page_basis}</PanelMessage>}
      {browser.source.data?.localization === "UNRESOLVED" && browser.pinned && <PanelMessage>{readableKey(browser.source.data.reason_code)}</PanelMessage>}
      {browser.latest === runId && browser.status?.extraction.effective_result?.attributes_empty && browser.status.extraction.previous_populated_result &&
        <button type="button" className={docButtonClass("ghost", "tiny")} onClick={() => update({
          ...clearEvidenceContext, extractionRun: browser.status!.extraction.previous_populated_result!.id,
        })}>View previous populated results</button>}
    </div>
  </>;
}

type ReviewContext = {
  scope: DocumentScope;
  runId: string;
  key: readonly unknown[];
  running: boolean;
  attributeName: (key: string) => string;
  locateObservation: (observation: AttributeObservation, fragment: string | null) => void;
  selectedFragment: string | null;
  selectedReport: string | null;
  locateReport: (issue: Extract<ReviewIssue, { evidence: LocatorDecision[] }>, locator?: LocatorDecision) => void;
  canLocate: (pageId: string) => boolean;
};

function AttributeGroups({ context, filters, visible }: { context: ReviewContext; filters: EvidenceFilters; visible: boolean }) {
  const { scope, runId, key, running } = context;
  const review = useReviewPage([...key, "direct-groups", runId, filters],
    (cursor, signal) => getAttributeGroups(scope, runId, filters, cursor, signal), running && visible, visible);
  return <div className="space-y-2.5">
    {review.refreshed && <p role="status" className="m-0 text-workspace-caption text-muted">New pages were published. Showing the first page of attribute groups.</p>}
    {review.pending && <p role="status" className="m-0 text-workspace-caption text-muted">Loading attribute groups…</p>}
    {review.error && <PanelMessage error retry={review.retry}>Attribute groups could not be loaded.</PanelMessage>}
    {review.data && <p className="m-0 text-workspace-caption text-muted">
      {review.data.total} {review.data.total === 1 ? "group" : "groups"} · {review.data.assertion_count} original {review.data.assertion_count === 1 ? "observation" : "observations"}
    </p>}
    {review.data?.total === 0 && <PanelMessage>{Object.values(filters).some(Boolean) ? "No attributes match these filters." : "No attributes published for this run."}</PanelMessage>}
    {review.data?.items.map((group) => <AttributeGroupCard key={group.id} group={group} context={context} filters={filters} visible={visible} />)}
    {review.data && <EvidencePagination page={review.data} onChange={review.onPage} />}
  </div>;
}

function AttributeGroupCard({ group, context, filters, visible }: {
  group: AssertionGroup; context: ReviewContext; filters: EvidenceFilters; visible: boolean;
}) {
  const [open, setOpen] = useState(false);
  return <details className={cn(card, "group/review-card")} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className={summary}>
      <span className="flex min-w-0 flex-1 items-start gap-1"><ReviewChevron /> {context.attributeName(group.attribute_key)}</span>
      <span className="min-w-0 font-bold">{attributeSummaryValue({ canonical_value: group.canonical_value, source: null, proposal: null }) ?? "Value unresolved"}</span>
      <span className="basis-full text-workspace-caption font-normal text-muted">
        {[group.condition ?? "No condition stated", readableKey(group.origin), readableKey(group.disposition)].join(" · ")}
      </span>
      <span className="basis-full text-workspace-caption font-normal text-muted">
        {group.assertion_count} {group.assertion_count === 1 ? "observation" : "equivalent observations"} · Pages {pageRanges(group.page_numbers)}
        {group.owner_id == null ? " · Ownership unresolved" : ""}
      </span>
    </summary>
    {open && <Observations context={context} id={group.id} filters={filters} visible={visible} resource="attribute-groups" />}
  </details>;
}

function ReviewIssues({ context, visible }: { context: ReviewContext; visible: boolean }) {
  const { scope, runId, key, running } = context;
  const review = useReviewPage([...key, "direct-issues", runId],
    (cursor, signal) => getReviewIssues(scope, runId, cursor, signal), running && visible, visible);
  return <div className="space-y-2.5">
    <p className="m-0 text-workspace-caption text-muted">Advisory issues across all pages in this run.{review.data && ` ${review.data.total} found.`}</p>
    {review.refreshed && <p role="status" className="m-0 text-workspace-caption text-muted">New pages were published. Showing the first page of review issues.</p>}
    {review.pending && <p role="status" className="m-0 text-workspace-caption text-muted">Loading review issues…</p>}
    {review.error && <PanelMessage error retry={review.retry}>Review issues could not be loaded.</PanelMessage>}
    {review.data?.total === 0 && <PanelMessage>No potential conflicts or equipment discrepancies were reported.</PanelMessage>}
    {review.data?.items.map((issue) => <IssueCard key={issue.id} issue={issue} context={context} visible={visible} />)}
    {review.data && <EvidencePagination page={review.data} onChange={review.onPage} />}
  </div>;
}

function IssueCard({ issue, context, visible }: { issue: ReviewIssue; context: ReviewContext; visible: boolean }) {
  const [open, setOpen] = useState(false);
  return <details className={cn(card, "group/review-card")} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className={summary}>
      <span className="flex min-w-0 items-start gap-1.5">
        <ReviewChevron />
        <TriangleAlert aria-hidden className="size-4 shrink-0 text-warning" />
        {issue.category === "ATTRIBUTE_CONFLICT" ? `Potential conflict · ${context.attributeName(issue.attribute_key)}` : readableKey(issue.category)}
      </span>
      <span className="basis-full text-workspace-caption font-normal text-muted">
        {issue.category === "ATTRIBUTE_CONFLICT"
          ? `${issue.context === "MATCHING_CONDITION" ? "Matching condition" : "Incomplete condition context"} · ${issue.assertion_count} observations · Pages ${pageRanges(issue.page_numbers)}`
          : `AI-reported equipment discrepancy · Page ${issue.page_number}`}
      </span>
    </summary>
    {open && (issue.category === "ATTRIBUTE_CONFLICT" ? <>
      <p className="m-0 border-t border-border px-3 py-2 text-workspace-caption text-muted">{readableKey(issue.disposition)}
        {issue.condition ? ` · ${issue.condition}` : ""}</p>
      <Observations context={context} id={issue.id} filters={{}} visible={visible} resource="review-issues" />
    </> : <div className="space-y-2 border-t border-border p-3 text-workspace-caption text-muted [overflow-wrap:anywhere]">
      <p className="m-0 text-ink">{issue.detail}</p>
      <button type="button" className={docButtonClass("ghost", "tiny")} disabled={!context.canLocate(issue.page_id)}
        onClick={() => context.locateReport(issue)}>View page {issue.page_number}</button>
      {issue.evidence.filter((item) => item.locator?.region).map((item) =>
        <button key={item.ordinal} type="button" className={docButtonClass("ghost", "tiny")}
          disabled={!context.canLocate(issue.page_id)} aria-pressed={context.selectedReport === `${issue.id}-${item.ordinal}`}
          onClick={() => context.locateReport(issue, item)}><Scan aria-hidden /> Locate reported region {item.ordinal}</button>)}
      <LocatorNotes locators={issue.evidence} />
    </div>)}
  </details>;
}

function ReviewChevron() {
  return <ChevronRight aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted group-open/review-card:rotate-90" />;
}

function Observations({ context, id, filters, resource, visible }: {
  context: ReviewContext; id: string; filters: EvidenceFilters; resource: "attribute-groups" | "review-issues"; visible: boolean;
}) {
  const { scope, runId, key, running } = context;
  const review = useReviewPage([...key, resource, "observations", runId, id, filters],
    (cursor, signal) => getReviewObservations(scope, runId, resource, id, filters, cursor, signal), running && visible, visible);
  return <div className="space-y-2 border-t border-border bg-[var(--pf-surface-subtle)] p-2">
    {review.refreshed && <p role="status" className="m-0 text-workspace-caption text-muted">New pages were published. Showing the first page of observations.</p>}
    {review.pending && <p role="status" className="m-0 text-workspace-caption text-muted">Loading original observations…</p>}
    {review.error && <PanelMessage error retry={review.retry}>Original observations could not be loaded.</PanelMessage>}
    {review.data?.total === 0 && <PanelMessage>No original observations are available.</PanelMessage>}
    {review.data?.items.map((observation) => <Observation key={observation.id} observation={observation} context={context} />)}
    {review.data && <EvidencePagination page={review.data} onChange={review.onPage} />}
  </div>;
}

function Observation({ observation, context }: { observation: AttributeObservation; context: ReviewContext }) {
  const o = observation;
  const value = attributeSummaryValue({ ...o, canonical_value: null });
  const normalized = o.canonical_value ? attributeSummaryValue(o) : null;
  return <article className={cn(card, "space-y-1.5 p-2.5 text-workspace-caption text-muted [overflow-wrap:anywhere]")}>
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <h4 className="m-0 text-workspace-label font-semibold text-ink">{value ?? "No value proposed"}</h4>
      <span>Page {o.page_number}</span>
    </div>
    {normalized && normalized !== value && <p className="m-0">Normalized proposal · {normalized}</p>}
    <p className="m-0">{o.condition ?? "No condition stated"} · {readableKey(o.origin)} · {readableKey(o.disposition)}</p>
    {o.owner_mode !== "INDIVIDUAL" && <StatusChip tone="yellow">{readableKey(o.owner_mode)} ownership</StatusChip>}
    {o.source && o.source.expression !== value && <p className="m-0 whitespace-pre-wrap text-ink"><strong>Source</strong> {o.source.expression}</p>}
    <div className="flex flex-wrap gap-1">
      {!o.evidence_ids.length && <button type="button" className={docButtonClass("ghost", "tiny")}
        disabled={!context.canLocate(o.page_id)} onClick={() => context.locateObservation(o, null)}>View page {o.page_number}</button>}
      {o.evidence_ids.map((id, index) => <button key={id} type="button" className={docButtonClass("ghost", "tiny")}
        disabled={!context.canLocate(o.page_id)} aria-pressed={context.selectedFragment === id}
        onClick={() => context.locateObservation(o, id)}><Scan aria-hidden />
        {o.evidence_ids.length === 1 ? "Locate evidence" : `Locate evidence ${index + 1}`}</button>)}
    </div>
    <LocatorNotes locators={o.locators} />
    {!!o.calculation_input_locators.flat().some((item) => item.issue) &&
      <p className="m-0">Some calculation input locations could not be used.</p>}
    {o.source_support === "TEXT_MISMATCH" && <p className={extractionWarning}>Cited text differs from the reported value.</p>}
    {(o.rationale || o.inputs.length > 0) && <Disclosure label="Derivation details">
      {o.rationale && <p className="mb-1 mt-2">{o.rationale}</p>}
      {o.inputs.map((input, index) => <div key={index} className="mb-1">
        <p className="m-0">{input.name} · {String(input.value)}{input.unit ? ` ${input.unit}` : ""} · {readableKey(input.origin)}{input.uncertain ? " · Uncertain" : ""}</p>
        <LocatorNotes locators={o.calculation_input_locators[index] ?? []} />
      </div>)}
    </Disclosure>}
  </article>;
}

function LocatorNotes({ locators }: { locators: LocatorDecision[] }) {
  return <>
    {!locators.length && <p className="m-0">No source location reported.</p>}
    {locators.map((item) => item.issue ? <p key={item.ordinal} className="m-0">
      Location {item.ordinal} could not be used · {readableKey(item.issue.error_type)}
    </p> : item.locator?.whole_page_basis ? <p key={item.ordinal} className="m-0">
      Whole-page evidence · {item.locator.whole_page_basis}
    </p> : null)}
  </>;
}
