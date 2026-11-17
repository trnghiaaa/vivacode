import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * VivaProgress: one segment per question in the viva top bar, 200px wide.
 * Asked questions are ink; the current one is ink and taller; the rest are
 * strong-line grey. `current` 0 means the viva has not started.
 */
export function VivaProgress({
  current,
  total,
  label,
  className,
}: {
  current: number;
  total: number;
  /** aria-valuetext; defaults to "Question 3 of 8". */
  label?: string;
  className?: string;
}) {
  const t = useTranslations("viva");
  return (
    <div
      role="progressbar"
      aria-label={t("progress")}
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={current}
      aria-valuetext={label ?? (current > 0 ? t("questionOf", { index: current, total }) : t("notStarted"))}
      className={cn("flex w-50 items-center gap-[3px]", className)}
    >
      {Array.from({ length: total }, (_, i) => {
        const n = i + 1;
        return (
          <span
            key={n}
            className={cn("flex-1", n === current ? "h-1.5" : "h-[3px]", n <= current ? "bg-ink" : "bg-line-strong")}
          />
        );
      })}
    </div>
  );
}
