"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { docButtonClass, DocumentsDialog } from "@/components/documents-ui";
import { AsyncState } from "@/components/ui/async-state";
import { KeyValueList } from "@/components/ui/key-value-list";
import { apiErrorOf } from "@/lib/api";
import {
  getOperationSources, pageRanges, parseExtractionPages, previewExtractionOperation,
  startExtractionOperation, type ExtractionMode, type ExtractionSelection,
  type RevisionScope, type SkippedSource,
} from "@/lib/extraction-operations";
import { keys } from "@/lib/query-keys";

export type ExtractionLaunch = {
  documentIds: string[];
  skipped?: SkippedSource[];
  mode?: ExtractionMode;
  sourceVersion?: string;
  initialPages?: string;
};

type Receipt = { selection: ExtractionSelection; hash: string; key: string };
const surface = "rounded-[var(--pf-radius-control)] border border-border p-3";
const note = "text-workspace-caption text-muted";

export function StartExtractionDialog({ scope, launch, onClose, onStarted }: {
  scope: RevisionScope; launch: ExtractionLaunch; onClose: () => void;
  onStarted: (id: string, documentId: string) => void;
}) {
  const instance = useId();
  const mode = launch.mode ?? "ensure";
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [budgetDraft, setBudgetDraft] = useState<string | null>(null);
  const [consentHash, setConsentHash] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const submitting = useRef(false);
  const base = keys.extraction(scope.projectId, scope.revisionId);
  const sources = useQuery({
    queryKey: [...base, "launch-sources", instance, launch.documentIds],
    queryFn: ({ signal }) => getOperationSources(scope, launch.documentIds, signal),
    retry: 1,
  });
  const options = sources.data;
  const budget = budgetDraft ?? options?.suggested_ceiling_usd ?? "";
  const budgetValid = /^\d{1,6}(?:\.\d{1,8})?$/.test(budget) && Number(budget) > 0;
  const excluded = [...(launch.skipped ?? [])];
  const rows = (options?.items ?? []).flatMap((source) => {
    if (source.error || !source.processing_run_id ||
        (launch.sourceVersion && source.processing_run_id !== launch.sourceVersion)) {
      excluded.push({
        id: source.revision_document_id, name: source.filename ?? "Source",
        reason: source.error ?? "The original processing source is unavailable for this selection.",
      });
      return [];
    }
    const initial = source.available_pages;
    const range = drafts[source.revision_document_id] ?? launch.initialPages ?? pageRanges(initial);
    const parsed = parseExtractionPages(range, initial, initial.length);
    return [{ source, range, parsed }];
  });
  const limitError = options?.read_only ? "This revision is read-only."
    : options && rows.length > options.max_documents ? `Select at most ${options.max_documents} documents.` : null;
  const selection: ExtractionSelection | null = rows.length && !limitError && rows.every((row) => !row.parsed.error) && budgetValid
    ? { ceiling_usd: budget, documents: rows.map(({ source, parsed }) => ({
      revision_document_id: source.revision_document_id,
      pages: parsed.pages!.length === source.available_pages.length ? null : parsed.pages!,
    })) } : null;
  const serialized = selection ? JSON.stringify(selection) : null;
  const [debounced, setDebounced] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(serialized), 200);
    return () => window.clearTimeout(timer);
  }, [serialized]);
  const preview = useQuery({
    queryKey: [...base, "launch-preview", instance, debounced],
    queryFn: ({ signal }) => previewExtractionOperation(scope, JSON.parse(debounced!), signal),
    enabled: !!serialized && serialized === debounced && !receipt,
    refetchOnWindowFocus: false,
    retry: 1,
  });
  const plan = serialized && serialized === debounced ? preview.data : undefined;
  const documentPlan = plan;
  const expiry = plan?.review_expires_at;
  const refresh = preview.refetch;
  useEffect(() => {
    if (!expiry || receipt) return;
    const timer = window.setTimeout(() => {
      setConsentHash(null);
      void refresh();
    }, Math.min(2_147_483_647, Math.max(0, Date.parse(expiry) - Date.now())));
    return () => window.clearTimeout(timer);
  }, [expiry, receipt, refresh]);
  const hash = plan?.review_hash;
  const reviewed = !!hash && !!expiry && Date.parse(expiry) > Date.now() &&
    !!documentPlan?.documents.some((item) => !item.hold_reason) &&
    !preview.isFetching && !preview.isError;
  const consent = !!hash && hash === consentHash && reviewed;
  const locked = sending || !!receipt;

  function changeRange(id: string, value: string) {
    setConsentHash(null);
    setError(null);
    setDrafts((draft) => ({ ...draft, [id]: value }));
  }

  async function submit() {
    if (submitting.current || (!receipt && (!selection || !hash || !consent ||
        !expiry || Date.parse(expiry) <= Date.now()))) return;
    const request = receipt ?? { selection: selection!, hash: hash!, key: crypto.randomUUID() };
    submitting.current = true;
    setSending(true);
    setError(null);
    try {
      const { id } = await startExtractionOperation(scope, request.selection, request.hash, request.key);
      onStarted(id, request.selection.documents[0].revision_document_id);
    } catch (error) {
      const failure = apiErrorOf(error);
      if (failure.status === null || failure.status >= 500) {
        setReceipt(request);
        setError("The server outcome is unknown. Check submission using the same request before changing the plan.");
      } else {
        setReceipt(null);
        setConsentHash(null);
        setError(failure.detail);
        void preview.refetch();
      }
    } finally {
      submitting.current = false;
      setSending(false);
    }
  }

  const recipients = [...new Set(Object.values(documentPlan?.stages ?? {})
    .map((stage) => stage.provider === "openai" ? "OpenAI" : stage.provider))].join(" and ") || "OpenAI";

  return (
    <DocumentsDialog title={mode === "reextract" ? "Re-extract document" : "Start extraction"}
      description={`${rows.length} eligible ${rows.length === 1 ? "document" : "documents"} · Equipment recognition and attribute extraction`}
      closeLabel="Close extraction dialog" restoreFocus className="max-w-[690px]"
      onClose={() => { if (!locked) onClose(); }}
      footer={<div className="flex w-full justify-end gap-2">
        <button type="button" className={docButtonClass()} onClick={onClose} disabled={locked}>Cancel</button>
        <button type="button" className={docButtonClass("primary")} disabled={sending || (!receipt && !consent)}
          onClick={() => void submit()}>{sending ? "Submitting…" : receipt ? "Check submission" : "Start extraction"}</button>
      </div>}>
      <div className="space-y-3">
        <AsyncState pending={sources.isPending} error={sources.error} retry={sources.refetch} />
        {excluded.length > 0 && <div className={`${surface} bg-soft ${note}`}>
          <strong className="text-ink">{excluded.length} {excluded.length === 1 ? "document excluded" : "documents excluded"}</strong>
          <ul className="m-0 pl-4">{excluded.map(({ id, name, reason }) =>
            <li key={id}>{name} · {reason}</li>)}</ul>
        </div>}
        {rows.length > 0 && <>
          <p className={`m-0 ${note}`}>Recognition uses the whole document by default. You can choose a page subset. PowerForge automatically extracts attributes from the pages associated with each eligible equipment item.</p>
        </>}
        {rows.map(({ source, range, parsed }) => (
          <div key={source.revision_document_id} className={`${surface} flex flex-wrap items-center justify-between gap-3 py-4`}>
            <div className="min-w-0">
              <strong className="block break-words text-workspace-label">{source.filename}</strong>
              <span className={note}>{source.available_pages.length} available pages</span>
            </div>
            <div className="w-[155px] max-sm:w-full">
              <div className={`mb-1 flex items-center justify-between font-semibold ${note}`}>
                <label htmlFor={`${instance}-${source.revision_document_id}`}>Recognition pages</label>
                {source.available_pages.length > 1 && <button type="button" className={docButtonClass("ghost", "tiny")} disabled={locked}
                  onClick={() => changeRange(source.revision_document_id, pageRanges(source.available_pages))}>All pages</button>}
              </div>
              <input id={`${instance}-${source.revision_document_id}`} className="h-9 w-full rounded-md border border-border bg-panel px-2 text-workspace-caption text-ink"
                aria-label={`Pages for ${source.filename}`} aria-invalid={!!parsed.error}
                value={range} readOnly={source.available_pages.length === 1} disabled={locked}
                onChange={(event) => changeRange(source.revision_document_id, event.target.value)} />
            </div>
            {parsed.error && <p role="alert" className="m-0 w-full text-workspace-caption text-danger">{parsed.error}</p>}
          </div>
        ))}
        {limitError && <p role="alert" className="text-workspace-caption text-danger">{limitError}</p>}
        {rows.length > 0 && <div className={`${surface} flex flex-wrap items-center gap-3`}>
          <label className="text-workspace-label font-semibold" htmlFor={`${instance}-budget`}>Spending ceiling (USD)</label>
          <input id={`${instance}-budget`} inputMode="decimal" value={budget} disabled={locked} aria-invalid={!budgetValid}
            className="h-9 w-24 rounded-md border border-border bg-panel px-2 text-workspace-caption"
            onChange={(event) => { setBudgetDraft(event.target.value); setConsentHash(null); setError(null); }} />
          <span className={note}>{options?.suggested_ceiling_usd && `Suggested starting ceiling USD ${options.suggested_ceiling_usd}. `}
            Stage 2 volume becomes known after recognition.</span>
          {!budgetValid && <p role="alert" className="m-0 text-workspace-caption text-danger">Enter a positive USD amount.</p>}
        </div>}
        <AsyncState pending={!!selection && !receipt && (!plan || preview.isFetching) && !preview.isError}
          error={serialized === debounced ? preview.error : null} retry={preview.refetch} />
        {documentPlan && <div className={`${surface} space-y-2.5 bg-canvas ${note}`}>
          <strong>Extraction summary</strong>
          <KeyValueList items={[
            ...(documentPlan.stages ? Object.entries(documentPlan.stages).map(([key, stage]): [string, string] => [
              key === "EQUIPMENT_RECOGNITION" ? "Stage 1 model" : "Stage 2 model",
              `${stage.model} · ${stage.reasoning_effort}`,
            ]) : [["Model", documentPlan.profile.model] as [string, string]]),
            ["Spending ceiling", `USD ${documentPlan.ceiling_usd}`],
            ...(documentPlan.stages ? Object.entries(documentPlan.stages).map(([key, { pricing }]): [string, string] => [
              key === "EQUIPMENT_RECOGNITION" ? "Stage 1 USD / million tokens" : "Stage 2 USD / million tokens",
              `${pricing.input_per_million} input · ${pricing.cached_input_per_million} cached · ${pricing.output_per_million} output`,
            ]) : [["Price per million tokens (USD)", `${documentPlan.pricing.input_per_million} input · ${documentPlan.pricing.cached_input_per_million} cached · ${documentPlan.pricing.output_per_million} output`] as [string, string]]),
          ]} />
          <ul className="m-0 pl-4">{documentPlan.documents.map((item) => <li key={item.revision_document_id}>
            {item.filename} · {item.partial_coverage ? `Recognition pages ${pageRanges(item.pages)} (partial document)` : `All ${item.original_page_count} pages`}
            {item.hold_reason ? ` · Held: ${item.hold_reason.toLowerCase().replaceAll("_", " ")}` :
              ` · Stage 1 can reserve up to USD ${item.stage_1_maximum_usd}`}
          </li>)}</ul>
          <p className="m-0">One authorization covers both stages and exact input counts. Work that exceeds the ceiling is held.</p>
        </div>}
        {rows.length > 0 && <label className={`${surface} flex items-start gap-2 text-workspace-label`}>
          <input type="checkbox" className="mt-1 size-4 shrink-0 accent-accent" disabled={locked || !reviewed}
            checked={consent || !!receipt} onChange={(event) => setConsentHash(event.target.checked ? hash! : null)} />
          <span>{plan?.profile.provider === "fake"
            ? "I authorize the reviewed local test extraction."
            : `I authorize both stages, including exact input counts, and sending selected page images and native text to ${recipients} under the ceiling shown.`}
            {" "}Extracted observations require engineering verification.</span>
        </label>}
        {error && <p role="alert" className="text-workspace-caption text-danger">{error}</p>}
      </div>
    </DocumentsDialog>
  );
}
