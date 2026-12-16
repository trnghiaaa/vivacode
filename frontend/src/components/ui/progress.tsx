import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * Flat bar: a hairline-coloured track with an ink fill.
 * - size 3px: mic level in the viva answer bar (fill ink-muted)
 * - size 4px: default (assignment progress, answer time, transcript countdown)
 * - size 6px: mic check level, ownership bars
 */
type ProgressProps = Omit<React.ComponentProps<"div">, "children"> & {
  /** 0 to 100 */
  value: number;
  size?: 3 | 4 | 6;
  tone?: "ink" | "muted";
  /** Accessible name. Leave empty only when the bar is aria-hidden. */
  label?: string;
  valueText?: string;
};

const heights = { 3: "h-[3px]", 4: "h-1", 6: "h-1.5" } as const;

function Progress({ value, size = 4, tone = "ink", label, valueText, className, ...props }: ProgressProps) {
  const clamped = Math.max(0, Math.min(100, value));
  const a11y = label
    ? {
        role: "progressbar",
        "aria-label": label,
        "aria-valuemin": 0,
        "aria-valuemax": 100,
        "aria-valuenow": Math.round(clamped),
        "aria-valuetext": valueText,
      }
    : { "aria-hidden": true as const };

  return (
    <div data-slot="progress" className={cn("w-full bg-line", heights[size], className)} {...a11y} {...props}>
      <div className={cn("h-full", tone === "ink" ? "bg-ink" : "bg-ink-muted")} style={{ width: `${clamped}%` }} />
    </div>
  );
}

export { Progress };
