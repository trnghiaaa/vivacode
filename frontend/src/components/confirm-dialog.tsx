"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/notice";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";

/*
 * ConfirmDialog: asks before a destructive or irreversible action (L4, L7,
 * resets). With `confirmText`, the confirm button stays disabled until the
 * person types it exactly ("Type ISYS2101 to confirm"). Closing it puts focus
 * back where it was, on the button that opened it.
 *
 * An action the server can refuse passes `busyLabel` and `error`, and answers
 * false when it failed: the dialog then waits for the answer and shows it.
 */
export function ConfirmDialog({
  trigger,
  title,
  description,
  confirmLabel,
  cancelLabel,
  confirmText,
  busyLabel,
  error,
  onConfirm,
  open,
  onOpenChange,
}: {
  /** The button that opens the dialog. Leave out when `open` is controlled. */
  trigger?: React.ReactNode;
  title: string;
  description: React.ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  confirmText?: string;
  /** On the confirm button while the action runs. The dialog can't be closed then, so its outcome is never missed. */
  busyLabel?: string;
  /** Why the action failed, shown in the dialog. */
  error?: React.ReactNode;
  /** The dialog closes once this is done, unless it answers false. */
  onConfirm: () => void | Promise<void | boolean>;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const t = useTranslations();
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [internalOpen, setInternalOpen] = useState(false);
  // Radix only knows a `trigger`, so without one the dialog remembers what had focus itself.
  const opener = useRef<Element | null>(null);
  const isOpen = open ?? internalOpen;
  const ready = !confirmText || typed === confirmText;
  const locked = busy && busyLabel !== undefined;

  const setOpen = (next: boolean) => {
    if (!next) setTyped("");
    if (open === undefined) setInternalOpen(next);
    onOpenChange?.(next);
  };

  return (
    <AlertDialog open={isOpen} onOpenChange={(next) => !locked && setOpen(next)}>
      {trigger ? <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger> : null}
      <AlertDialogContent
        onOpenAutoFocus={() => {
          opener.current = document.activeElement;
        }}
        onCloseAutoFocus={(event) => {
          if (trigger || !(opener.current instanceof HTMLElement) || !opener.current.isConnected) return;
          event.preventDefault();
          opener.current.focus();
        }}
      >
        <AlertDialogTitle>{title}</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
        {confirmText ? (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="confirm-text">{t("confirm.typeToConfirm", { value: confirmText })}</Label>
            <Input id="confirm-text" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
          </div>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap items-center gap-4">
          <AlertDialogAction asChild>
            <Button
              disabled={!ready}
              // Not `disabled` while it runs: that would drop the keyboard focus out of the dialog.
              aria-disabled={busy}
              className="aria-disabled:cursor-not-allowed aria-disabled:border-disabled-line aria-disabled:bg-disabled aria-disabled:text-ink-muted"
              onClick={async (event) => {
                event.preventDefault();
                if (busy) return;
                setBusy(true);
                try {
                  if ((await onConfirm()) !== false) setOpen(false);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {locked ? busyLabel : confirmLabel}
            </Button>
          </AlertDialogAction>
          <AlertDialogCancel asChild>
            <Button variant="link" disabled={locked}>
              {cancelLabel ?? t("common.cancel")}
            </Button>
          </AlertDialogCancel>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
