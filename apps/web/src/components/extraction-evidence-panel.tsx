"use client";

import { useEffect, useRef, useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronLeft, ChevronRight } from "lucide-react";

import { formatDateShort } from "@/lib/projects";
import { useExtractionStatuses } from "@/components/document-extraction-panel";
import { attributeSummaryValue, EvidencePagination, PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { clearEvidenceContext, ExtractionRunHistory } from "@/components/extraction-run-history";
import { StatusChip, docButtonClass } from "@/components/documents-ui";
import { Select } from "@/components/ui/select";
import { apiErrorOf } from "@/lib/api";
import { getEngineeringRegistry } from "@/lib/engineering-model";
import {
  activeExtractionRuns, getEvidence, getGroupCandidates, getGroups, getRunDetail, getRunSources, valueSourceSupportLabel,
  type Candidate, type DocumentScope, type EvidenceDetail, type EvidenceFilters,
  type HistoryRun,
} from "@/lib/extraction";
import { jobInterval } from "@/lib/query-hooks";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

type Params = Pick<URLSearchParams, "get">;
type Patch = Record<string, string | number | null>;
export type UpdateEvidenceRoute = (patch: Patch, method?: "push" | "replace") => void;
const card = "rounded-[var(--pf-radius-control)] border border-border bg-panel";

function groupBy<T>(items: readonly T[], key: (item: T) => string) {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const id = key(item);
    const group = groups.get(id);
    if (group) group.push(item);
    else groups.set(id, [item]);
  }
  return groups;
}

function uuid(value: string | null) {
  return value && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value) ? value : null;
}

export function useViewerEvidence(scope: DocumentScope, params: Params, active: boolean) {
  const key = keys.extractionDocument(scope.projectId, scope.revisionId, scope.documentId);
  const statuses = useExtractionStatuses(scope.projectId, scope.revisionId, active ? [scope.documentId] : []);
  const status = statuses.data?.[scope.documentId];
  const latest = status?.extraction.effective_result?.id ?? null;
  const explicitRun = uuid(params.get("extractionRun"));
  const runId = explicitRun ?? latest;
  const history = params.get("evidenceTab") === "history";
  const groupParam = params.get("equipmentGroup");
  const groupId = groupParam === "unassigned" ? groupParam : uuid(groupParam);
  const candidateId = uuid(params.get("candidate"));
  const opened = !!(runId && groupId);
  const sources = useQuery({
    queryKey: [...key, "sources", runId],
    queryFn: ({ signal }) => getRunSources(scope, runId!, signal),
    enabled: active && !!runId,
  });
  const selection = useQuery({
    queryKey: [...key, "candidate", runId, groupId, candidateId],
    queryFn: ({ signal }) => getGroupCandidates(scope, runId!, groupId!, {}, null, signal, candidateId!),
    enabled: active && opened && !!candidateId,
  });
  const candidate = selection.data?.items[0];
  const binding = sources.data?.items.find((item) => item.page_id === candidate?.page_id);
  const selectedFragment = params.get("fragment");
  const index = selectedFragment ? candidate?.evidence_ids.indexOf(selectedFragment) ?? -1 : 0;
  const fragmentId = candidate?.evidence_ids[index];
  const invalidFragment = !!(candidate && selectedFragment && index < 0);
  const source = useQuery({
    queryKey: [...key, "evidence", runId, candidate?.id, fragmentId],
    queryFn: async ({ signal }) => {
      const evidence = await getEvidence(scope, fragmentId!, signal);
      if (evidence.id !== fragmentId || evidence.candidate_id !== candidate!.id || evidence.page_id !== candidate!.page_id) {
        throw new Error("Evidence belongs to a different candidate.");
      }
      return evidence;
    },
    enabled: active && opened && !!fragmentId,
    retry: 1, staleTime: 0, gcTime: 0, refetchOnWindowFocus: false,
  });
  const pinned = binding && source?.data?.page_image_id === binding.page_image_id ? source.data : null;
  const refresh = () => { if (source) void source.refetch(); };
  return {
    key, statuses, status, explicitRun, latest, runId, history, groupId, opened, candidateId,
    candidate, selection, binding, sources, source, selectedFragment, invalidFragment, pinned, refresh,
    loading: selection.isFetching || sources.isFetching || !!source?.isFetching,
  };
}

type Browser = ReturnType<typeof useViewerEvidence>;

