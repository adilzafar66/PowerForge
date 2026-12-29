"use client";

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronLeft, ChevronRight, Focus, Info, Network, Scan } from "lucide-react";

import { formatDateShort } from "@/lib/projects";
import { ClaimEngineeringReview } from "@/components/claim-engineering-review";
import { useExtractionStatuses } from "@/components/document-extraction-panel";
import { attributeBrowserName, attributeSummaryValue, EvidencePagination, extractionWarning, PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { clearEvidenceContext, ExtractionRunHistory } from "@/components/extraction-run-history";
import { docButtonClass, StatusChip } from "@/components/documents-ui";
import { Disclosure } from "@/components/ui/disclosure";
import { KeyValueList } from "@/components/ui/key-value-list";
import { SearchField } from "@/components/ui/search-field";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { SidebarHeading } from "@/components/ui/sidebar-heading";
import { Select } from "@/components/ui/select";
import { apiErrorOf } from "@/lib/api";
import { getEngineeringRegistry } from "@/lib/engineering-model";
import {
  activeExtractionRuns, getEvidence, getGroupCandidates, getGroups, getRunDetail, getRunSources,
  type Candidate, type DocumentScope, type EvidenceDetail, type EvidenceFilters,
  type HistoryRun,
} from "@/lib/extraction";
import { jobInterval } from "@/lib/query-hooks";
import { documentDiagnosticLocations, documentEquipment, filterDocumentEquipment, type BrowserAttribute, type TextLocation } from "@/lib/extraction-browser";
import { pageRanges } from "@/lib/extraction-operations";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import { getDocumentResults, unifiedProfile } from "@/lib/unified-extraction";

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
  const knownRun = [status?.extraction.effective_result, status?.extraction.latest_attempt,
    status?.extraction.previous_populated_result, ...activeExtractionRuns(status)].find((run) => run?.id === runId);
  const profile = useQuery({
    queryKey: [...key, "run", runId],
    queryFn: ({ signal }) => getRunDetail(scope, runId!, signal),
    enabled: active && !!explicitRun && !knownRun,
  });
  const unified = (knownRun?.profile_key ?? profile.data?.run.profile_version) === unifiedProfile;
  const unifiedKey = [...key, "document-results", runId];
  const documentResults = useQuery({
    queryKey: unifiedKey,
    queryFn: ({ signal }) => getDocumentResults(scope, runId!, signal),
    enabled: active && unified && !!runId,
    refetchInterval: ({ state }) => jobInterval(activeExtractionRuns(status).some((run) => run.id === runId), state.fetchFailureCount),
  });
  const history = params.get("evidenceTab") === "history";
  const groupParam = params.get("equipmentGroup") ?? (unified ? params.get("occurrence") : null);
  const groupId = unified ? groupParam && /^[a-f0-9]{64}$/.test(groupParam) ? groupParam : null
    : groupParam === "unassigned" ? groupParam : uuid(groupParam);
  const candidateParam = params.get("candidate") ?? (unified ? params.get("claim") : null);
  const candidateId = unified ? candidateParam : uuid(candidateParam);
  const opened = !!(runId && groupId);
  const sources = useQuery({
    queryKey: [...key, "sources", runId],
    queryFn: ({ signal }) => getRunSources(scope, runId!, signal),
    enabled: active && !!runId && !unified && !profile.isFetching,
  });
  const selection = useQuery({
    queryKey: [...key, "candidate", runId, groupId, candidateId],
    queryFn: ({ signal }) => getGroupCandidates(scope, runId!, groupId!, {}, null, signal, candidateId!),
    enabled: active && opened && !!candidateId && !unified,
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
    enabled: active && opened && !!fragmentId && !unified,
    retry: 1, staleTime: 0, gcTime: 0, refetchOnWindowFocus: false,
  });
  const pinned = binding && source?.data?.page_image_id === binding.page_image_id ? source.data : null;
  const refresh = () => { if (source) void source.refetch(); };
  return {
    key, statuses, status, explicitRun, latest, runId, history, groupId, opened, candidateId,
    candidate, selection, binding, sources, source, selectedFragment, invalidFragment, pinned, refresh,
    unified, documentResults, unifiedKey,
    loading: selection.isFetching || sources.isFetching || !!source?.isFetching || profile.isFetching || (unified && documentResults.isFetching),
  };
}

type Browser = ReturnType<typeof useViewerEvidence>;

export function ExtractionEvidencePanel({
  scope, params, browser, update, page, highlighted, canMutate, onReextract, onLocate,
}: {
  scope: DocumentScope; params: Params; browser: Browser; update: UpdateEvidenceRoute;
  page: number; highlighted: boolean; canMutate: boolean; onLocate: () => void; onReextract: (run: HistoryRun, forceOcrPages: number[]) => void;
}) {
  const run = browser.runId;
  const [visitedHistory, setVisitedHistory] = useState(browser.history);
  if (browser.history && !visitedHistory) setVisitedHistory(true);
  return <>
    <section id="viewer-equipment" role="tabpanel" aria-labelledby="viewer-tab-equipment"
      className={cn("flex min-h-0 flex-1 flex-col overflow-hidden", browser.history && "hidden")}>
      <CandidateBrowser key={run} scope={scope} params={params} browser={browser}
        update={update} page={page} highlighted={highlighted} onLocate={onLocate} canMutate={canMutate} />
    </section>
    <section id="viewer-history" role="tabpanel" aria-labelledby="viewer-tab-history"
      className={cn("min-h-0 flex-1 overflow-auto", !browser.history && "hidden")}>
      {visitedHistory && <ExtractionRunHistory scope={scope} runId={run} update={update} canMutate={canMutate} status={browser.status}
        currentProcessingId={browser.status?.processing_run_id} onReextract={onReextract} />}
    </section>
  </>;
}

