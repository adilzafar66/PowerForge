import type { ReactNode } from "react";

import { docButtonClass } from "@/components/documents-ui";
import type { ChipTone } from "@/components/documents-ui";
import type { AttributeDefinition } from "@/lib/engineering-model";
import type { BrowserAttribute } from "@/lib/extraction-browser";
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

type AttributeDisplay = Pick<BrowserAttribute, "canonical_value" | "proposal" | "source">;

export function attributeSummaryValue({ canonical_value, proposal, source }: AttributeDisplay) {
  const value = canonical_value ?? proposal;
  return value ? formatValue(value) : source?.expression ?? null;
}

export function attributeBrowserName(
  name: string,
  values: readonly Pick<BrowserAttribute, "canonical_value" | "proposal" | "normalization">[],
  definition?: Pick<AttributeDefinition, "canonical_unit" | "supported_input_units">,
) {
  const suffix = name.match(/\s+\(([^()]+)\)$/);
  if (!suffix || !definition?.canonical_unit || !values.length) return name;

  const units = new Set([definition.canonical_unit, ...definition.supported_input_units]);
  if (!units.has(suffix[1])) return name;
  const allHaveCompatibleUnits = values.every(({ canonical_value, proposal, normalization }) => {
    const unit = (canonical_value ?? proposal)?.unit;
    return normalization === "NORMALIZED" && !!unit && units.has(unit);
  });
  return allHaveCompatibleUnits ? name.slice(0, suffix.index).trimEnd() : name;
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
