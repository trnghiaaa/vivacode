"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
 */
export function ConfirmDialog({
  trigger,
  title,
  description,
  confirmLabel,
  cancelLabel,
  confirmText,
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
  onConfirm: () => void | Promise<void>;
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

  const setOpen = (next: boolean) => {
    if (!next) setTyped("");
    if (open === undefined) setInternalOpen(next);
    onOpenChange?.(next);
  };

  return (
    <AlertDialog open={isOpen} onOpenChange={setOpen}>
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
        <div className="flex flex-wrap items-center gap-4">
          <AlertDialogAction asChild>
            <Button
              disabled={!ready || busy}
              onClick={async (event) => {
                event.preventDefault();
                setBusy(true);
                try {
                  await onConfirm();
                  setOpen(false);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {confirmLabel}
            </Button>
          </AlertDialogAction>
          <AlertDialogCancel asChild>
            <Button variant="link">{cancelLabel ?? t("common.cancel")}</Button>
          </AlertDialogCancel>
        </div>
      </AlertDialogContent>
    </AlertDialog>
  );
}
