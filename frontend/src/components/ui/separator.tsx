import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * Two rule weights in the design: a 1px ink rule that opens a section, and a
 * 1px hairline between rows.
 */
type SeparatorProps = React.ComponentProps<"hr"> & {
  tone?: "hairline" | "strong";
};

function Separator({ className, tone = "hairline", ...props }: SeparatorProps) {
  return (
    <hr
      data-slot="separator"
      className={cn("m-0 h-px border-0", tone === "strong" ? "bg-ink" : "bg-line", className)}
      {...props}
    />
  );
}

export { Separator };