function CandidateBrowser({ scope, params, browser, update, page, highlighted, onLocate, canMutate }: {
  scope: DocumentScope; params: Params; browser: Browser; update: UpdateEvidenceRoute;
  page: number; highlighted: boolean; onLocate: () => void; canMutate: boolean;
}) {
  const { key, runId, groupId, opened, status, statuses } = browser;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [closedTypes, setClosedTypes] = useState<Set<string>>(() => new Set());
  const lastRun = status?.extraction.latest_attempt;
  const result = status?.extraction.effective_result;
  const active = activeExtractionRuns(status);
  const document = browser.documentResults.data;
  const directRun = browser.sources.data?.route === "DIRECT";
  const selectedRunEmpty = (runId === result?.id && result?.recognition_empty) ||
    (!!browser.sources.data?.items.length &&
      browser.sources.data.items.every((item) => item.extraction_state === "NO_EQUIPMENT"));
  const selectedDirectEmpty = runId === result?.id && result?.attributes_empty;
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
  // A citation may change the displayed drawing while the filtered list stays anchored.
  const scopePage = Number(params.get("evidencePage")) || page;
  const mapping = params.get("mapping");
  const kind = params.get("kind");
  const search = params.get("search")?.slice(0, 200) ?? "";
  const origins = ["EXTRACTED", "CALCULATED", "INFERRED", ...(browser.unified ? ["UNRESOLVED"] : [])];
  const ownership = ["INDIVIDUAL", "SHARED", ...(browser.unified ? ["GROUP"] : ["UNCERTAIN", "UNASSIGNED"])];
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
    origin: origins.includes(params.get("origin") ?? "") ? params.get("origin")! : undefined,
    owner_mode: ownership.includes(params.get("ownership") ?? "") ? params.get("ownership")! : undefined,
    review_only: params.get("review") === "only" ? true : undefined,
  };
  const cursor = params.get("memberCursor");
  const mayList = !!runId && (!currentOnly || (browser.unified ? !!document?.selected_pages.includes(scopePage) : !!selectedPage));
  const groupsQuery = useInfiniteQuery({
    queryKey: [...key, "groups", runId, filters],
    queryFn: ({ signal, pageParam }) => getGroups(scope, runId!, filters, pageParam, signal),
    enabled: mayList && !browser.unified,
    initialPageParam: params.get("groupCursor"),
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: ({ state }) => jobInterval(active.some((run) => run.id === runId), state.fetchFailureCount),
  });
  const query = useQuery({
    queryKey: [...key, "members", runId, groupId, filters, cursor],
    queryFn: ({ signal }) => getGroupCandidates(scope, runId!, groupId!, filters, cursor, signal),
    enabled: mayList && opened && !browser.unified,
  });
  const registry = useQuery({ queryKey: keys.registry, queryFn: getEngineeringRegistry, enabled: !!runId });
  const documentRows = useMemo(() => document ? documentEquipment(document, registry.data) : undefined, [document, registry.data]);
  const matchedDocumentRows = documentRows ? filterDocumentEquipment(documentRows, filters, currentOnly ? scopePage : undefined) : undefined;
  const groups = matchedDocumentRows && documentRows ? {
    total: matchedDocumentRows.size,
    equipment_total: documentRows.size,
    matching_equipment_total: matchedDocumentRows.size,
    matching_attribute_total: [...matchedDocumentRows.values()].reduce((sum, row) => sum + row.observations.length, 0),
    matching_equipment_by_type: undefined,
  } : groupsQuery.data?.pages[0];
  const groupItems = matchedDocumentRows ? [...matchedDocumentRows.values()].map((row) => row.group)
    : groupsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const types = groupBy(groupItems, (group) => group.registry_type ?? "unassigned");
  const members = query.data;
  const documentMember = groupId ? documentRows?.get(groupId) : undefined;
  const matchedDocumentMember = groupId ? matchedDocumentRows?.get(groupId) : undefined;
  const memberGroup = documentMember?.group ?? members?.group;
  const memberDefinition = registry.data?.equipment_types.find((item) => item.key === memberGroup?.registry_type);
  const selected = browser.candidate;
  const items = members?.items ?? [];
  const candidates = selected && !items.some((item) => item.id === selected.id) ? [selected, ...items] : items;
  const identification = members?.identification;
  const relationshipTooltip = useId();
  const parent = identification?.parent_equipment;
  const reportedParent = documentMember?.subject.parent_assembly?.trim() || identification?.parent_tag?.trim();
  const notes = documentMember?.subject.uncertainties ?? [];
  const position = documentMember?.subject.position?.trim();
  const nameParts = memberGroup?.label.split(" · ") ?? [];
  const tag = memberGroup?.tag?.trim();
  const parentEvidence = identification?.parent_evidence_ids ?? [];
  const identificationEvidence = identification?.evidence_ids.filter((id) => !parentEvidence.includes(id)) ?? [];
  const showIdentificationDetails = identificationEvidence.length !== 1 || browser.invalidFragment
    || browser.source.isError || (browser.source.data && browser.source.data.localization !== "VISUAL_REPORTED");
  const showingParentEvidence = !!identification && identification.id === browser.candidateId
    && parentEvidence.includes(browser.selectedFragment ?? "");
  const equipmentTotal = groups?.equipment_total ?? (browser.latest === runId ? status?.extraction.effective_result?.equipment_count : undefined);
  const constrained = currentOnly || Object.values(filters).some(Boolean);
  const attributes = groupBy<BrowserAttribute>(browser.unified ? matchedDocumentMember?.observations ?? []
    : candidates.filter((item) => item.kind === "ATTRIBUTE"), (item) => item.attribute_key);
  const showingEquipmentLocation = !!documentMember && browser.candidateId === groupId;
  const listRef = useRef<HTMLDivElement>(null);
  const listScroll = useRef(0);
  useEffect(() => {
    const panel = listRef.current;
    if (panel) panel.scrollTop = opened ? 0 : listScroll.current;
  }, [opened]);
  const filter = (patch: Patch) => update({ ...patch, groupCursor: null, memberCursor: null }, "replace");

  function locateDocument(location: TextLocation, candidateId = browser.candidateId) {
    update({
      equipmentGroup: groupId, occurrence: null, candidate: candidateId, claim: null,
      fragment: location.id, page: location.page, evidencePage: currentOnly ? scopePage : null,
    });
  }

  function pick(candidate: BrowserAttribute) {
    if (candidate.document) {
      const locations = candidate.document.locations;
      const location = locations.find((item) => item.page === page) ?? locations[0];
      if (candidate.id !== browser.candidateId && location) {
        locateDocument(location, candidate.id);
      } else {
        update({ equipmentGroup: groupId, occurrence: null, candidate: candidate.id === browser.candidateId ? null : candidate.id,
          claim: null, fragment: null });
      }
      return;
    }
    const nextPage = browser.sources.data?.items.find((item) => item.page_id === candidate.page_id);
    update({
      extractionRun: runId, candidate: browser.candidateId === candidate.id ? null : candidate.id,
      fragment: null, page: nextPage?.page_number ?? page,
    });
  }

  function locateFragment(id: string) {
    update({ fragment: id, page: browser.binding?.page_number ?? page });
    onLocate();
  }

  function locateEquipmentFragment(id: string) {
    if (!identification) return;
    const pinnedPage = browser.sources.data?.items.find((item) => item.page_id === identification.page_id);
    update({ extractionRun: runId, candidate: identification.id, fragment: id, page: pinnedPage?.page_number ?? page });
    onLocate();
  }

  return (
    <>
      <SidebarHeading title="Equipment observations" description={browser.unified ? "Document results · For engineering review"
        : directRun ? "Confirmed equipment · Page-level attributes for review" : "Page-local results · Not engineer-verified"}
        count={groups ? `${constrained ? `${groups.matching_equipment_total} of ${groups.equipment_total}` : groups.equipment_total} equipment · ${groups.matching_attribute_total} attributes`
          : currentOnly && !mayList && equipmentTotal !== undefined ? `0 of ${equipmentTotal} equipment · 0 attributes` : undefined} />
      <div ref={listRef} className="min-h-0 flex-1 space-y-3 overflow-auto px-4 py-3">
        {opened && <div className="flex flex-wrap items-center justify-between gap-2">
          <button type="button" className={docButtonClass("ghost", "tiny")} onClick={() => update({
            equipmentGroup: null, candidate: null, fragment: null, memberCursor: null, page: returnPage, returnPage: null,
            occurrence: null, claim: null, documentLocator: null, evidencePage: null,
          })}><ArrowLeft aria-hidden /> Back to equipment</button>
          {groupId !== "unassigned" && !memberGroup?.confirmed && !directRun && <button type="button" className={docButtonClass("ghost", "tiny")}
            aria-label="Locate equipment"
            disabled={documentMember ? !documentMember.locations.length : !identificationEvidence.length}
            aria-expanded={showingEquipmentLocation || (!!identification && identification.id === browser.candidateId && !showingParentEvidence)}
            onClick={() => documentMember ? locateDocument(documentMember.locations[0], groupId)
              : locateEquipmentFragment(identificationEvidence[0])}><Scan aria-hidden /> Locate</button>}
        </div>}
        {reviewingEarlier && <PanelMessage>
          Previous results{displayDate ? ` · ${formatDateShort(displayDate)}` : ""}
          {document?.selected_pages.length ? ` · Pages ${pageRanges(document.selected_pages)} · Pinned source`
            : browser.sources.data?.items.length ? ` · Pages ${browser.sources.data.items.map((item) => item.page_number).join(", ")} · Pinned source` : ""}
          {browser.explicitRun && browser.latest !== runId && <button type="button" className={docButtonClass("ghost", "tiny")}
            onClick={() => update({ ...clearEvidenceContext, extractionRun: null })}>View latest</button>}
        </PanelMessage>}
        {(selectedRunEmpty || selectedDirectEmpty) && <PanelMessage>
          {selectedDirectEmpty ? "No attributes extracted for the confirmed equipment on the selected pages."
            : "No equipment recognized on the selected pages."}
          {runId === browser.latest && status?.extraction.previous_populated_result && <button type="button"
            className={docButtonClass("ghost", "tiny")} onClick={() => update({
              ...clearEvidenceContext, extractionRun: status.extraction.previous_populated_result!.id,
            })}>View previous populated results</button>}
        </PanelMessage>}
        {directRun && !opened && !!browser.sources.data?.discrepancies?.length && <details className="rounded-md border border-border p-3">
          <summary className="cursor-pointer text-workspace-caption font-semibold text-ink">
            Equipment scope review · {browser.sources.data.discrepancies.length}
          </summary>
          <ul className="m-0 space-y-2 pl-4 pt-2 text-workspace-caption">
            {browser.sources.data.discrepancies.map((issue, index) => <li key={`${issue.page_id}-${index}`}>
              <button type="button" className={docButtonClass("ghost", "tiny")}
                onClick={() => update({ page: issue.page_number, candidate: null, fragment: null })}>Page {issue.page_number}</button>
              {" "}{issue.detail}
            </li>)}
          </ul>
        </details>}
        {statuses.error && <PanelMessage error retry={() => void statuses.refetch()}>{apiErrorOf(statuses.error).detail}</PanelMessage>}
        {browser.sources.error && <PanelMessage error retry={() => void browser.sources.refetch()}>Pinned run sources are unavailable.</PanelMessage>}
        {browser.unified && browser.documentResults.isError &&
          <PanelMessage error retry={() => void browser.documentResults.refetch()}>{apiErrorOf(browser.documentResults.error).detail}</PanelMessage>}
        {assertionCounts.quarantined > 0 && <PanelMessage>
          Partially validated · {assertionCounts.accepted} of {assertionCounts.received} assertions passed schema validation.
          {" "}{assertionCounts.quarantined} quarantined. See Run Logs.
        </PanelMessage>}
        {!runId && !selectedRunEmpty && !statuses.isPending && <PanelMessage>No published equipment observations. Check Run Logs for extraction progress.</PanelMessage>}
        {!opened && !!runId && <>
          <SegmentedControl label="Page scope" stretch value={currentOnly ? "current" : "all"}
            options={[{ value: "all", label: "All pages" }, { value: "current", label: "Current page" }]}
            onChange={(value) => filter({ pageScope: value === "current" ? "current" : null })} />
          <div className="flex items-stretch gap-[7px]">
            <GroupSearch value={search} onCommit={(value) => filter({ search: value || null })} />
            <button type="button" className={cn(docButtonClass(), "h-[37px] px-[9px]")} aria-expanded={filtersOpen} aria-controls="equipment-filters"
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
              {origins.map((value) => <option key={value} value={value}>{readableKey(value)}</option>)}
            </Select>
            <Select aria-label="Attribute ownership" presentation="workspace" size="sm" value={filters.owner_mode ?? "all"}
              onValueChange={(value) => filter({ ownership: value === "all" ? null : value })}>
              <option value="all">All ownership</option>
              {ownership.map((value) => <option key={value} value={value}>{value === "GROUP" ? "Quantity group" : readableKey(value)}</option>)}
            </Select>
            <button type="button" className={docButtonClass("ghost", "tiny")}
              onClick={() => filter({ equipmentType: null, mapping: null, kind: null, review: null, origin: null, ownership: null })}>Clear filters</button>
          </div>}
        </>}
        {currentOnly && !mayList && runId && (browser.unified ? browser.documentResults.isSuccess : browser.sources.isSuccess) &&
          <PanelMessage>This page is outside the selected run.</PanelMessage>}
        {(browser.unified ? browser.documentResults.isPending : mayList && (opened ? query.isPending : groupsQuery.isPending)) &&
          <p role="status" className="text-workspace-caption text-muted">Loading observations…</p>}
        {(opened ? query.error : groupsQuery.error) && <PanelMessage error retry={() => void (opened ? query : groupsQuery).refetch()}>
          {apiErrorOf(opened ? query.error : groupsQuery.error).detail}
        </PanelMessage>}
        {memberGroup && opened && <div className="min-w-0 [overflow-wrap:anywhere]">
          <p className="m-0 text-workspace-caption text-muted">{documentMember?.equipmentName ?? identification?.registry_display_name ?? memberDefinition?.display_name
            ?? (memberGroup.registry_type ? readableKey(memberGroup.registry_type) : "Unassigned or uncertain ownership")}
            {memberGroup.page_numbers.length > 0 && (documentMember ? ` · ${pagesLabel(memberGroup.page_numbers)}` : ` · Page ${memberGroup.page_numbers.join(", ")}`)}</p>
          <h3 className="m-0 my-1 text-[18px] leading-tight font-bold tracking-tight text-ink">{memberGroup.label}</h3>
          <p className="m-0 text-workspace-caption text-muted">
            {tag && memberGroup.label !== tag && !nameParts.includes(tag) && `${memberGroup.confirmed ? "Confirmed" : "Observed"} tag: ${tag} · `}
            {position && position !== tag && !nameParts.includes(position) && `${position} · `}
            {documentMember?.subject.kind === "group" && documentMember.subject.quantity != null && `Group quantity ${documentMember.subject.quantity} · `}
            {attributeCount(documentMember ? matchedDocumentMember?.observations.length ?? 0 : memberGroup.matching_attribute_count)}
          </p>
        </div>}
        {documentMember && opened && <>
          {documentMember.availability && <p className={cn("m-0 space-x-1 text-workspace-caption [overflow-wrap:anywhere]",
            documentMember.availability.tone === "yellow" ? "text-warning" : "text-muted")}>
            <StatusChip tone={documentMember.availability.tone}>{documentMember.availability.disposition === "held" ? "Held" : "Excluded"}</StatusChip>{" "}
            <span>{documentMember.availability.reason}</span>
          </p>}
          {showingEquipmentLocation && <section aria-label="Equipment identification" className={cn(card, "p-3")}>
            <EvidenceLocations locations={documentMember.locations} browser={browser} highlighted={highlighted}
              onLocate={(id) => locateDocument(documentMember.locations.find((location) => location.id === id)!, groupId)} />
          </section>}
        </>}
        {opened && (parent || reportedParent) &&
          <section aria-label="Parent assembly" className={cn(card, "space-y-1 p-2 [overflow-wrap:anywhere]")}>
            <div className="flex items-center justify-between gap-2">
              <h4 className="m-0 text-workspace-caption font-semibold text-muted">Parent assembly</h4>
              <div className="group relative">
                <button type="button" className={docButtonClass("ghost", "tiny")}
                  aria-label="About this assembly relationship" aria-describedby={relationshipTooltip}>
                  <Info aria-hidden />
                </button>
                <span id={relationshipTooltip} role="tooltip"
                  className="pointer-events-none absolute right-0 top-full z-10 w-48 rounded-[var(--pf-radius-control)] border border-border bg-panel px-2 py-1 text-workspace-caption text-ink opacity-0 group-focus-within:opacity-100 group-hover:opacity-100">
                  AI-reported relationship. Not independently verified.
                </span>
              </div>
            </div>
            {parent ? <button type="button"
              className="flex w-full items-center gap-2 rounded-[var(--pf-radius-control)] px-2 py-1.5 text-left text-ink hover:bg-[var(--pf-surface-subtle)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
              onClick={() => update({ extractionRun: runId, equipmentGroup: parent.id, candidate: null, fragment: null, memberCursor: null })}>
              <Network aria-hidden className="size-4 shrink-0 text-muted" />
              <span className="min-w-0 flex-1">
                <strong className="block text-workspace-label">{parent.tag ?? parent.registry_display_name}</strong>
                {parent.tag && <span className="block text-workspace-caption text-muted">{parent.registry_display_name}</span>}
              </span>
              <ChevronRight aria-hidden className="size-4 shrink-0 text-muted" />
            </button> : <div className="flex items-center gap-2 px-2 py-1.5">
              <Network aria-hidden className="size-4 shrink-0 text-muted" />
              <div className="min-w-0">
                <p className="m-0 text-workspace-label font-semibold text-ink">{reportedParent}</p>
              </div>
            </div>}
            {parentEvidence.length > 0 && <div className="border-t border-border pt-1">
              <button type="button" className={docButtonClass("ghost", "tiny")}
                aria-expanded={showingParentEvidence}
                onClick={() => locateEquipmentFragment((showingParentEvidence ? browser.selectedFragment : null) ?? parentEvidence[0])}>
                <Focus aria-hidden /> Locate relationship evidence
              </button>
            </div>}
            {showingParentEvidence && identification &&
              <EvidenceLocations candidate={identification} evidenceIds={parentEvidence}
                browser={browser} highlighted={highlighted} onLocate={locateEquipmentFragment} relationship />}
          </section>}
        {opened && notes.length > 0 && <Disclosure key={groupId} label={`Notes (${notes.length})`} className={cn(card, "px-3 py-2 [overflow-wrap:anywhere]")}>
          <ul className="m-0 mt-2 list-disc space-y-1 pl-4 text-workspace-caption text-muted">
            {notes.map((note, index) => <li key={index} className="whitespace-pre-wrap">{note}</li>)}
          </ul>
        </Disclosure>}
        {opened && documentMember?.extractionOutcome === "invalid" && <PanelMessage>Attribute extraction failed for this equipment.</PanelMessage>}
        {opened && documentMember?.extractionOutcome === "partial" && <PanelMessage>Some attribute results could not be accepted.</PanelMessage>}
        {opened && documentMember && documentMember.extractionOutcome !== "invalid" && attributes.size === 0 && <PanelMessage>{constrained && documentMember.observations.length
          ? "No attributes match this page or the selected filters." : "No attributes available for this equipment."}</PanelMessage>}
        {!opened && groups && !groupItems.length && !selectedRunEmpty && mayList && <PanelMessage>No observations match these filters.</PanelMessage>}
        {!opened && [...types.entries()].map(([type, entries]) => (
          <details key={type} open={!closedTypes.has(type)} className={cn(card, "group/type overflow-hidden rounded-[9px]")}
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
            <summary className="flex cursor-pointer list-none items-center gap-2 bg-[var(--pf-surface-subtle)] px-[11px] py-2.5 text-workspace-label font-bold text-ink focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent [&::-webkit-details-marker]:hidden">
              <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted group-open/type:rotate-90" />
              {registry.data?.equipment_types.find((item) => item.key === type)?.display_name ??
                (type === "unassigned" ? "Unassigned attributes" : readableKey(type))}
              <span className="ml-auto text-workspace-caption font-semibold text-muted tabular-nums">{type === "unassigned" ? 1
                : browser.unified ? entries.length : groups?.matching_equipment_by_type?.[type]}</span>
            </summary>
            <div className="divide-y divide-border">
              {entries.map((group) => {
                const row = documentRows?.get(group.group_id);
                return <button key={group.group_id} type="button" className="flex w-full items-center justify-between gap-2 px-[11px] py-2.5 text-left hover:bg-soft focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
                onClick={() => {
                  listScroll.current = listRef.current?.scrollTop ?? 0;
                  update({ extractionRun: runId, equipmentGroup: group.group_id, returnPage: page, candidate: null,
                    fragment: null, memberCursor: null, evidencePage: null, occurrence: null, claim: null, documentLocator: null });
                }}>
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                  <strong className="block text-workspace-label">{row ? group.label : group.tag || group.label}</strong>
                  {!!row?.summary.length && <span className="block text-workspace-caption text-muted">{row.summary.join(" · ")}</span>}
                </span>
                {(row?.subject.kind === "group" || row?.availability) &&
                  <span className="shrink-0 text-right text-workspace-caption text-muted">
                    {row.subject.kind === "group" && <span className="block tabular-nums">
                      {row.subject.quantity == null ? "Group" : `Group quantity ${row.subject.quantity}`}
                    </span>}
                    {row.availability && <span className="block font-semibold">{row.availability.disposition === "held" ? "Held" : "Excluded"}</span>}
                  </span>}
                <ChevronRight aria-hidden className="size-4 shrink-0 text-muted" />
                </button>;
              })}
            </div>
          </details>
        ))}
        {!opened && groups && groupItems.length > 0 && <p className="m-0 text-workspace-caption text-muted">Showing {groupItems.length} of {groups.total} matching items</p>}
        {!opened && document && documentRows && (document.unresolved.length > 0 || document.admissions.some((result) => result.diagnostics.length > 0)) &&
          <Disclosure label="Unresolved items and validation issues" className="min-w-0 [overflow-wrap:anywhere]">
            {document.unresolved.map((issue, index) => <p key={index} className="my-2 text-workspace-caption text-muted">{issue}</p>)}
            {document.admissions.flatMap((result) => {
              const locations = documentDiagnosticLocations(result, document.plan, documentRows);
              return result.diagnostics.map((issue, index) => (
                <p key={`${result.work_unit_id}-${index}`} className="my-2 text-workspace-caption text-muted">
                  {[readableKey(result.stage), readableKey(issue.code), ...locations[index]].join(" · ")}
                </p>
              ));
            })}
          </Disclosure>}
        {!opened && groupsQuery.hasNextPage && <button type="button" className={docButtonClass("tiny")}
          disabled={groupsQuery.isFetchingNextPage} onClick={() => void groupsQuery.fetchNextPage()}>
          {groupsQuery.isFetchingNextPage ? "Loading…" : "Load more equipment"}
        </button>}
        {browser.invalidFragment && opened && <button type="button" className={docButtonClass("tiny")} onClick={() => update({ fragment: null })}>Show first location</button>}
        {browser.selection.error && <PanelMessage error retry={() => void browser.selection.refetch()}>The selected candidate is unavailable.</PanelMessage>}
        {opened && identification && identification.id === browser.candidateId && !showingParentEvidence && showIdentificationDetails &&
          <section aria-label="Equipment identification" className={cn(card, "p-3")}>
            <EvidenceLocations candidate={identification} evidenceIds={identificationEvidence} browser={browser} highlighted={highlighted}
              onLocate={locateFragment} />
          </section>}
        {opened && attributes.size > 0 && (
          <section aria-label="Equipment attributes" className="divide-y divide-border overflow-hidden rounded-[9px] border border-border bg-panel">
            {[...attributes.entries()].map(([attributeKey, assertions]) => {
              const grouped = assertions.length > 1;
              const definition = memberDefinition?.attributes.find((item) => item.key === attributeKey);
              const name = attributeBrowserName(assertions[0].attribute_display_name, assertions, definition);
              return <div key={attributeKey} className="divide-y divide-border">
                {grouped && <p className="m-0 bg-[var(--pf-surface-subtle)] px-[11px] py-2 text-workspace-caption font-bold text-ink [overflow-wrap:anywhere]">
                  {name} <span className="ml-1 font-medium text-muted">· {assertions.length} values</span>
                </p>}
                {assertions.map((candidate) => <AttributeRow key={candidate.id} grouped={grouped} name={name} candidate={candidate} expanded={candidate.id === browser.candidateId}
                  browser={browser} highlighted={highlighted} onSelect={() => pick(candidate)}
                  onOwner={(id) => update({
                    equipmentGroup: id, memberCursor: null, fragment: null,
                    candidate: candidate.owner_mode === "UNCERTAIN" ? null : candidate.id,
                  })}
                  onLocate={(id) => candidate.document
                    ? locateDocument(candidate.document.locations.find((location) => location.id === id)!)
                    : locateFragment(id)}>
                  {candidate.document && documentMember && runId && <ClaimEngineeringReview scope={scope} run={runId} queryKey={browser.unifiedKey}
                    claim={candidate.document.claim} member={candidate.document.member}
                    memberNames={candidate.document.claim.members.map((member) => documentRows?.get(member.occurrence_id)?.group.label ?? "Equipment member")}
                    peerClaims={documentMember.observations.flatMap((observation) => observation.document ? [observation.document.claim] : [])}
                    locator={browser.selectedFragment} currentPage={page}
                    locate={(pageNumber, id) => update({ fragment: id, page: pageNumber, evidencePage: currentOnly ? scopePage : null })}
                    canReview={canMutate && !!document?.can_review} pages={documentMember.unitPages} />}
                </AttributeRow>)}
              </div>;
            })}
          </section>
        )}
        {opened && documentMember && attributes.size > 0 && canMutate && document && !document.can_review &&
          <p className="m-0 text-workspace-caption text-muted">An authenticated reviewer is required to save engineering decisions.</p>}
        {opened && members && <p className="m-0 text-workspace-caption text-muted">
          {members.group.confirmed
            ? "Attributes retain their page provenance and require engineering review."
            : "Page-local observations. Equipment identity and conflicting values have yet to be reconciled."}
        </p>}
        {opened && members && <EvidencePagination page={members} onChange={(next) => update({ memberCursor: next })} />}
      </div>
    </>
  );
}

