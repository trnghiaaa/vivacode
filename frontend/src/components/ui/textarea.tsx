import * as React from "react";

import { cn } from "@/lib/utils";
import { fieldClasses } from "@/components/ui/input";

type TextareaProps = React.ComponentProps<"textarea"> & {
  /** Monospace, 13px: exclude patterns and other path lists. */
  mono?: boolean;
};

function Textarea({ className, mono = false, ...props }: TextareaProps) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(fieldClasses, "py-2.5", mono && "font-mono text-13", className)}
      {...props}
    />
  );
}

export { Textarea };
