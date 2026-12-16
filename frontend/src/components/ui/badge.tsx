import * as React from "react";

import { cn } from "@/lib/utils";

/* Outlined tag: "Real students", "Demo", "Text mode". */
function Badge({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="badge"
      className={cn(
        "inline-block whitespace-nowrap rounded-control border border-line-strong px-[7px] py-px type-badge",
        className,
      )}
      {...props}
    />
  );
}

export { Badge };
