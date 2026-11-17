import * as React from "react";

import { cn } from "@/lib/utils";

/* Field labels are semibold ink, above the control. */
function Label({ className, ...props }: React.ComponentProps<"label">) {
  return <label data-slot="label" className={cn("font-semibold", className)} {...props} />;
}

export { Label };
