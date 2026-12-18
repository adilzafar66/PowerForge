"use client";

import { useState } from "react";
import { apiErrorOf } from "@/lib/api";
import { documentViewerHref } from "@/lib/workspace-navigation";
import { listDocuments, updateDocument, type ClassificationDecision, type RevisionDocument } from "@/lib/documents";
import { docButtonClass, DocumentsDialog } from "@/components/documents-ui";
import { classificationFields } from "@/components/classification-fields";
import { documentNeedsReview } from "@/lib/document-presentation";
import { useQuery } from "@tanstack/react-query";

type ReviewRow = {
  row: RevisionDocument;
  decision: ClassificationDecision;
  prediction: string;
  selected: boolean;
  error?: string;
  saved?: boolean;
};

export function ClassificationReviewDialog({ projectId, revisionId, visibleIds, onClose, onSaved }: {
  projectId: string; revisionId: string; visibleIds: Set<string>;
  onClose: () => void; onSaved: () => void;
}) {
  const query = useQuery({
    queryKey: ["classification-review", projectId, revisionId],
    queryFn: () => listDocuments(projectId, revisionId, { status: "INCLUDED" }),
    staleTime: 0,
  });
  const [draft, setDraft] = useState<ReviewRow[] | null>(null);
  const [saving, setSaving] = useState(false);
  const rows: ReviewRow[] = draft ?? (query.data ?? []).flatMap((row) => {
    const suggestion = row.classification.suggestion;
    if (!suggestion?.decision || row.classification_manually_confirmed || !documentNeedsReview(row)) return [];
    const decision = suggestion.decision;
    const current = row.classification_decision;
    const compatible = current && (["registry_type", "general", "subtype"] as const).every(
      (key) => (current.equipment[key] ?? null) === (decision.equipment[key] ?? null),
    );
    return [{
      row,
      decision: compatible && decision.equipment_tag === null
        ? { ...decision, equipment_tag: current.equipment_tag } : decision,
      prediction: suggestion.prediction_id, selected: false,
    }];
  });
  const selected = rows.filter((item) => item.selected && !item.saved);
  const hidden = selected.filter(({ row }) => !visibleIds.has(row.id)).length;

  function edit(id: string, change: Partial<ReviewRow>) {
    setDraft(rows.map((item) => item.row.id === id ? { ...item, ...change } : item));
  }

  async function confirm() {
    if (saving || !selected.length) return;
    setDraft(rows);
    setSaving(true);
    try {
      // Each save uses its original revision and suggestion; a failed row does not roll back another.
      for (const item of selected) {
        let result: Partial<ReviewRow>;
        try {
          await updateDocument(projectId, revisionId, item.row.id, { classification_decision: {
            expected_decision_revision: item.row.decision_revision ?? 0,
            source_prediction_id: item.prediction,
            decision: item.decision,
            ...(item.row.classification_decision?.equipment_tag && item.decision.equipment_tag === null
              ? { clear_equipment_tag: true } : {}),
          } });
          result = { saved: true, selected: false, error: undefined };
        } catch (error) {
          result = { error: apiErrorOf(error).detail };
        }
        setDraft((current) => current?.map((entry) => entry.row.id === item.row.id
          ? { ...entry, ...result } : entry) ?? null);
      }
    } finally {
      setSaving(false);
      onSaved();
    }
  }

  return <DocumentsDialog title="Review classifications" className="max-w-[1100px]"
    description="Review and confirm suggestions for documents in this revision."
    onClose={() => { if (!saving) onClose(); }}
    footer={<>
      <span role="status">{selected.length} selected{hidden ? ` · ${hidden} outside register filters` : ""}</span>
      <button className={docButtonClass()} type="button" disabled={saving} onClick={onClose}>Close</button>
      <button className={docButtonClass("primary")} type="button" disabled={saving || !selected.length}
        onClick={() => void confirm()}>{saving ? "Saving…" : "Confirm selected"}</button>
    </>}>
    {query.isPending ? <p>Loading suggestions…</p> : query.isError
      ? <p role="alert">Could not load suggestions. <button type="button" onClick={() => void query.refetch()}>Retry</button></p>
      : !rows.length ? <p>No suggestions to review.</p>
      : <div className="max-h-[62vh] overflow-auto"><table className="w-full min-w-[760px] border-collapse text-left text-workspace-label">
        <thead><tr>
          <th scope="col" className="p-2"><input type="checkbox" aria-label="Select all suggestions"
            disabled={saving || rows.every((item) => item.saved)}
            checked={selected.length > 0 && selected.length === rows.filter((item) => !item.saved).length}
            onChange={(event) => setDraft(rows.map((item) => ({ ...item, selected: !item.saved && event.target.checked })))} /></th>
          {["Document name", "Document type", "Equipment classification", "Equipment scope", "Equipment tag"]
            .map((label) => <th className="p-2" scope="col" key={label}>{label}</th>)}
        </tr></thead>
        <tbody>{rows.map((item) => {
          const { row } = item;
          const name = row.document.original_filename;
          return <tr className="border-t border-border" key={row.id}>
            <td className="p-2"><input type="checkbox" aria-label={`Select ${name}`} checked={item.selected}
              disabled={saving || item.saved} onChange={(event) => edit(row.id, { selected: event.target.checked })} /></td>
            <th scope="row" className="max-w-48 p-2 font-normal">
              <a href={documentViewerHref(projectId, revisionId, row.id)} target="_blank" rel="noopener noreferrer"
                aria-label={`Preview ${name} in a new tab`} className="break-words text-accent underline">{name}</a>
              {item.error && <p role="alert" className="text-danger">{item.error}</p>}
              {item.saved && <p className="text-muted">Saved</p>}
            </th>
            {classificationFields(item.decision, (decision) => edit(row.id, { decision }), name)
              .map((field) => <td className="p-2" key={field.key}><fieldset disabled={saving || item.saved}>{field}</fieldset></td>)}
          </tr>;
        })}</tbody>
      </table></div>}
  </DocumentsDialog>;
}