function pagesLabel(pages: number[]) {
  return pages.length ? `${pages.length === 1 ? "Page" : "Pages"} ${pageRanges(pages)}` : "";
}

function attributeCount(count: number) {
  return `${count} ${count === 1 ? "attribute" : "attributes"}`;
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
  return <SearchField value={draft} onChange={setDraft} maxLength={200} size="compact"
    className="min-w-0 flex-1" label="Search tag, attribute or value" placeholder="Search tag, attribute or value…" />;
}

const engineeringWarnings: Readonly<Record<string, string>> = {
  UNIT_MISSING: "No source unit was established.",
  UNIT_UNVERIFIED: "The proposed unit could not be verified.",
  UNIT_AMBIGUOUS: "The source unit is ambiguous.",
  SCALE_UNVERIFIED: "The source scale could not be verified.",
  NUMERIC_OUT_OF_BOUNDS: "The proposed value falls outside the registry bounds.",
  INEXACT_CONVERSION: "The unit conversion could not be represented exactly.",
  UNRESOLVED_DEFINITION: "Registry applicability could not be established.",
};

function AttributeRow({ candidate, name, grouped, expanded, browser, highlighted, onSelect, onLocate, onOwner, children }: {
  candidate: BrowserAttribute; name: string; grouped: boolean; expanded: boolean; browser: Browser; highlighted: boolean;
  onSelect: () => void; onLocate: (id: string) => void; onOwner: (id: string) => void; children?: ReactNode;
}) {
  const a = candidate;
  const ownershipUncertain = a.owner_mode === "UNCERTAIN" || a.owner_mode === "UNASSIGNED";
  const unresolved = a.normalization === "UNRESOLVED";
  const ownership = a.owner_mode === "GROUP" ? "Quantity group" : readableKey(a.owner_mode);
  const reviewed = a.document?.member.effective_disposition;
  const details: Parameters<typeof KeyValueList>[0]["items"] = [
    ["Origin", readableKey(a.origin)],
    ...(a.proposal ? [[a.document ? "Source value" : "Proposed value",
      [a.proposal.value, a.proposal.unit].filter((value) => value != null).join(" ")] as [string, string]] : []),
    [a.document ? "Normalized value" : "Normalized proposal", a.canonical_value ? [a.canonical_value.value, a.canonical_value.unit].filter((value) => value != null).join(" ") : "Unresolved"],
    ["Ownership", ownership],
    ...(a.disposition ? [["Disposition", readableKey(a.disposition)] as [string, string]] : []),
    ...(reviewed ? [["Engineering review", readableKey(reviewed)] as [string, string]] : []),
    ...(a.condition?.trim() ? [["Condition", <span key="condition" className="whitespace-pre-wrap">{a.condition}</span>] as [string, ReactNode]] : []),
  ];
  const qualifiers = [
    a.origin !== "EXTRACTED" && a.origin !== "UNRESOLVED" ? readableKey(a.origin) : null,
    a.owner_mode !== "INDIVIDUAL" ? ownershipUncertain ? `${ownership} owner` : ownership : null,
    a.disposition && a.disposition !== "SPECIFIED" ? readableKey(a.disposition) : null,
    !grouped && a.condition?.trim() ? "Conditional" : null,
    reviewed ? readableKey(reviewed) : null,
  ].filter(Boolean).join(" · ");
  const value = <>
    {attributeSummaryValue(a) ?? "Value unavailable"}
    {unresolved && <span className="mt-1 block text-workspace-caption font-semibold text-warning">Unresolved</span>}
  </>;
  const warnings = (a.review_reasons ?? []).flatMap((reason) => engineeringWarnings[reason] ? [engineeringWarnings[reason]] : []);
  return <article>
    <button type="button" aria-expanded={expanded} onClick={onSelect}
      aria-label={grouped ? `${attributeSummaryValue(a) ?? "Value unavailable"}${a.condition ? `, ${a.condition}` : ""}, ${name}${unresolved ? ", Unresolved" : ""}` : undefined}
      className={cn("flex w-full items-start justify-between gap-3 px-3 py-[11px] text-left text-workspace-label text-ink hover:bg-[var(--pf-surface-subtle)] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent",
        grouped && "pl-6",
        expanded && "bg-[var(--pf-selection-subtle)] shadow-[inset_3px_0_var(--pf-action)]")}>
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        {!grouped && <strong className="block">{name}</strong>}
        {grouped && a.condition?.trim() && <span className="mt-0.5 block whitespace-pre-wrap text-workspace-caption text-muted">{a.condition}</span>}
        {qualifiers && <span className="mt-1 block text-workspace-caption font-semibold text-muted">{qualifiers}</span>}
      </span>
      <span className="min-w-0 max-w-[52%] text-right font-bold [overflow-wrap:anywhere]">{value}</span>
    </button>
    {expanded && <div className="space-y-2.5 border-t border-border bg-[var(--pf-surface-subtle)] px-3 py-[11px] text-workspace-caption text-muted">
      {a.source && <div className="[overflow-wrap:anywhere]">
        <p className="m-0 text-[10px] font-bold tracking-[.5px] uppercase">
          {a.source.kind === "LITERAL" ? "Original source expression" : "Depicted source"}
        </p>
        <p className="m-0 mt-1 font-semibold whitespace-pre-wrap text-ink">{a.source.expression}</p>
      </div>}
      {(ownershipUncertain || unresolved) && <p className={extractionWarning}>
        {unresolved && "No canonical scalar established."}{" "}
        {a.owner_mode === "UNCERTAIN" ? "Owner not established; plausible equipment only."
          : a.owner_mode === "UNASSIGNED" ? "No equipment owner assigned." : null}
      </p>}
      {a.source_support === "TEXT_MISMATCH" && <p className={extractionWarning}>Cited value differs from the reported value.</p>}
      <EvidenceLocations candidate={a} locations={a.document?.locations} browser={browser} highlighted={highlighted} onLocate={onLocate} />
      <Disclosure label="Attribute details">
        <div className="mt-2 space-y-2.5">
          <KeyValueList items={details} />
          {a.rationale && <p className="m-0 [overflow-wrap:anywhere]"><strong>Rationale</strong> {a.rationale}</p>}
          {a.document?.claim.proposal.relationship && <p className="m-0 [overflow-wrap:anywhere]"><strong>Calculation</strong> {a.document.claim.proposal.relationship}</p>}
          {a.document?.claim.proposal.needed_evidence && <p className={extractionWarning}>Needed evidence: {a.document.claim.proposal.needed_evidence}</p>}
          {!!a.inputs.length && <ol className="m-0 list-decimal pl-4 [overflow-wrap:anywhere]" aria-label="Calculation inputs">
            {a.inputs.map((input, index) => <li key={index}>
              {input.name}: {String(input.value)} {input.unit}{input.origin && ` · ${readableKey(input.origin)}`}{input.uncertain ? " · Uncertain" : ""}
            </li>)}
          </ol>}
          {!!a.proposed_owners?.length && <div className="border-t border-border pt-2">
            <p className="m-0 font-semibold">{a.owner_mode === "UNCERTAIN" ? "Possible owners" : "Proposed equipment"}</p>
            <ul className="m-0 flex list-none flex-wrap gap-1 p-0" aria-label="Proposed equipment">
              {a.proposed_owners.map((owner) => <li key={owner.equipment_id}>
                <button type="button" className={docButtonClass("ghost", "tiny")} onClick={() => onOwner(owner.equipment_id)}>
                  {owner.local_ref}<ChevronRight aria-hidden />
                </button>
              </li>)}
            </ul>
          </div>}
          {warnings.map((warning) => <p key={warning} className={extractionWarning}>{warning}</p>)}
          {a.inputs.some((input) => input.uncertain) && <p className={extractionWarning}>The calculation uses uncertain inputs.</p>}
          {!!a.support_trace?.competing_refs.length && <p className="m-0 [overflow-wrap:anywhere]">Possible competing assertions {a.support_trace.competing_refs.join(", ")}</p>}
        </div>
      </Disclosure>
      {children}
    </div>}
  </article>;
}

