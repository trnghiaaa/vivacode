import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * Flags are reasons to look, never penalties. Two kinds:
 * - review: "◆ Review", semibold
 * - info:   "○ Info", regular
 */
export type FlagKind = "review" | "info";

export function FlagBadge({ kind, className }: { kind: FlagKind; className?: string }) {
  const t = useTranslations("review");
  return (
    <span className={cn(kind === "review" ? "font-semibold" : "font-normal", className)}>
      {kind === "review" ? t("reviewFlag") : t("infoFlag")}
    </span>
  );
}

/* Counts in a table cell or summary: "◆ 1 · ○ 2". */
export function FlagCount({ review, info, className }: { review: number; info: number; className?: string }) {
  const t = useTranslations("review");
  if (review === 0 && info === 0) return null;
  return (
    <span aria-label={t("flagCounts", { review, info })} className={className}>
      {review > 0 ? <strong className="font-semibold">◆ {review}</strong> : null}
      {review > 0 && info > 0 ? " · " : null}
      {info > 0 ? <>○ {info}</> : null}
    </span>
  );
}

/*
 * One flag in a list: badge and title, what happened, and when or where,
 * with an optional link to its moment ("Go to Question 5").
 */
export function FlagItem({
  kind,
  title,
  description,
  when,
  action,
  className,
}: {
  kind: FlagKind;
  title: React.ReactNode;
  description: React.ReactNode;
  /** "At 06:41, during the answer" or "On Questions 5 and 6". */
  when?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col gap-[3px] border-b border-line py-2.5", className)}>
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
        <FlagBadge kind={kind} />
        <span className="font-semibold">{title}</span>
      </div>
      <span className="text-ink-soft">{description}</span>
      {when || action ? (
        <span className="flex flex-wrap gap-x-3 gap-y-0.5">
          {when ? <span className="text-ink-muted">{when}</span> : null}
          {action}
        </span>
      ) : null}
    </div>
  );
}
