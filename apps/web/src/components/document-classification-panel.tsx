"use client";

import { useState, type ReactNode } from "react";
import { CellStateView } from "@/components/document-list";
import { docButtonClass, InspectorSection } from "@/components/documents-ui";
import { classificationCell, hasUnreviewedSuggestion } from "@/lib/document-presentation";
import { classificationEnqueueFailed, classificationErrorLabel, documentTypeLabel, type ClassificationDecision,
  type ClassificationDetail, type DocumentUpdateInput, type RevisionDocument } from "@/lib/documents";
import { apiErrorOf } from "@/lib/api";
import { canReclassifyDocument, canRetryClassification } from "@/components/document-actions";
import { classificationFields, classificationLabels, initialClassification } from "@/components/classification-fields";

export function DocumentClassificationPanel({
  row, detail, canMutate, busy, error, onAccept, onSave, onDirtyChange, onReclassify, onRetry, children,
}: {
  row: RevisionDocument;
  detail: ClassificationDetail | null;
  canMutate: boolean;
  busy: boolean;
  error: string | null;
  onAccept: () => void;
  onSave: (input: DocumentUpdateInput) => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
  onReclassify: () => void;
  onRetry: () => void;
  children?: ReactNode;
}) {
  const [draft, setDraft] = useState<{ decision: ClassificationDecision; revision: number; needsType: boolean } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const suggestion = row.classification.suggestion;
  const reviewed = suggestion != null && !hasUnreviewedSuggestion(row);
  const attempt = detail?.attempt ?? row.classification.attempt;
  const writable = canMutate && row.status === "INCLUDED";
  const confirmed = row.classification_decision;
  function close() { setDraft(null); setSaveError(null); onDirtyChange(false); }
  const queueFailed = classificationEnqueueFailed(attempt);
  const failed = queueFailed || attempt?.status === "FAILED";
  const pending = !queueFailed && (attempt?.status === "PENDING" || attempt?.status === "RUNNING");
  async function save() {
    if (!draft || draft.needsType || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      await onSave({ classification_decision: {
        decision: draft.decision, expected_decision_revision: draft.revision,
      } });
      close();
    } catch (err) { setSaveError(apiErrorOf(err).detail); }
    finally { setSaving(false); }
  }

  return <InspectorSection title="Classification">
    <dl className="m-0 grid gap-2 text-workspace-label">
      <div><dt className="text-muted">Confirmed classification</dt>
        <dd className="m-0">{confirmed ? classificationLabels(confirmed).join(" · ")
          : documentTypeLabel(row.display_document_type ?? row.document_type)}</dd></div>
      <div><dt className="text-muted">AI suggestion</dt><dd className="m-0">
        {suggestion?.decision ? <>
          {classificationLabels(suggestion.decision).join(" · ")}
          {reviewed && <span className="ml-2 text-muted">{suggestion.accepted ? "Accepted" : suggestion.overridden ? "Overridden by manual classification" : "Reviewed with edits"}</span>}
        </> : failed ? "No compatible suggestion"
          : !row.classification.enabled ? "Automatic classification unavailable"
          : pending ? <CellStateView state={classificationCell(row)} /> : "No suggestion"}
        {suggestion?.decision && pending && <span className="ml-2 text-muted">Reclassifying…</span>}
      </dd></div>
    </dl>
    {failed && <p className="text-workspace-caption text-muted">
      {classificationErrorLabel(attempt?.error_code)}
    </p>}
    {children}
    {draft && writable && <form className="mt-3 grid gap-2" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <fieldset disabled={saving} className="grid min-w-0 grid-cols-2 gap-2">
        {classificationFields(draft.decision, (decision) => {
          setDraft((current) => current && { ...current, decision }); onDirtyChange(true);
        }, "", { required: draft.needsType, onSelect: () => {
          setDraft((current) => current && { ...current, needsType: false });
        } }).map((field, index) => <div key={field.key} className="grid min-w-0 gap-1">
          <span className="text-workspace-caption text-muted">{["Document type", "Equipment classification", "Equipment scope", "Equipment tag"][index]}</span>
          {field}
        </div>)}
      </fieldset>
      <div className="flex gap-2">
        <button type="submit" disabled={saving || draft.needsType} className={docButtonClass("primary")}>Save classification</button>
        <button type="button" disabled={saving} className={docButtonClass()} onClick={close}>Cancel</button>
      </div>
    </form>}
    <div className="mt-3 flex flex-wrap gap-2 empty:hidden">
      {writable && !draft && suggestion?.decision && !reviewed && <button type="button"
        className={docButtonClass("tiny", "primary")} disabled={busy} onClick={onAccept}>Accept suggestion</button>}
      {writable && !draft && <button type="button" className={docButtonClass("tiny")} disabled={busy}
        onClick={() => setDraft({ ...initialClassification(row), revision: row.decision_revision ?? 0 })}>Edit classification</button>}
      {canRetryClassification(row) && <button type="button" className={docButtonClass("tiny")}
        onClick={onRetry} disabled={busy}>Retry</button>}
      {canReclassifyDocument(row) && <button type="button" className={docButtonClass("tiny")}
        onClick={onReclassify} disabled={busy}>Reclassify</button>}
    </div>
    {(error || saveError) && <p role="alert" className="text-workspace-caption text-danger">{saveError ?? error}</p>}
  </InspectorSection>;
}
