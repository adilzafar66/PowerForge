import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function KeyValueList({ items, className, layout = "balanced" }: {
  items: [label: string, value: ReactNode][];
  className?: string;
  layout?: "balanced" | "label-column";
}) {
  const fixedLabel = layout === "label-column";
  return (
    <dl className={cn("m-0 grid text-workspace-caption", fixedLabel
      ? "grid-cols-[110px_1fr] gap-x-2 gap-y-[9px]"
      : "grid-cols-[minmax(0,1fr)_fit-content(49%)] gap-x-3 gap-y-1.5", className)}>
      {items.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted [overflow-wrap:anywhere]">{label}</dt>
          <dd className={cn("m-0 min-w-0 text-ink [overflow-wrap:anywhere]", !fixedLabel && "text-right font-semibold")}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
