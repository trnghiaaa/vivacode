import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * Authorship colours: one per team member in roster order (author-1 … 4),
 * repeating for a fifth member. Used by the ownership bars in the file tree,
 * the code gutter and the legend on L8.
 */
const authorClasses = ["bg-author-1", "bg-author-2", "bg-author-3", "bg-author-4"] as const;

export function authorColorClass(index: number): string {
  return authorClasses[((index % authorClasses.length) + authorClasses.length) % authorClasses.length]!;
}

export type OwnershipShare = { name: string; initial: string; percent: number; index: number };

/* A 6px bar split by share, 2px gaps: "A 70%, D 22%, B 8%". */
export function OwnershipBar({ shares, className }: { shares: OwnershipShare[]; className?: string }) {
  const t = useTranslations("review");
  const text = shares.map((s) => `${s.initial} ${Math.round(s.percent)}%`).join(", ");
  return (
    <span role="img" aria-label={t("ownership", { shares: text })} className={cn("flex gap-0.5", className)}>
      {shares.map((s) => (
        <span
          key={s.name}
          title={`${s.name} ${Math.round(s.percent)}%`}
          className={cn("h-1.5", authorColorClass(s.index))}
          style={{ width: `${s.percent}%` }}
        />
      ))}
    </span>
  );
}

/* Legend swatch: a 10px square and the name. */
export function AuthorSwatch({ name, index }: { name: string; index: number }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden="true" className={cn("size-2.5", authorColorClass(index))} />
      {name}
    </span>
  );
}
