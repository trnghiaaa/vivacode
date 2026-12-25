import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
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
 * with an optional link to its moment ("Go to Question 5"). A flag marked
 * "not useful" is greyed and says so; `onNotUsefulChange` adds the button that
 * sets or clears the mark.
 */
export function FlagItem({
  kind,
  title,
  description,
  when,
  action,
  notUseful = false,
  onNotUsefulChange,
  className,
}: {
  kind: FlagKind;
  title: string;
  description: React.ReactNode;
  /** "At 06:41, during the answer" or "On Questions 5 and 6". */
  when?: React.ReactNode;
  action?: React.ReactNode;
  notUseful?: boolean;
  /** Left out when the flag can't be marked: an analysis flag, or a reset attempt. */
  onNotUsefulChange?: (value: boolean) => void;
  className?: string;
}) {
  const t = useTranslations("review");
  return (
    <div className={cn("flex flex-col gap-[3px] border-b border-line py-2.5", className)}>
      <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
        <FlagBadge kind={kind} />
        <span className={cn("font-semibold", notUseful && "text-ink-muted")}>{title}</span>
      </div>
      <span className={notUseful ? "text-ink-muted" : "text-ink-soft"}>{description}</span>
      {notUseful ? <span className="text-13 font-semibold">{t("markedNotUseful")}</span> : null}
      {when || action || onNotUsefulChange ? (
        <span className="flex flex-wrap gap-x-3 gap-y-0.5">
          {when ? <span className="text-ink-muted">{when}</span> : null}
          {action}
          {onNotUsefulChange ? (
            <Button
              variant="link"
              // Names the flag, for a screen reader moving from button to button.
              aria-label={t(notUseful ? "clearNotUsefulFor" : "markNotUsefulFor", { title })}
              onClick={() => onNotUsefulChange(!notUseful)}
            >
              {notUseful ? t("clearNotUseful") : t("markNotUseful")}
            </Button>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}
