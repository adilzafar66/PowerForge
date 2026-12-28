"use client";

import { equipmentLabels } from "@/components/classification-fields";
import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { docButtonClass, DocumentsDialog } from "@/components/documents-ui";
import { AsyncState } from "@/components/ui/async-state";
import { KeyValueList } from "@/components/ui/key-value-list";
import { apiErrorOf } from "@/lib/api";
import {
  getOperationSources, pageRanges, parseExtractionPages, previewExtractionOperation,
  routingReasons, startExtractionOperation, type ExtractionMode, type LaunchSelection,
  type RevisionScope, type SkippedSource,
} from "@/lib/extraction-operations";
import { keys } from "@/lib/query-keys";

export type ExtractionLaunch = {
  documentIds: string[];
  skipped?: SkippedSource[];
  mode?: ExtractionMode;
  sourceVersion?: string;
  initialPages?: string;
  forceOcrPages?: number[];
};

type Receipt = { selection: LaunchSelection; hash: string; key: string };
const surface = "rounded-[var(--pf-radius-control)] border border-border p-3";
const note = "text-workspace-caption text-muted";

export function StartExtractionDialog({ scope, launch, onClose, onStarted }: {
  scope: RevisionScope; launch: ExtractionLaunch; onClose: () => void;
  onStarted: (id: string, documentId: string) => void;
}) {
  const instance = useId();
  const [mode, setMode] = useState<ExtractionMode>(launch.mode ?? "ensure");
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
  const unified = options?.workflow === "unified-document-v1";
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
    const max = unified ? source.available_pages.length : options?.max_pages_per_document ?? source.available_pages.length;
    const initial = source.available_pages.slice(0, max);
    const range = drafts[source.revision_document_id] ?? launch.initialPages ?? pageRanges(initial);
    const parsed = parseExtractionPages(range, source.available_pages, max);
    return [{ source, range, parsed, limited: initial.length < source.available_pages.length }];
  });
  const total = rows.reduce((sum, row) => sum + (row.parsed.pages?.length ?? 0), 0);
  const limitError = options?.read_only ? "This revision is read-only."
    : options && rows.length > options.max_documents ? `Select at most ${options.max_documents} documents.`
    : !unified && options?.max_pages != null && total > options.max_pages ? `Select at most ${options.max_pages} pages per operation.` : null;
  const selection: LaunchSelection | null = rows.length && !limitError && rows.every((row) => !row.parsed.error) && (!unified || budgetValid)
    ? unified ? { ceiling_usd: budget, documents: rows.map(({ source, parsed }) => ({
      revision_document_id: source.revision_document_id,
      pages: parsed.pages!.length === source.available_pages.length ? null : parsed.pages!,
    })) }
    : { mode, documents: rows.map(({ source, parsed }) => ({
      revision_document_id: source.revision_document_id, processing_run_id: source.processing_run_id!,
      pages: parsed.pages!, force_ocr_pages: (launch.forceOcrPages ?? []).filter((page) => parsed.pages!.includes(page)),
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
  const documentPlan = plan && "workflow" in plan ? plan : null;
  const legacyPlan = plan && !("workflow" in plan) ? plan : null;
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
    (documentPlan ? documentPlan.documents.some((item) => !item.hold_reason)
      : !!legacyPlan && legacyPlan.errors.length === 0 && legacyPlan.items.every((item) => !item.error)) &&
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

  return (
    <DocumentsDialog title={mode === "reextract" ? "Re-extract document" : "Start extraction"}
      description={`${rows.length} eligible ${rows.length === 1 ? "document" : "documents"} · ${unified ? "Equipment recognition and attribute extraction" : "Page selection"}`}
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
          <p className={`m-0 ${note}`}>{unified
            ? "Recognition uses the whole document by default. You can choose a page subset. PowerForge automatically extracts attributes from the pages associated with each eligible equipment item."
            : "Choose the pages to extract. PowerForge automatically prepares the selected pages, then recognizes equipment."}</p>
          {!unified && <fieldset aria-label="Extraction mode" className="flex flex-wrap gap-x-5 gap-y-2 pt-2 pb-1" disabled={locked}>
            {([
              ["ensure", "Extract / reuse compatible results"],
              ["reextract", "Re-extract (new run)"],
            ] as const).map(([value, label]) => <label key={value} className="flex items-center gap-2 text-workspace-label">
              <input type="radio" name={`${instance}-mode`} className="size-4 accent-accent" checked={mode === value}
                onChange={() => { setConsentHash(null); setError(null); setMode(value); }} />
              {label}
            </label>)}
          </fieldset>}
        </>}
        {rows.map(({ source, range, parsed, limited }) => (
          <div key={source.revision_document_id} className={`${surface} flex flex-wrap items-center justify-between gap-3 py-4`}>
            <div className="min-w-0">
              <strong className="block break-words text-workspace-label">{source.filename}</strong>
              <span className={note}>{source.available_pages.length} available pages</span>
              {limited && !launch.initialPages && drafts[source.revision_document_id] === undefined &&
                <p className={`m-0 ${note}`}>Initially limited to {options!.max_pages_per_document} pages.</p>}
            </div>
            <div className="w-[155px] max-sm:w-full">
              <div className={`mb-1 flex items-center justify-between font-semibold ${note}`}>
                <label htmlFor={`${instance}-${source.revision_document_id}`}>{unified ? "Recognition pages" : "Pages"}</label>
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
        {unified && rows.length > 0 && <div className={`${surface} flex flex-wrap items-center gap-3`}>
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
            ["Model", documentPlan.profile.model],
            ["Spending ceiling", `USD ${documentPlan.ceiling_usd}`],
            ["Price per million tokens (USD)", `${documentPlan.pricing.input_per_million} input · ${documentPlan.pricing.cached_input_per_million} cached · ${documentPlan.pricing.output_per_million} output`],
          ]} />
          <ul className="m-0 pl-4">{documentPlan.documents.map((item) => <li key={item.revision_document_id}>
            {item.filename} · {item.partial_coverage ? `Recognition pages ${pageRanges(item.pages)} (partial document)` : `All ${item.original_page_count} pages`}
            {item.hold_reason ? ` · Held: ${item.hold_reason.toLowerCase().replaceAll("_", " ")}` :
              ` · Stage 1 can reserve up to USD ${item.stage_1_maximum_usd}`}
          </li>)}</ul>
          <p className="m-0">One authorization covers both stages and exact input counts. Work that exceeds the ceiling is held.</p>
        </div>}
        {legacyPlan && <div className={`${surface} space-y-2.5 bg-canvas ${note}`}>
          <div className="flex justify-between gap-2"><strong className="font-semibold">Extraction summary</strong><span>{total} selected pages</span></div>
          <KeyValueList items={[
            ["Document runs", legacyPlan.planned_runs],
            ["First-pass AI calls (up to)", legacyPlan.first_pass_calls ?? "Unavailable"],
            ["Maximum AI calls with retries", legacyPlan.provider_admissions ?? "Unavailable"],
            ["Source preparation", `${legacyPlan.items.flatMap((item) => item.pages).filter((page) => page.reuse_layout).length} ready to reuse`],
          ]} />
          {legacyPlan.items.some((item) => !!item.route) && <ul className="m-0 space-y-2 pl-4">
            {legacyPlan.items.filter((item) => item.route).map((item) => {
              const equipment = item.reviewed_classification ?? item.confirmed_equipment;
              const key = [equipment?.registry_type, equipment?.subtype].filter(Boolean).join("/");
              const type = equipmentLabels[key] ?? (key || undefined);
              const pages = item.selected_page_count ?? item.pages.length;
              const firstPass = item.route === "STANDARD" && item.first_pass_calls != null
                ? `${pages}–${item.first_pass_calls}` : item.first_pass_calls;
              return <li key={item.revision_document_id} className="[overflow-wrap:anywhere]">
                <div>{[item.filename, item.route === "DIRECT" ? "Direct" :
                  item.route === "STANDARD" ? "Standard" : "Deferred", equipment?.tag, type].filter(Boolean).join(" · ")}</div>
                {item.routing_reason && <div>{routingReasons[item.routing_reason]}</div>}
                <div>{pages} {pages === 1 ? "page" : "pages"}{firstPass != null &&
                  ` · ${firstPass} first-pass AI calls · Maximum ${item.maximum_provider_admissions} with retries`}</div>
              </li>;
            })}
          </ul>}
          <p className="m-0">Source preparation is automatic. {legacyPlan.items.some((item) => item.route === "DIRECT")
            ? "Direct runs attribute extraction for the confirmed equipment on each selected page. Standard runs attribute extraction after eligible recognition."
            : "Attribute extraction runs only for pages with eligible recognized equipment."} Actual OpenAI costs depend on usage and server budgets apply. {mode === "reextract" ? "A new run may incur additional charges." : "Compatible results may be reused."}</p>
          {[...new Set([...legacyPlan.errors, ...legacyPlan.items.flatMap((item) => item.error ? [item.error] : [])])].map(
            (message) => <p role="alert" key={message} className="mb-0 text-danger">{message}</p>,
          )}
        </div>}
        {rows.length > 0 && <label className={`${surface} flex items-start gap-2 text-workspace-label`}>
          <input type="checkbox" className="mt-1 size-4 shrink-0 accent-accent" disabled={locked || !reviewed}
            checked={consent || !!receipt} onChange={(event) => setConsentHash(event.target.checked ? hash! : null)} />
          <span>{plan?.profile.provider === "fake"
            ? "I authorize the reviewed local test extraction."
            : unified ? "I authorize both stages, including exact input counts, and sending selected page images and native text to OpenAI under the ceiling shown." :
              "I authorize sending the selected source page images and applicable engineering context to OpenAI for extraction."}
            {" "}Extracted observations require engineering verification.</span>
        </label>}
        {error && <p role="alert" className="text-workspace-caption text-danger">{error}</p>}
      </div>
    </DocumentsDialog>
  );
}
