import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * Native checkbox with the ink accent, as drawn: 16px by default, 14px for the
 * small "Mark transcript not accurate", 18px for the consent box.
 */
type CheckboxProps = Omit<React.ComponentProps<"input">, "type" | "size"> & {
  size?: "sm" | "default" | "lg";
};

const sizes = { sm: "size-3.5", default: "size-4", lg: "size-4.5" } as const;

function Checkbox({ className, size = "default", ...props }: CheckboxProps) {
  return (
    <input
      type="checkbox"
      data-slot="checkbox"
      className={cn("m-0 shrink-0 accent-ink disabled:cursor-not-allowed", sizes[size], className)}
      {...props}
    />
  );
}

type CheckboxFieldProps = CheckboxProps & {
  label: React.ReactNode;
  /** Grey line under the label ("48 and 24 hours before the window closes."). */
  description?: React.ReactNode;
  labelClassName?: string;
};

/** A checkbox with its label, and an optional description under it. */
function CheckboxField({ label, description, labelClassName, className, ...props }: CheckboxFieldProps) {
  if (!description) {
    return (
      <label className={cn("flex items-center gap-2", labelClassName)}>
        <Checkbox className={className} {...props} />
        {label}
      </label>
    );
  }
  return (
    <label className={cn("flex items-start gap-2.5", labelClassName)}>
      <Checkbox className={cn("mt-0.5", className)} {...props} />
      <span>
        {label}
        <span className="block type-meta">{description}</span>
      </span>
    </label>
  );
}

export { Checkbox, CheckboxField };
