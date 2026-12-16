import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * 44px field, white fill, strong line border. Read-only and disabled fields
 * turn sunken with a hairline border ("Locked once a viva has started").
 */
export const fieldClasses =
  "w-full min-w-0 rounded-control border border-line-strong bg-surface px-3 text-ink placeholder:text-ink-muted read-only:border-line read-only:bg-sunken disabled:cursor-not-allowed disabled:border-line disabled:bg-sunken aria-invalid:border-danger";

function Input({ className, type = "text", ...props }: React.ComponentProps<"input">) {
  return <input type={type} data-slot="input" className={cn(fieldClasses, "h-control", className)} {...props} />;
}

export { Input };
