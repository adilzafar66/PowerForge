"use client";

import { useState } from "react";
import { useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";

import { docButtonClass, StatusChip } from "@/components/documents-ui";
import { PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import type { UpdateEvidenceRoute } from "@/components/extraction-evidence-panel";
import { Disclosure } from "@/components/ui/disclosure";
import { KeyValueList } from "@/components/ui/key-value-list";
import { SearchField } from "@/components/ui/search-field";
import { SidebarHeading } from "@/components/ui/sidebar-heading";
import { apiErrorOf } from "@/lib/api";
import type { DocumentScope } from "@/lib/extraction";
import { pageRanges } from "@/lib/extraction-operations";
import { formatDateShort } from "@/lib/projects";
import {
  claimKey, getClaimReviews, saveClaimReview, type ClaimMember, type ClaimReview,
  type DocumentResults, type SourceAnchor, type UnifiedClaim, type UnifiedSubject,
} from "@/lib/unified-extraction";

const card = "rounded-[var(--pf-radius-control)] border border-border bg-panel p-3";
const field = "w-full rounded-md border border-border bg-panel px-2 py-1 text-workspace-caption";
const muted = "text-workspace-caption text-muted";

function subjectName(row: UnifiedSubject) {
  return row.tag ?? row.position ?? `${readableKey(row.equipment_type)} · Inventory entry ${row.ordinal + 1}`;
}

function display(value: UnifiedClaim["canonical_value"], unit: string | null) {
  return value == null ? "Unresolved" : [String(value), unit].filter(Boolean).join(" ");
}

export function UnifiedEquipmentEvidence({ scope, run, query, queryKey, params, update, page, canMutate }: {
  scope: DocumentScope; run: string; query: UseQueryResult<DocumentResults>;
  queryKey: readonly unknown[]; params: Pick<URLSearchParams, "get">; update: UpdateEvidenceRoute;
  page: number; canMutate: boolean;
}) {
  const [search, setSearch] = useState("");
  const data = query.data;
  const current = data?.inventory.find((row) => row.occurrence_id === params.get("occurrence"));
  const claims = data?.claims.filter((claim) => claim.members.some((member) => member.occurrence_id === current?.occurrence_id)) ?? [];
  const selected = claims.find((claim) => claimKey(claim) === params.get("claim"));
  const route = data?.plan?.manifest.decisions.find((row) => row.ordinal === current?.ordinal);
  const unit = data?.plan?.manifest.units.find((row) => row.unit.unit_id === route?.unit_id);
  const rows = data?.inventory.filter((row) => [subjectName(row), row.position, row.equipment_type, row.scope, row.parent_assembly]
    .some((value) => value?.toLowerCase().includes(search.trim().toLowerCase()))) ?? [];
  const locate = (pageNumber: number, locator: string) => update({ page: pageNumber, documentLocator: locator });
  return <>
    <SidebarHeading title={current ? "Attributes" : "Equipment"}
      description={current ? subjectName(current) : "Document extraction results"}
      count={data ? `${current ? claims.length : data.inventory.length} ${current ? "assertions" : "inventory rows"}` : undefined} />
    <div className="min-h-0 flex-1 space-y-3 overflow-auto px-4 py-3 text-workspace-caption">
      {query.isPending && <p role="status" className={muted}>Loading extraction results…</p>}
      {query.error && <PanelMessage error retry={() => void query.refetch()}>{apiErrorOf(query.error).detail}</PanelMessage>}
      {!current && data && <>
        <SearchField label="Search equipment" placeholder="Search equipment" value={search} onChange={setSearch} />
        {!rows.length && <PanelMessage>{search ? "No matching equipment." : "No equipment rows are available for this run."}</PanelMessage>}
        {rows.map((row) => {
          const decision = data.plan?.manifest.decisions.find((entry) => entry.ordinal === row.ordinal);
          return <button type="button" key={row.occurrence_id}
            className={`${card} block w-full text-left hover:bg-soft focus-visible:outline-2 focus-visible:outline-accent`}
            onClick={() => update({ occurrence: row.occurrence_id, claim: null, documentLocator: null, page: row.sources[0]?.page ?? page })}>
            <span className="flex items-center justify-between gap-2"><strong className="text-workspace-label">{subjectName(row)}</strong>
              <StatusChip tone={decision?.disposition === "routed" ? "blue" : "gray"}>{readableKey(decision?.disposition ?? row.scope)}</StatusChip></span>
            <span className={muted}>{[readableKey(row.equipment_type), row.kind === "group" ? `Group quantity ${row.quantity ?? "unknown"}` : readableKey(row.kind),
              row.position && row.position !== subjectName(row) ? row.position : null,
              row.sources.length ? `Pages ${pageRanges([...new Set(row.sources.map((item) => item.page))].sort((a, b) => a - b))}` : null,
            ].filter(Boolean).join(" · ")}</span>
          </button>;
        })}
        {(data.unresolved.length > 0 || data.admissions.some((result) => result.diagnostics.length)) && <Disclosure label="Unresolved items and admission issues">
          {data.unresolved.map((issue, index) => <p key={index} className={muted}>{issue}</p>)}
          {data.admissions.flatMap((result) => result.diagnostics.map((issue, index) =>
            <p key={`${result.work_unit_id}-${index}`} className={muted}>{readableKey(result.stage)} · {readableKey(issue.code)}
              {issue.ordinal != null && ` · Entry ${issue.ordinal + 1}`}</p>))}
        </Disclosure>}
      </>}
      {current && <>
        <button type="button" className={docButtonClass("ghost", "tiny")}
          onClick={() => update({ occurrence: null, claim: null, documentLocator: null })}>
          <ArrowLeft className="size-4" aria-hidden /> Equipment
        </button>
        <div className={card}>
          <KeyValueList items={[
            ["Equipment", readableKey(current.equipment_type)],
            ["Tag", current.tag ?? "Unreported"],
            ["Position", current.position ?? "Unreported"],
            ["Reported parent", current.parent_assembly ?? "Unreported"],
            ...(current.kind === "group" ? [["Group quantity", current.quantity ?? "Unresolved"] as [string, string | number]] : []),
            ["Routing", route ? `${readableKey(route.disposition)} · ${readableKey(route.reason)}` : "Awaiting plan"],
            ...(unit ? [["Stage 2 pages", pageRanges(unit.pages)] as [string, string]] : []),
          ]} />
          {current.uncertainties.map((item, index) => <p key={index} className="text-warning">{item}</p>)}
          <Disclosure label="Recognition sources">{current.sources.map((source, id) =>
            <Citation key={id} page={source.page} active={params.get("documentLocator") === `source:${id}` && page === source.page}
              anchor={source.description} onSelect={() => locate(source.page, `source:${id}`)} />)}</Disclosure>
        </div>
        {!claims.length && <PanelMessage>No admitted attribute assertions for this equipment.</PanelMessage>}
        {claims.length > 0 && canMutate && data && !data.can_review &&
          <p className={muted}>An authenticated reviewer is required to save engineering decisions.</p>}
        {claims.map((claim) => {
          const id = claimKey(claim);
          const member = claim.members.find((entry) => entry.occurrence_id === current.occurrence_id)!;
          const expanded = claim === selected;
          return <div className={card} key={id}>
            <button type="button" className="w-full text-left" aria-expanded={expanded}
              onClick={() => update({ claim: expanded ? null : id, documentLocator: null })}>
              <span className="block font-semibold">{readableKey(claim.proposal.attribute)}</span>
              <span className={muted}>{display(claim.proposal.value, claim.proposal.unit)} · {readableKey(claim.proposal.origin)}
                {" · "}{readableKey(member.effective_disposition ?? member.disposition)}</span>
              {claim.proposal.conditions && <span className="block text-muted">{claim.proposal.conditions}</span>}
            </button>
            {expanded && <ClaimDetail scope={scope} run={run} queryKey={queryKey} claim={claim} member={member}
              members={data?.inventory ?? []} peerClaims={claims} currentPage={page} locator={params.get("documentLocator")}
              locate={locate} canReview={canMutate && !!data?.can_review} pages={unit?.pages ?? []} />}
          </div>;
        })}
      </>}
    </div>
  </>;
}

function Citation({ page, anchor, active, onSelect }: { page: number; anchor: string; active: boolean; onSelect: () => void }) {
  return <button type="button" className={`${docButtonClass(active ? "primary" : "tiny", "tiny")} my-1 h-auto max-w-full whitespace-normal text-left`}
    aria-current={active ? "location" : undefined} onClick={onSelect}>Page {page} · {anchor}</button>;
}

function ClaimDetail({ scope, run, queryKey, claim, member, members, peerClaims, currentPage, locator, locate, canReview, pages }: {
  scope: DocumentScope; run: string; queryKey: readonly unknown[]; claim: UnifiedClaim; member: ClaimMember; members: UnifiedSubject[];
  peerClaims: UnifiedClaim[]; currentPage: number; locator: string | null; locate: (page: number, locator: string) => void; canReview: boolean; pages: number[];
}) {
  const [history, setHistory] = useState(false);
  const events = useQuery({
    queryKey: [...queryKey, "reviews", claimKey(claim), member.occurrence_id],
    queryFn: ({ signal }) => getClaimReviews(scope, run, claim, member.occurrence_id, signal),
    enabled: history,
  });
  return <div className="mt-3 space-y-3 border-t border-border pt-3">
    <KeyValueList items={[
      ["Source value", display(claim.proposal.value, claim.proposal.unit)],
      ["Normalized value", display(claim.canonical_value, claim.canonical_unit)],
      ["Basis", claim.proposal.reason],
      ...(claim.proposal.relationship ? [["Calculation", claim.proposal.relationship] as [string, string]] : []),
      ...(claim.proposal.needed_evidence ? [["Needed evidence", claim.proposal.needed_evidence] as [string, string]] : []),
    ]} />
    <div aria-label="Source evidence">
      {claim.citations.map((citation) => {
        const id = `${citation.input_ordinal}:${citation.locator_ordinal}`;
        const input = claim.proposal.inputs?.[citation.input_ordinal - 1];
        return <div key={id}>
          <span className={muted}>{input ? `${input.name} · ${display(input.value, input.unit)}` : "Assertion evidence"}</span>
          <Citation page={citation.page_number} anchor={citation.anchor}
            active={locator === id && currentPage === citation.page_number} onSelect={() => locate(citation.page_number, id)} />
        </div>;
      })}
    </div>
    {claim.members.length > 1 && <PanelMessage>Shared claim for {claim.members.map((entry) => {
      const subject = members.find((row) => row.occurrence_id === entry.occurrence_id);
      return subject ? subjectName(subject) : "Equipment member";
    }).join(", ")}. Review applies to the selected member only.</PanelMessage>}
    {member.reviewed_by && <div className={muted}>
      <strong>Latest review · {member.reviewed_by}</strong>
      <p>{member.review_rationale}</p>
      {member.reviewed_correction && <p>Reviewed correction: {display(member.reviewed_correction.value, member.reviewed_correction.unit)}
        {member.reviewed_correction.conditions && ` · ${member.reviewed_correction.conditions}`}</p>}
      {member.review_evidence?.map((source, index) => <Citation key={index} page={source.page} anchor={source.anchor}
        active={locator === `review:${index}` && currentPage === source.page} onSelect={() => locate(source.page, `review:${index}`)} />)}
      <Disclosure label="Review history" onToggle={(event) => setHistory(event.currentTarget.open)}>
        {events.isPending && <p>Loading reviews…</p>}
        {events.isError && <PanelMessage error retry={() => void events.refetch()}>Review history is unavailable.</PanelMessage>}
        {events.data?.items.map((event) => <div key={event.id} className="my-2 border-t border-border pt-2">
          <strong>{readableKey(event.disposition)} · {event.actor} · {formatDateShort(event.recorded_at, true)}</strong>
          <p>{event.rationale}</p>
          {event.correction && <p>{display(event.correction.value, event.correction.unit)} {event.correction.conditions}</p>}
          {event.evidence.map((source, index) => <Citation key={index} page={source.page} anchor={source.anchor}
            active={locator === `history:${event.id}:${index}` && currentPage === source.page}
            onSelect={() => locate(source.page, `history:${event.id}:${index}`)} />)}
        </div>)}
      </Disclosure>
    </div>}
    {canReview && <Disclosure label="Review this assertion"><ReviewForm scope={scope} run={run} queryKey={queryKey}
      claim={claim} member={member} pages={pages} peerClaims={peerClaims} /></Disclosure>}
  </div>;
}

function ReviewForm({ scope, run, queryKey, claim, member, pages, peerClaims }: {
  scope: DocumentScope; run: string; queryKey: readonly unknown[]; claim: UnifiedClaim; member: ClaimMember;
  pages: number[]; peerClaims: UnifiedClaim[];
}) {
  const client = useQueryClient();
  const [disposition, setDisposition] = useState<ClaimReview["disposition"]>("unresolved");
  const [anchor, setAnchor] = useState("");
  const [selectedPage, setPage] = useState(pages[0] ?? 1);
  const [evidence, setEvidence] = useState<SourceAnchor[]>([]);
  const [rationale, setRationale] = useState("");
  const [correction, setCorrection] = useState("");
  const [unit, setUnit] = useState("");
  const [condition, setCondition] = useState("");
  const [prerequisite, setPrerequisite] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const currentEvidence = anchor.trim() ? [...evidence, { page: selectedPage, anchor: anchor.trim() }] : evidence;
  const bases = peerClaims.filter((item) => item !== claim).flatMap((item) =>
    item.members.filter((entry) => entry.occurrence_id === member.occurrence_id
      && entry.effective_disposition === "supported" && entry.review_id !== null)
      .map((entry) => ({ id: entry.review_id!, label: readableKey(item.proposal.attribute) })));

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setSaved(false); setError(null);
    try {
      await saveClaimReview(scope, run, claim, {
        occurrence_id: member.occurrence_id, expected_review_id: member.review_id, disposition, rationale,
        evidence: currentEvidence,
        ...(disposition === "supported" && prerequisite ? { prerequisites: [Number(prerequisite)] } : {}),
        ...(disposition !== "supported" && (correction.trim() || unit.trim() || condition.trim()) ? {
          correction: { value: correction.trim() || null, unit: unit.trim() || null, conditions: condition.trim() || null },
        } : {}),
      });
      await client.invalidateQueries({ queryKey });
      setSaved(true);
    } catch (failure) { setError(apiErrorOf(failure).detail); }
    finally { setBusy(false); }
  }

  return <form className="space-y-2 pt-2" onSubmit={(event) => void submit(event)}>
    <label className="block">Disposition<select className={field} value={disposition}
      onChange={(event) => setDisposition(event.target.value as ClaimReview["disposition"])}>
      <option value="unresolved">Unresolved</option><option value="withheld">Withheld</option>
      {member.disposition === "proposed" && <option value="supported">Supported</option>}
    </select></label>
    <label className="block">Engineering rationale<textarea className={field} value={rationale} required minLength={3} maxLength={2000}
      onChange={(event) => setRationale(event.target.value)} /></label>
    {evidence.map((source, index) => <div className="flex items-center justify-between gap-2" key={index}>
      <span>Page {source.page} · {source.anchor}</span>
      <button type="button" className={docButtonClass("tiny")} onClick={() => setEvidence(evidence.filter((_, i) => i !== index))}>Remove citation</button>
    </div>)}
    <label className="block">Review evidence page<select className={field} value={selectedPage} onChange={(event) => setPage(Number(event.target.value))}>
      {pages.map((page) => <option key={page} value={page}>{page}</option>)}
    </select></label>
    <label className="block">Review source anchor<input className={field} value={anchor} maxLength={500}
      onChange={(event) => setAnchor(event.target.value)} /></label>
    <button type="button" className={docButtonClass("tiny")} disabled={!anchor.trim() || evidence.length >= 23}
      onClick={() => { setEvidence(currentEvidence); setAnchor(""); }}>Add citation</button>
    {disposition === "supported" && bases.length > 0 && <label className="block">Previously supported basis
      <select className={field} value={prerequisite} onChange={(event) => setPrerequisite(event.target.value)}>
        <option value="">None</option>{bases.map((basis) => <option key={basis.id} value={basis.id}>{basis.label}</option>)}
      </select></label>}
    {disposition !== "supported" && <Disclosure label="Record a correction">
      <label className="block">Corrected value or source expression<input className={field} value={correction} maxLength={1000} onChange={(e) => setCorrection(e.target.value)} /></label>
      <label className="block">Corrected unit<input className={field} value={unit} maxLength={80} onChange={(e) => setUnit(e.target.value)} /></label>
      <label className="block">Corrected conditions<input className={field} value={condition} maxLength={1000} onChange={(e) => setCondition(e.target.value)} /></label>
    </Disclosure>}
    <button type="submit" className={docButtonClass("primary", "tiny")} disabled={busy || (disposition === "supported" && !currentEvidence.length)}>
      {busy ? "Saving…" : "Save engineering review"}</button>
    {error && <p role="alert" className="text-danger">{error}</p>}
    {saved && <p role="status" className={muted}>Engineering review saved.</p>}
  </form>;
}
