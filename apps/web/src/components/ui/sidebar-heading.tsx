import type { ReactNode } from "react";

export function SidebarHeading({ title, description, count }: {
  title: string;
  description: string;
  count?: ReactNode;
}) {
  return (
    <header className="shrink-0 border-b border-border bg-panel px-5 pt-[19px] pb-[17px]">
      <h2 className="m-0 text-[15px] leading-[1.35] font-bold tracking-[-0.2px] text-ink">{title}</h2>
      <p className="m-0 mt-[5px] text-workspace-caption text-muted">{description}</p>
      {count != null && <p className="m-0 mt-[7px] text-workspace-caption leading-[1.4] font-semibold text-muted tabular-nums">{count}</p>}
    </header>
  );
}
