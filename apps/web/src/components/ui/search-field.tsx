import { Search } from "lucide-react";
import type { KeyboardEventHandler } from "react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export function SearchField({
  value,
  onChange,
  placeholder = "Search…",
  className,
  onKeyDown,
  label = "Search",
  maxLength,
  size = "default",
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  className?: string;
  label?: string;
  maxLength?: number;
  size?: "default" | "compact";
  onKeyDown?: KeyboardEventHandler<HTMLInputElement>;
}) {
  return (
    <div className={cn("relative", className)}>
      <span className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-slate-400">
        <Search aria-hidden className="h-3.5 w-3.5" strokeWidth={1.6} />
      </span>
      <Input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        className={cn("w-full py-2 pr-3 pl-8", size === "compact" ? "h-[37px] min-h-[37px] border-border text-workspace-caption text-ink" : "max-w-72 text-[13px]")}
        aria-label={label}
        maxLength={maxLength}
      />
    </div>
  );
}