export function ExtractionEvidencePanel({
  scope, params, browser, update, page, highlighted, canMutate, onReextract,
}: {
  scope: DocumentScope; params: Params; browser: Browser; update: UpdateEvidenceRoute;
  page: number; highlighted: boolean; canMutate: boolean; onReextract: (run: HistoryRun, forceOcrPages: number[]) => void;
}) {
  const run = browser.runId;
  const [visitedHistory, setVisitedHistory] = useState(browser.history);
  if (browser.history && !visitedHistory) setVisitedHistory(true);
  return <>
    <section id="viewer-equipment" role="tabpanel" aria-labelledby="viewer-tab-equipment"
      className={cn("min-h-0 flex-1 overflow-auto px-4 py-4", browser.history && "hidden")}>
      <CandidateBrowser key={run} scope={scope} params={params} browser={browser}
        update={update} page={page} highlighted={highlighted} />
    </section>
    <section id="viewer-history" role="tabpanel" aria-labelledby="viewer-tab-history"
      className={cn("min-h-0 flex-1 overflow-auto px-4 py-4", !browser.history && "hidden")}>
      {visitedHistory && <ExtractionRunHistory scope={scope} runId={run} update={update} canMutate={canMutate} status={browser.status}
        currentProcessingId={browser.status?.processing_run_id} onReextract={onReextract} />}
    </section>
  </>;
}

