import { cn } from "@/lib/utils";

export type SegmentOption<T extends string> = {
  value: T;
  label: string;
  count?: number;
};

export function SegmentedControl<T extends string>({
  value, presentation = "default", options, onChange, className, label, stretch, tabs,
}: {
  presentation?: "default" | "projects" | "revisions";
  value: T;
  options: SegmentOption<T>[];
  onChange: (value: T) => void;
  className?: string;
  label?: string;
  stretch?: boolean;
  tabs?: { tabPrefix: string; panelPrefix: string };
}) {
  const separate = presentation === "revisions";
  return (
    <div role={tabs ? "tablist" : label ? "group" : undefined} aria-label={label}
      className={cn("flex items-center", separate ? "flex-wrap gap-1.5" :
        "gap-[3px] rounded-[var(--pf-radius-control)] bg-soft p-[3px]",
        !tabs && !stretch && "flex-wrap", className)}>
      {options.map((option, index) => {
        const active = value === option.value;
        return (
          <button key={option.value} type="button" onClick={() => onChange(option.value)}
            role={tabs ? "tab" : undefined}
            id={tabs ? tabs.tabPrefix + option.value : undefined}
            aria-controls={tabs ? tabs.panelPrefix + option.value : undefined}
            aria-selected={tabs ? active : undefined}
            aria-pressed={tabs ? undefined : active}
            tabIndex={tabs ? active ? 0 : -1 : undefined}
            onKeyDown={tabs ? (event) => {
              const length = options.length;
              const next = event.key === "Home" ? 0 : event.key === "End" ? length - 1
                : event.key === "ArrowLeft" ? (index + length - 1) % length
                : event.key === "ArrowRight" ? (index + 1) % length : null;
              if (next === null) return;
              event.preventDefault();
              const button = event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next];
              button?.focus();
              button?.click();
            } : undefined}
            className={cn(
              "min-w-0 cursor-pointer whitespace-nowrap font-bold transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-accent motion-reduce:transition-none",
              stretch && "flex-1",
              separate
                ? "rounded-[var(--pf-radius-sm)] border border-transparent bg-soft px-3 py-2 text-workspace-caption text-muted hover:bg-[var(--pf-tab-hover)]"
                : "rounded-[6px] px-3 py-2 text-[11.5px] leading-[1.3] text-muted hover:text-accent",
              stretch && "px-1",
              active && (separate
                ? "border-[var(--pf-tab-selected-border)] bg-selection text-accent hover:bg-selection"
                : "bg-panel text-accent shadow-workspace-tab"),
            )}>
            {option.label}
            {typeof option.count === "number" && (separate
              ? ` ${option.count}` : <span className="ml-1 font-semibold opacity-75">{option.count}</span>)}
          </button>
        );
      })}
    </div>
  );
}
