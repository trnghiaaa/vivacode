import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

/*
 * The 9px square that marks every state in the design, in one of four forms:
 * - done:    filled ink        (Done, Submitted, Joined, Reviewed)
 * - partial: half-filled ink   (In progress, Paused, Interrupted, Sent, Now)
 * - todo:    strong-line outline (Not started, Declined, Not sent, waiting)
 * - failed:  red ✕            (Failed, Clone failed)
 * The marker never carries meaning alone: it always sits next to a word,
 * or the cell has an aria-label.
 */
export type MarkerState = "done" | "partial" | "todo" | "failed";

export function StatusMarker({ state, className }: { state: MarkerState; className?: string }) {
  if (state === "failed") {
    return (
      <span aria-hidden="true" className={cn("font-bold leading-none text-danger", className)}>
        ✕
      </span>
    );
  }
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-block size-[9px] flex-none",
        state === "done" && "bg-ink",
        state === "partial" && "border-[1.5px] border-ink bg-linear-to-r from-ink from-50% to-transparent to-50%",
        state === "todo" && "border-[1.5px] border-line-strong",
        className,
      )}
    />
  );
}

/* Marker and its word: "■ Submitted", "✕ Failed". */
export function StatusLabel({
  state,
  children,
  className,
}: {
  state: MarkerState;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span className={cn("inline-flex items-center gap-[7px]", state === "failed" ? "text-danger" : "text-ink", className)}>
      <StatusMarker state={state} />
      {children}
    </span>
  );
}

/* The key under a pipeline: Done, In progress, Not started, Failed. */
export function StatusLegend({ className }: { className?: string }) {
  const t = useTranslations("status");
  return (
    <span role="note" aria-label={t("legend")} className={cn("flex flex-wrap gap-4.5 text-13", className)}>
      <StatusLabel state="done">{t("done")}</StatusLabel>
      <StatusLabel state="partial">{t("inProgress")}</StatusLabel>
      <StatusLabel state="todo">{t("notStarted")}</StatusLabel>
      <StatusLabel state="failed">{t("failed")}</StatusLabel>
    </span>
  );
}