function EvidenceLocations({ candidate, evidenceIds, locations, browser, highlighted, onLocate, relationship = false }: {
  candidate?: BrowserAttribute | Extract<Candidate, { kind: "EQUIPMENT" }>;
  evidenceIds?: string[]; locations?: TextLocation[]; browser: Browser; highlighted: boolean; onLocate: (id: string) => void; relationship?: boolean;
}) {
  const ids = locations?.map((location) => location.id) ?? evidenceIds ?? candidate?.evidence_ids ?? [];
  const count = ids.length;
  const current = Math.max(0, ids.indexOf(browser.selectedFragment ?? ""));
  const location = locations?.[current];
  const unit = locations ? "location" : "region";
  const source = browser.source;
  const fragment: EvidenceDetail | undefined = locations ? undefined : source.data;
  const showFragmentDetails = fragment && (!relationship || fragment.localization !== "VISUAL_REPORTED");
  if (!locations && browser.invalidFragment) return <PanelMessage error>The selected location is unavailable for this assertion.</PanelMessage>;
  if (!count) return <p className="m-0 text-muted">{candidate?.kind === "ATTRIBUTE" && candidate.locator_overflow
    ? `${candidate.locator_count} reported locations exceeded the evidence limit.` : locations ? "No source location reported." : "No usable source region reported."}</p>;

  return <div className="min-w-0 space-y-2 text-workspace-caption text-muted">
    {(!relationship || count > 1) && <div className={cn("flex flex-wrap items-center gap-1", relationship ? "justify-center" : "justify-between")} aria-label={relationship ? "Relationship evidence locations" : "Evidence locations"}>
      <button type="button" aria-label={`Previous evidence ${unit}`} className={docButtonClass("tiny")}
        disabled={current === 0} onClick={() => onLocate(ids[current - 1])}><ChevronLeft aria-hidden /></button>
      <span className="text-center tabular-nums">{readableKey(unit)} {current + 1} of {count}</span>
      <button type="button" aria-label={`Next evidence ${unit}`} className={docButtonClass("tiny")}
        disabled={current === count - 1} onClick={() => onLocate(ids[current + 1])}><ChevronRight aria-hidden /></button>
      {!relationship && <button type="button" className={docButtonClass("ghost", "tiny")} disabled={!location && !browser.pinned}
        onClick={() => onLocate(ids[current])}>Locate</button>}
    </div>}
    {location && <div className="min-w-0 space-y-1 border-t border-border pt-2 [overflow-wrap:anywhere]">
      <p className="m-0 font-semibold text-ink">Page {location.page}{location.input && ` · Calculation input: ${location.input}`}</p>
      <p className="m-0 whitespace-pre-wrap">{location.anchor}</p>
    </div>}
    {showFragmentDetails && <div className="border-t border-border pt-2 [overflow-wrap:anywhere]">
      {fragment.input_ordinal != null && <p className="m-0 font-semibold text-ink">Calculation input {fragment.input_ordinal}</p>}
      {fragment.localization === "PAGE_REPORTED" && <p className="m-0">
        Reported page context. {fragment.page_basis}
      </p>}
      {fragment.localization === "UNRESOLVED" && <p className="m-0">{({
        MISSING_TYPE_LOCATION: "No equipment type location was reported.",
        MISSING_TAG_LOCATION: "No tag location was reported.",
        INVALID_RECOGNITION_LOCATOR: "The reported location could not be used.",
      } as Record<string, string>)[fragment.reason_code] ?? readableKey(fragment.reason_code)}</p>}
      {!relationship && fragment.localization === "VISUAL_REPORTED" && <p className="m-0">
        {highlighted ? "Reported source region highlighted." : "Reported source region."} Not independently verified.
      </p>}
    </div>}
    {!location && !fragment && (source.error ? <PanelMessage error retry={() => void source.refetch()}>Pinned source unavailable.</PanelMessage>
      : <p role="status" className="m-0">Loading evidence…</p>)}
  </div>;
}