function CandidateBrowser({ scope, params, browser, update, page, highlighted }: {
  scope: DocumentScope; params: Params; browser: Browser; update: UpdateEvidenceRoute;
  page: number; highlighted: boolean;
}) {
  const { key, runId, groupId, opened, status, statuses } = browser;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [closedTypes, setClosedTypes] = useState<Set<string>>(() => new Set());
  const lastRun = status?.extraction.latest_attempt;
  const result = status?.extraction.effective_result;
  const active = activeExtractionRuns(status);
  const selectedRunEmpty = (runId === result?.id && result?.recognition_empty) ||
    (!!browser.sources.data?.items.length &&
      browser.sources.data.items.every((item) => item.extraction_state === "NO_EQUIPMENT"));
  const reviewingEarlier = !!(runId && (runId !== browser.latest || status?.pending_operation ||
    active.length || status?.pre_admission_outcome || (lastRun && lastRun.id !== runId)));
  const historicalRun = useQuery({
    queryKey: [...key, "run", runId],
    queryFn: ({ signal }) => getRunDetail(scope, runId!, signal),
    enabled: !!runId && runId !== result?.id,
  });
  const displayDate = runId === result?.id ? result?.created_at : historicalRun.data?.run.created_at;
  const currentOnly = params.get("pageScope") === "current";
  const returnPage = Number(params.get("returnPage")) || page;
  const mapping = params.get("mapping");
  const kind = params.get("kind");
  const search = params.get("search")?.slice(0, 200) ?? "";
  const selectedPage = browser.sources.data?.items.find((item) => item.page_number === (opened ? returnPage : page));
  const assertionCounts = (currentOnly ? (selectedPage ? [selectedPage] : []) : browser.sources.data?.items ?? [])
    .reduce((total, item) => ({
      received: total.received + (item.assertion_counts?.received ?? 0),
      accepted: total.accepted + (item.assertion_counts?.accepted ?? 0),
      quarantined: total.quarantined + (item.assertion_counts?.quarantined ?? 0),
    }), { received: 0, accepted: 0, quarantined: 0 });
  const filters: EvidenceFilters = {
    search: search.trim() || undefined,
    page_id: currentOnly ? selectedPage?.page_id : undefined,
    equipment_type: params.get("equipmentType") || undefined,
    normalization: mapping === "NORMALIZED" || mapping === "UNRESOLVED" ? mapping : undefined,
    kind: kind === "EQUIPMENT" || kind === "ATTRIBUTE" ? kind : undefined,
    origin: ["EXTRACTED", "CALCULATED", "INFERRED"].includes(params.get("origin") ?? "") ? params.get("origin")! : undefined,
    owner_mode: ["INDIVIDUAL", "SHARED", "UNCERTAIN", "UNASSIGNED"].includes(params.get("ownership") ?? "") ? params.get("ownership")! : undefined,
    review_only: params.get("review") === "only" ? true : undefined,
  };
  const cursor = params.get("memberCursor");
  const mayList = !!runId && (!currentOnly || !!selectedPage);
  const groupsQuery = useInfiniteQuery({
    queryKey: [...key, "groups", runId, filters],
    queryFn: ({ signal, pageParam }) => getGroups(scope, runId!, filters, pageParam, signal),
    enabled: mayList,
    initialPageParam: params.get("groupCursor"),
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: ({ state }) => jobInterval(active.some((run) => run.id === runId), state.fetchFailureCount),
  });
  const query = useQuery({
    queryKey: [...key, "members", runId, groupId, filters, cursor],
    queryFn: ({ signal }) => getGroupCandidates(scope, runId!, groupId!, filters, cursor, signal),
    enabled: mayList && opened,
  });
  const registry = useQuery({ queryKey: keys.registry, queryFn: getEngineeringRegistry, enabled: !!runId });
  const groups = groupsQuery.data?.pages[0];
  const groupItems = groupsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const types = groupBy(groupItems, (group) => group.registry_type ?? "unassigned");
  const members = query.data;
  const selected = browser.candidate;
  const items = members?.items ?? [];
  const candidates = selected && !items.some((item) => item.id === selected.id) ? [selected, ...items] : items;
  const identification = members?.identification;
  const equipmentTotal = groups?.equipment_total ?? (browser.latest === runId ? status?.extraction.effective_result?.equipment_count : undefined);
  const constrained = currentOnly || Object.values(filters).some(Boolean);
  const attributes = groupBy(candidates.filter((item) => item.kind === "ATTRIBUTE"), (item) => item.attribute_key);
  const listRef = useRef<HTMLDivElement>(null);
  const listScroll = useRef(0);
  useEffect(() => {
    const panel = listRef.current?.closest("[role=tabpanel]");
    if (panel) panel.scrollTop = opened ? 0 : listScroll.current;
  }, [opened]);
  const filter = (patch: Patch) => update({ ...patch, groupCursor: null, memberCursor: null }, "replace");

  function pick(candidate: Candidate) {
    const nextPage = browser.sources.data?.items.find((item) => item.page_id === candidate.page_id);
    update({
      extractionRun: runId, candidate: browser.candidateId === candidate.id ? null : candidate.id,
      fragment: null, page: nextPage?.page_number ?? page,
    });
  }

  return (
    <div ref={listRef} className="space-y-3">
      {opened ? (
        <button type="button" className={docButtonClass("ghost", "tiny")} onClick={() => update({
          equipmentGroup: null, candidate: null, fragment: null, memberCursor: null, page: returnPage, returnPage: null,
        })}><ArrowLeft aria-hidden /> Back to equipment</button>
      ) : <header className="-mx-4 -mt-4 space-y-1 border-b border-border px-4 pt-4 pb-3.5">
        <h2 className="m-0 text-[15px] font-bold">Equipment observations</h2>
        <p className="m-0 text-workspace-caption text-muted">Page-local results · Not engineer-verified</p>
        {groups && <p className="m-0 text-workspace-label font-semibold">
          {constrained ? `${groups.matching_equipment_total} of ${groups.equipment_total}` : groups.equipment_total} equipment · {groups.matching_attribute_total} attributes
        </p>}
        {currentOnly && !mayList && equipmentTotal !== undefined && <p className="m-0 text-workspace-label font-semibold">0 of {equipmentTotal} equipment · 0 attributes</p>}
      </header>}
      {reviewingEarlier && <PanelMessage>
        Previous results{displayDate ? ` · ${formatDateShort(displayDate)}` : ""}
        {browser.sources.data?.items.length ? ` · Pages ${browser.sources.data.items.map((item) => item.page_number).join(", ")} · Pinned source` : ""}
        {browser.explicitRun && browser.latest !== runId && <button type="button" className={docButtonClass("ghost", "tiny")}
          onClick={() => update({ ...clearEvidenceContext, extractionRun: null })}>View latest</button>}
      </PanelMessage>}
      {selectedRunEmpty && <PanelMessage>
        No equipment recognized on the selected pages.
        {runId === browser.latest && status?.extraction.previous_populated_result && <button type="button"
          className={docButtonClass("ghost", "tiny")} onClick={() => update({
            ...clearEvidenceContext, extractionRun: status.extraction.previous_populated_result!.id,
          })}>View previous populated results</button>}
      </PanelMessage>}
      {statuses.error && <PanelMessage error retry={() => void statuses.refetch()}>{apiErrorOf(statuses.error).detail}</PanelMessage>}
      {browser.sources.error && <PanelMessage error retry={() => void browser.sources.refetch()}>Pinned run sources are unavailable.</PanelMessage>}
      {assertionCounts.quarantined > 0 && <PanelMessage>
        Partially validated · {assertionCounts.accepted} of {assertionCounts.received} assertions passed schema validation.
        {" "}{assertionCounts.quarantined} quarantined. See Run Logs.
      </PanelMessage>}
      {!runId && !selectedRunEmpty && !statuses.isPending && <PanelMessage>No published equipment observations. Check Run Logs for extraction progress.</PanelMessage>}
      {!opened && !!runId && <>
        <div role="group" aria-label="Page scope" className="flex rounded-md bg-soft p-1">
          {["all", "current"].map((value) => <button type="button" key={value}
            aria-pressed={currentOnly === (value === "current")} className={cn(docButtonClass("tiny", "ghost"), "flex-1", currentOnly === (value === "current") && "bg-panel text-ink")}
            onClick={() => filter({ pageScope: value === "current" ? "current" : null })}>
            {value === "current" ? "Current page" : "All pages"}
          </button>)}
        </div>
        <div className="flex gap-2">
          <GroupSearch value={search} onCommit={(value) => filter({ search: value || null })} />
          <button type="button" className={docButtonClass("tiny")} aria-expanded={filtersOpen} aria-controls="equipment-filters"
            onClick={() => setFiltersOpen((open) => !open)}>Filters{Object.values(filters).filter(Boolean).length - Number(!!filters.search) - Number(!!filters.page_id) > 0 ? " · Active" : ""}</button>
        </div>
        {filtersOpen && <div id="equipment-filters" className="grid grid-cols-2 gap-2 rounded-md border border-border p-2">
          <Select aria-label="Equipment type" presentation="workspace" size="sm" value={filters.equipment_type ?? "all"}
            onValueChange={(value) => filter({ equipmentType: value === "all" ? null : value })}>
            <option value="all">All equipment types</option>
            {registry.data?.equipment_types.map((item) => <option key={item.key} value={item.key}>{item.display_name}</option>)}
          </Select>
          <Select aria-label="Attribute review" presentation="workspace" size="sm" value={filters.review_only ? "only" : filters.normalization ?? "all"}
            onValueChange={(value) => filter({ review: value === "only" ? value : null, mapping: value === "NORMALIZED" || value === "UNRESOLVED" ? value : null })}>
            <option value="all">All review states</option><option value="only">Review only</option>
            <option value="NORMALIZED">Proposal normalized</option><option value="UNRESOLVED">Value unresolved</option>
          </Select>
          <Select aria-label="Attribute origin" presentation="workspace" size="sm" value={filters.origin ?? "all"}
            onValueChange={(value) => filter({ origin: value === "all" ? null : value })}>
            <option value="all">All origins</option>
            {["EXTRACTED", "CALCULATED", "INFERRED"].map((value) => <option key={value} value={value}>{readableKey(value)}</option>)}
          </Select>
          <Select aria-label="Attribute ownership" presentation="workspace" size="sm" value={filters.owner_mode ?? "all"}
            onValueChange={(value) => filter({ ownership: value === "all" ? null : value })}>
            <option value="all">All ownership</option>
            {["INDIVIDUAL", "SHARED", "UNCERTAIN", "UNASSIGNED"].map((value) => <option key={value} value={value}>{readableKey(value)}</option>)}
          </Select>
          <button type="button" className={docButtonClass("ghost", "tiny")}
            onClick={() => filter({ equipmentType: null, mapping: null, kind: null, review: null, origin: null, ownership: null })}>Clear filters</button>
        </div>}
      </>}
      {currentOnly && !mayList && runId && browser.sources.isSuccess && <PanelMessage>This page is outside the selected run.</PanelMessage>}
      {mayList && (opened ? query.isPending : groupsQuery.isPending) && <p role="status" className="text-workspace-caption text-muted">Loading observations…</p>}
      {(opened ? query.error : groupsQuery.error) && <PanelMessage error retry={() => void (opened ? query : groupsQuery).refetch()}>
        {apiErrorOf(opened ? query.error : groupsQuery.error).detail}
      </PanelMessage>}
      {members && opened && <div><h3 className="break-words text-workspace-label font-bold text-ink">{members.group.label}</h3>
        <p className="m-0 text-workspace-caption text-muted">{identification?.registry_display_name ?? "Unassigned or uncertain ownership"}
          {" · "}Page {members.group.page_numbers.join(", ")} · {members.group.matching_attribute_count} attributes</p></div>}
      {!opened && groups && !groupItems.length && !selectedRunEmpty && <PanelMessage>No observations match these filters.</PanelMessage>}
      {!opened && [...types.entries()].map(([type, entries]) => (
        <details key={type} open={!closedTypes.has(type)} className={cn(card, "overflow-hidden")}
          onToggle={(event) => {
            const closed = !event.currentTarget.open;
            setClosedTypes((previous) => {
              if (previous.has(type) === closed) return previous;
              const next = new Set(previous);
              if (closed) next.add(type);
              else next.delete(type);
              return next;
            });
          }}>
          <summary className="cursor-pointer bg-soft px-3 py-2 text-workspace-caption font-bold">
            {registry.data?.equipment_types.find((item) => item.key === type)?.display_name ??
              (type === "unassigned" ? "Unassigned attributes" : readableKey(type))}
            <span className="float-right font-medium text-muted">{type === "unassigned" ? 1 : groups?.matching_equipment_by_type?.[type]}</span>
          </summary>
          <div className="divide-y divide-border">
            {entries.map((group) => <button key={group.group_id} type="button" className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-soft"
              onClick={() => {
                listScroll.current = listRef.current?.closest("[role=tabpanel]")?.scrollTop ?? 0;
                update({ extractionRun: runId, equipmentGroup: group.group_id, returnPage: page, candidate: null, fragment: null, memberCursor: null });
              }}>
              <span className="min-w-0"><strong className="block break-words text-workspace-label">{group.label}</strong>
                <span className="block text-workspace-caption text-muted">Page {group.page_numbers.join(", ")}{group.kind === "EQUIPMENT" && !group.tag && " · No tag"} · {group.matching_attribute_count} {group.matching_attribute_count === 1 ? "attribute" : "attributes"}</span></span>
              <ChevronRight aria-hidden className="size-4 shrink-0 text-muted" />
            </button>)}
          </div>
        </details>
      ))}
      {!opened && groups && groupItems.length > 0 && <p className="m-0 text-workspace-caption text-muted">Showing {groupItems.length} of {groups.total} matching items</p>}
      {!opened && groupsQuery.hasNextPage && <button type="button" className={docButtonClass("tiny")}
        disabled={groupsQuery.isFetchingNextPage} onClick={() => void groupsQuery.fetchNextPage()}>
        {groupsQuery.isFetchingNextPage ? "Loading…" : "Load more equipment"}
      </button>}
      {browser.invalidFragment && opened && <button type="button" className={docButtonClass("tiny")} onClick={() => update({ fragment: null })}>Show first location</button>}
      {browser.selection.error && <PanelMessage error retry={() => void browser.selection.refetch()}>The selected candidate is unavailable.</PanelMessage>}
      {opened && identification && identification.evidence_ids.length > 0 && <section aria-label="Equipment identification" className="space-y-2">

        <CandidateCard candidate={identification} expanded={identification.id === browser.candidateId}
          browser={browser} highlighted={highlighted} onSelect={() => pick(identification)}
          onLocate={(id) => update({ fragment: id, page: browser.binding?.page_number ?? page })} />
      </section>}
      {opened && attributes.size > 0 && (
        <section aria-label="Registry attributes" className="space-y-2">
          <h3 className="text-workspace-label font-bold text-ink">Registry attributes</h3>
          {[...attributes.entries()].map(([attributeKey, assertions]) => <div key={attributeKey} className="space-y-1">
            {assertions.length > 1 && <p className="m-0 text-workspace-caption font-semibold text-muted">{assertions[0].attribute_display_name} · {assertions.length} assertions</p>}
            {assertions.map((candidate) => <CandidateCard key={candidate.id} candidate={candidate} expanded={candidate.id === browser.candidateId}
              browser={browser} highlighted={highlighted} onSelect={() => pick(candidate)}
              onOwner={(id) => update({
                equipmentGroup: id, memberCursor: null, fragment: null,
                candidate: candidate.owner_mode === "UNCERTAIN" ? null : candidate.id,
              })}
              onLocate={(id) => update({ fragment: id, page: browser.binding?.page_number ?? page })} />)}
          </div>)}
        </section>
      )}
      {opened && members && <EvidencePagination page={members} onChange={(next) => update({ memberCursor: next })} />}
    </div>
  );
}

