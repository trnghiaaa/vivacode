import * as React from "react";

import { cn } from "@/lib/utils";
import { Label } from "@/components/ui/label";

/*
 * Field: label above, control, then grey help or a red error.
 * The single child control gets its id, aria-describedby and aria-invalid
 * wired up, so every field is labelled the same way.
 *
 *   <Field id="cap" label="Vivas at the same time" help="Suggested: 4, …">
 *     <Input defaultValue="4" />
 *   </Field>
 */
type FieldProps = {
  id: string;
  label: React.ReactNode;
  help?: React.ReactNode;
  error?: React.ReactNode;
  className?: string;
  children: React.ReactElement<{
    id?: string;
    "aria-describedby"?: string;
    "aria-invalid"?: boolean;
  }>;
};

export function Field({ id, label, help, error, className, children }: FieldProps) {
  const helpId = help ? `${id}-help` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [errorId, helpId].filter(Boolean).join(" ") || undefined;

  const control = React.cloneElement(children, {
    id,
    "aria-describedby": describedBy,
    "aria-invalid": error ? true : undefined,
  });

  return (
    <div className={cn("flex w-full min-w-0 flex-col gap-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      {control}
      {error ? (
        <span id={errorId} className="text-13 text-danger">
          {error}
        </span>
      ) : null}
      {help ? (
        <span id={helpId} className="type-meta">
          {help}
        </span>
      ) : null}
    </div>
  );
}

/* A row of filters or fields that line up on their bottom edge (Vivas list filters). */
export function FieldRow({ className, children }: { className?: string; children: React.ReactNode }) {
  return <div className={cn("flex flex-wrap items-end gap-3", className)}>{children}</div>;
}
