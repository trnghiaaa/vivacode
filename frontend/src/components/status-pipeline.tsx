import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { StatusMarker, type MarkerState } from "@/components/status-marker";

/*
 * StatusPipeline: one team's row of step cells on L2 and L5
 * (Repo added → Analysed → Authors mapped → … → Reviewed).
 * Put StatusPipelineHeader in the table header so the step names line up
 * with the cells, and a StatusLegend above the table.
 */
export type PipelineStepState = "done" | "running" | "failed" | "not_started";

export type PipelineStep = { label: string; state: PipelineStepState };

const toMarker: Record<PipelineStepState, MarkerState> = {
  done: "done",
  running: "partial",
  failed: "failed",
  not_started: "todo",
};

export function StatusPipeline({
  steps,
  error,
  className,
}: {
  steps: PipelineStep[];
  /** Shown under the cells when a step failed: the message and a Retry link. */
  error?: React.ReactNode;
  className?: string;
}) {
  const t = useTranslations("pipeline");
  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <div className="flex border border-line bg-surface">
        {steps.map((step) => (
          <span
            key={step.label}
            role="img"
            aria-label={t("stepState", { step: step.label, state: t(`states.${step.state}`) })}
            className="flex h-6 flex-1 items-center justify-center border-r border-line last:border-r-0"
          >
            <StatusMarker state={toMarker[step.state]} />
          </span>
        ))}
      </div>
      {error ? <span className="text-danger">{error}</span> : null}
    </div>
  );
}

/*
 * Step names above the pipeline cells, for the table header cell. Each name
 * keeps to its cell's width and wraps ("Questions / generated"), so the
 * names line up with the cells below.
 */
export function StatusPipelineHeader({ labels }: { labels: string[] }) {
  return (
    <div className="flex items-end">
      {labels.map((label) => (
        <span key={label} className="min-w-0 flex-1 px-0.5 text-center text-12 leading-[1.25] text-ink-muted">
          {label}
        </span>
      ))}
    </div>
  );
}
