"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { docButtonClass } from "@/components/documents-ui";
import { PanelMessage, readableKey } from "@/components/extraction-evidence-ui";
import { Disclosure } from "@/components/ui/disclosure";
import { apiErrorOf } from "@/lib/api";
import type { DocumentScope } from "@/lib/extraction";
import { formatDateShort } from "@/lib/projects";
import {
  claimKey, getClaimReviews, saveClaimReview, type ClaimMember, type ClaimReview, type SourceAnchor, type ExtractionClaim,
} from "@/lib/document-extraction";

const field = "w-full rounded-md border border-border bg-panel px-2 py-1 text-workspace-caption";
const muted = "text-workspace-caption text-muted [overflow-wrap:anywhere]";

function display(value: ExtractionClaim["canonical_value"], unit: string | null) {
  return value == null ? "Unresolved" : [String(value), unit].filter(Boolean).join(" ");
}

function Citation({ page, anchor, active, onSelect }: { page: number; anchor: string; active: boolean; onSelect: () => void }) {
  return <button type="button" className={`${docButtonClass(active ? "primary" : "tiny", "tiny")} my-1 h-auto min-w-0 max-w-full whitespace-normal text-left [overflow-wrap:anywhere]`}
    aria-current={active ? "location" : undefined} onClick={onSelect}><span className="min-w-0">Page {page} · {anchor}</span></button>;
}

export function ClaimEngineeringReview({ scope, run, queryKey, claim, member, memberNames, peerClaims, currentPage, locator, locate, canReview, pages }: {
  scope: DocumentScope; run: string; queryKey: readonly unknown[]; claim: ExtractionClaim; member: ClaimMember; memberNames: string[];
  peerClaims: ExtractionClaim[]; currentPage: number; locator: string | null; locate: (page: number, locator: string) => void; canReview: boolean; pages: number[];
}) {
  const [history, setHistory] = useState(false);
  const events = useQuery({
    queryKey: [...queryKey, "reviews", claimKey(claim), member.occurrence_id],
    queryFn: ({ signal }) => getClaimReviews(scope, run, claim, member.occurrence_id, signal),
    enabled: history,
  });
  return <div className="mt-3 space-y-3 border-t border-border pt-3">
    {memberNames.length > 1 && <PanelMessage>Shared value for {memberNames.join(", ")}. Review applies to the selected equipment only.</PanelMessage>}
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
    {canReview && <Disclosure label="Review this value"><ReviewForm scope={scope} run={run} queryKey={queryKey}
      claim={claim} member={member} pages={pages} peerClaims={peerClaims} /></Disclosure>}
  </div>;
}

function ReviewForm({ scope, run, queryKey, claim, member, pages, peerClaims }: {
  scope: DocumentScope; run: string; queryKey: readonly unknown[]; claim: ExtractionClaim; member: ClaimMember;
  pages: number[]; peerClaims: ExtractionClaim[];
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
      <span className="min-w-0 [overflow-wrap:anywhere]">Page {source.page} · {source.anchor}</span>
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