function GroupSearch({ value, onCommit }: { value: string; onCommit: (value: string) => void }) {
  const [draft, setDraft] = useState(value);
  const last = useRef(value);
  const callback = useRef(onCommit);
  callback.current = onCommit;
  useEffect(() => {
    if (value === last.current) return;
    last.current = value;
    setDraft(value);
  }, [value]);
  useEffect(() => {
    if (draft === last.current) return;
    const delay = setTimeout(() => {
      last.current = draft;
      callback.current(draft);
    }, 240);
    return () => clearTimeout(delay);
  }, [draft]);
  return (
    <input type="search" aria-label="Search tag, attribute or value" placeholder="Search tag, attribute or value…"
      value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={200}
      className="flex-1 h-[36px] min-w-0 rounded-[var(--pf-radius-control)] border border-border bg-panel px-3 text-workspace-caption text-ink focus-visible:ring-2 focus-visible:ring-ring" />
  );
}

function CandidateCard({ candidate, expanded, browser, highlighted, onSelect, onLocate, onOwner }: {
  candidate: Candidate; expanded: boolean; browser: Browser; highlighted: boolean;
  onSelect: () => void; onLocate: (id: string) => void; onOwner?: (id: string) => void;
}) {
  const attribute = candidate.kind === "ATTRIBUTE" ? candidate : null;
  const title = candidate.kind === "EQUIPMENT" ? candidate.display_name : candidate.attribute_display_name;
  const summaryValue = attribute ? attributeSummaryValue(attribute) : null;
  const locationIndex = Math.max(0, candidate.evidence_ids.indexOf(browser.selectedFragment ?? ""));
  return (
    <article className={card}>
      <button type="button" aria-expanded={expanded} onClick={onSelect}
        className="flex w-full items-start justify-between gap-2 px-3 py-2 text-left text-workspace-label text-ink hover:bg-soft">
        <span className="min-w-0 break-words">
          <strong className="block">{candidate.kind === "EQUIPMENT" ? "Locate equipment" : title}</strong>
          {candidate.kind === "EQUIPMENT" && candidate.tag !== null &&
            <span className="block text-workspace-caption text-muted">{candidate.registry_display_name}</span>}
          {attribute && <span className="block text-workspace-caption text-muted">
            {summaryValue}
            {attribute.origin !== "EXTRACTED" && ` · ${readableKey(attribute.origin)}`}
            {attribute.owner_mode !== "INDIVIDUAL" && ` · ${readableKey(attribute.owner_mode)}`}
            {attribute.disposition !== "SPECIFIED" && ` · ${readableKey(attribute.disposition)}`}
            {attribute.condition && <span className="block">{attribute.condition}</span>}
          </span>}
        </span>
        {attribute?.normalization === "UNRESOLVED" && <StatusChip tone="yellow">Unresolved</StatusChip>}
      </button>
      {expanded && (
        <div className="space-y-2 border-t border-border p-3 text-workspace-caption text-muted">
          {attribute && <>
            {attribute.source && <p className="break-words">
              {attribute.source.kind === "LITERAL" ? "Reported source expression" : "Depicted source"}
              {" "}<strong className="whitespace-pre-wrap">{attribute.source.expression}</strong>
            </p>}
            <details>
              <summary className="cursor-pointer font-semibold">Provenance and technical details</summary>
              {attribute.proposal && <p>Proposed value <strong>{String(attribute.proposal.value)} {attribute.proposal.unit}</strong></p>}
              {attribute.canonical_value && <p>Normalized proposal <strong>{String(attribute.canonical_value.value)} {attribute.canonical_value.unit}</strong></p>}
              <p>Disposition <strong>{readableKey(attribute.disposition)}</strong></p>
              {attribute.condition && <p>Condition <strong>{attribute.condition}</strong></p>}
              {attribute.rationale && <p>Rationale <strong>{attribute.rationale}</strong></p>}
              {!!attribute.inputs.length && <ol className="list-decimal pl-4" aria-label="Calculation inputs">
                {attribute.inputs.map((input, index) => <li key={index}>
                  {input.name}: {String(input.value)} {input.unit} · {readableKey(input.origin)}{input.uncertain ? " · Uncertain" : ""}
                </li>)}
              </ol>}
              <p>Source corroboration <strong>{valueSourceSupportLabel[attribute.source_support]}</strong></p>
              <p>Proposed ownership <strong>{readableKey(attribute.owner_mode)}</strong></p>
              {!!attribute.proposed_owners.length && <ul aria-label="Proposed equipment">
                {attribute.proposed_owners.map((owner) => <li key={owner.equipment_id}>
                  <button type="button" className={docButtonClass("ghost", "tiny")} onClick={() => onOwner?.(owner.equipment_id)}>{owner.local_ref}</button>
                </li>)}
              </ul>}
              <p>{attribute.reconciliation_eligibility === "RECONCILIATION_ELIGIBLE" ? "Candidate for reconciliation" : "Review context"}</p>
              {!!attribute.review_reasons.length && <p>{attribute.review_reasons.map(readableKey).join(" · ")}</p>}
              {attribute.locator_overflow ? <p>{attribute.locator_count} reported locations exceeded the evidence limit.</p>
                : !candidate.evidence_ids.length && <p>No usable source location was reported.</p>}
              {!!attribute.support_trace?.competing_refs.length && <p>Possible competing assertions {attribute.support_trace.competing_refs.join(", ")}</p>}
            </details>
          </>}
          {!browser.invalidFragment && candidate.evidence_ids.length > 1 && <div className="flex items-center gap-2" aria-label="Evidence locations">
            <button type="button" aria-label="Previous location" className={docButtonClass("tiny")}
              disabled={locationIndex <= 0} onClick={() => onLocate(candidate.evidence_ids[locationIndex - 1])}><ChevronLeft /></button>
            <span>Location {locationIndex + 1}/{candidate.evidence_ids.length}</span>
            <button type="button" aria-label="Next location" className={docButtonClass("tiny")}
              disabled={locationIndex >= candidate.evidence_ids.length - 1} onClick={() => onLocate(candidate.evidence_ids[locationIndex + 1])}><ChevronRight /></button>
          </div>}
          {browser.invalidFragment && <PanelMessage error>The selected location is unavailable for this assertion.</PanelMessage>}
          {!browser.invalidFragment && !!candidate.evidence_ids.length && <ol className="m-0 list-none space-y-2 p-0" aria-label="Evidence fragments">
            {candidate.evidence_ids.map((id, index) => {
              if (index !== locationIndex) return null;
              const result = browser.source;
              return (
                <li key={id} className={cn(card, "p-2")}>
                  {result?.data ? <EvidenceFragment fragment={result.data}
                    active={browser.selectedFragment ? browser.selectedFragment === id : index === 0}
                    highlighted={highlighted} locate={() => onLocate(id)} />
                    : result?.error ? <PanelMessage error retry={() => void result.refetch()}>Pinned source unavailable.</PanelMessage>
                    : <p role="status">Loading evidence…</p>}
                </li>
              );
            })}
          </ol>}
        </div>
      )}
    </article>
  );
}

function EvidenceFragment({ fragment, active, highlighted, locate }: {
  fragment: EvidenceDetail; active: boolean; highlighted: boolean; locate: () => void;
}) {
  const label = fragment.localization === "VISUAL_REPORTED" ? "Approximate visual region"
    : fragment.localization === "PAGE_REPORTED" ? "Reported page context"
    : "Unresolved · page context";
  return (
    <>
      <strong>{fragment.input_ordinal ? `Calculation input ${fragment.input_ordinal}` : readableKey(fragment.role)} · {label}</strong>
      {fragment.localization === "PAGE_REPORTED" && <p className="break-words">{fragment.page_basis}</p>}
      {fragment.localization === "UNRESOLVED" && <p>{({
        MISSING_TYPE_LOCATION: "No equipment type location was reported.",
        MISSING_TAG_LOCATION: "No tag location was reported.",
        INVALID_RECOGNITION_LOCATOR: "The reported location could not be used.",
      } as Record<string, string>)[fragment.reason_code] ?? readableKey(fragment.reason_code)}</p>}
      <button type="button" aria-pressed={active} onClick={locate} className={docButtonClass("ghost", "tiny")}>
        {active && highlighted ? "Showing source region" : "Show on pinned page"}
      </button>
    </>
  );
}
