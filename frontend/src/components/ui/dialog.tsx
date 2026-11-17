"use client";

import * as React from "react";
import { Dialog as DialogPrimitive } from "radix-ui";

import { cn } from "@/lib/utils";

/*
 * Modal dialogs reuse the look of the design's inline panels ("New course",
 * "Reset Student K's viva"): white, 1px ink border, 20px 22px padding, an
 * 18px title and a "Cancel" text link on the right. No shadow, no animation.
 * Prefer an inline panel (components/inline-panel.tsx) where the design
 * draws one; use a dialog when the action must block the page.
 */
const Dialog = DialogPrimitive.Root;
const DialogTrigger = DialogPrimitive.Trigger;
const DialogClose = DialogPrimitive.Close;

export const overlayClasses = "fixed inset-0 z-50 bg-ink/40";
export const panelClasses =
  "fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100vh-4rem)] w-[calc(100%-2rem)] max-w-xl -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-control border border-ink bg-surface px-5.5 py-5 text-ink";

function DialogContent({ className, children, ...props }: React.ComponentProps<typeof DialogPrimitive.Content>) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay data-slot="dialog-overlay" className={overlayClasses} />
      <DialogPrimitive.Content data-slot="dialog-content" className={cn(panelClasses, className)} {...props}>
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
}

/** Title row with the Cancel link on the right, as in the inline panels. */
function DialogHeader({
  title,
  cancelLabel,
  className,
}: {
  title: React.ReactNode;
  cancelLabel: string;
  className?: string;
}) {
  return (
    <div className={cn("flex items-baseline", className)}>
      <DialogPrimitive.Title className="type-panel-title">{title}</DialogPrimitive.Title>
      <DialogPrimitive.Close className="ml-auto link-button">{cancelLabel}</DialogPrimitive.Close>
    </div>
  );
}

function DialogDescription({ className, ...props }: React.ComponentProps<typeof DialogPrimitive.Description>) {
  return <DialogPrimitive.Description className={cn("m-0 text-ink-soft", className)} {...props} />;
}

/** Actions sit on the left, primary first, with an optional grey note after them. */
function DialogFooter({ className, ...props }: React.ComponentProps<"div">) {
  return <div className={cn("flex flex-wrap items-center gap-4", className)} {...props} />;
}

export { Dialog, DialogTrigger, DialogClose, DialogContent, DialogHeader, DialogDescription, DialogFooter };
