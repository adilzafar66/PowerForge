import { ChevronRight } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "@/lib/utils";

export function Disclosure({ label, children, className, ...props }: ComponentProps<"details"> & {
  label: ReactNode;
}) {
  return (
    <details {...props} className={cn("group/disclosure", className)}>
      <summary className="flex w-fit cursor-pointer list-none items-center gap-1 rounded-sm text-workspace-caption font-bold text-accent focus-visible:outline-2 focus-visible:outline-accent [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-3.5 shrink-0 group-open/disclosure:rotate-90" />
        {label}
      </summary>
      {children}
    </details>
  );
}
