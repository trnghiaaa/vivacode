import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * Radio groups as drawn: a fieldset with a semibold legend, native 16px radios
 * with the ink accent, and an optional grey description under each option
 * (Data mode: "Real students" / "Demo").
 */
type RadioGroupProps = React.ComponentProps<"fieldset"> & {
  legend?: React.ReactNode;
  /** "column" stacks the options (data mode); "row" puts them side by side (reset reason). */
  direction?: "column" | "row";
};

function RadioGroup({ legend, direction = "column", className, children, ...props }: RadioGroupProps) {
  return (
    <fieldset data-slot="radio-group" className={cn("m-0 border-0 p-0", className)} {...props}>
      {legend ? <legend className="mb-2 font-semibold">{legend}</legend> : null}
      <div className={cn("flex", direction === "column" ? "flex-col gap-2.5" : "flex-wrap gap-7")}>{children}</div>
    </fieldset>
  );
}

type RadioItemProps = Omit<React.ComponentProps<"input">, "type"> & {
  label: React.ReactNode;
  description?: React.ReactNode;
};

function RadioItem({ label, description, className, ...props }: RadioItemProps) {
  return (
    <label data-slot="radio-item" className="flex items-start gap-2.5">
      <input
        type="radio"
        className={cn("m-0 mt-0.5 size-4 shrink-0 accent-ink disabled:cursor-not-allowed", className)}
        {...props}
      />
      <span>
        {label}
        {description ? <span className="block type-meta">{description}</span> : null}
      </span>
    </label>
  );
}

/** Inline radio, no description: the decision bar on the review page. */
function RadioInline({ label, className, ...props }: Omit<React.ComponentProps<"input">, "type"> & { label: React.ReactNode }) {
  return (
    <label className="flex items-center gap-[7px]">
      <input type="radio" className={cn("m-0 size-4 shrink-0 accent-ink", className)} {...props} />
      {label}
    </label>
  );
}

export { RadioGroup, RadioItem, RadioInline };
