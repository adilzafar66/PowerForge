import { useEffect, useRef, useState, type ReactNode } from "react";

import { docButtonClass } from "@/components/documents-ui";
import type { ChipTone } from "@/components/documents-ui";
import { SearchField } from "@/components/ui/search-field";
import type { Candidate } from "@/lib/extraction";
import { cn } from "@/lib/utils";

const card = "rounded-[var(--pf-radius-control)] border border-border bg-panel";

export const extractionWarning = "m-0 rounded-[var(--pf-radius-control)] border border-warning/25 bg-warning-tint px-3 py-2 text-workspace-caption leading-relaxed text-warning";

export function extractionChipTone(tone: string): ChipTone {
  return tone === "ready" ? "green" : tone === "review" || tone === "failed" ? "yellow"
    : tone === "running" || tone === "pending" ? "blue" : "gray";
}

export function readableKey(value: string) {
  return value.toLowerCase().replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
}

type AttributeDisplay = Pick<Extract<Candidate, { kind: "ATTRIBUTE" }>, "canonical_value" | "proposal" | "source">;

export function attributeSummaryValue({ canonical_value, proposal, source }: AttributeDisplay) {
  const value = canonical_value ?? proposal;
  return value ? formatValue(value) : source?.expression ?? null;
}

function formatValue(value: NonNullable<AttributeDisplay["proposal"]>) {
  return value.unit ? `${String(value.value)} ${value.unit}` : String(value.value);
}

export function PanelMessage({ children, error, retry }: { children: ReactNode; error?: boolean; retry?: () => void }) {
  return (
    <div role={error ? "alert" : undefined} className={cn(card, "p-3 text-workspace-caption leading-relaxed", error ? "text-danger" : "text-muted")}>
      {children}
      {retry && <button type="button" className={cn(docButtonClass("tiny"), "mt-2 flex")} onClick={retry}>Try again</button>}
    </div>
  );
}

export function EvidencePagination({ page, onChange }: {
  page: { total: number; previous_cursor: string | null; next_cursor: string | null };
  onChange: (cursor: string) => void;
}) {
  if (!page.previous_cursor && !page.next_cursor) return null;
  return (
    <nav aria-label="Result pages" className="flex flex-wrap items-center justify-between gap-1.5 text-workspace-caption text-muted">
      <button type="button" className={docButtonClass("tiny")} disabled={!page.previous_cursor} onClick={() => onChange(page.previous_cursor!)}>Previous</button>
      <span>{page.total} results</span>
      <button type="button" className={docButtonClass("tiny")} disabled={!page.next_cursor} onClick={() => onChange(page.next_cursor!)}>Next</button>
    </nav>
  );
}

export function EvidenceSearch({ value, onCommit }: { value: string; onCommit: (value: string) => void }) {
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
