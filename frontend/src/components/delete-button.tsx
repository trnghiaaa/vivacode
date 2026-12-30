"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ApiError } from "@/lib/api/client";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * DeleteButton: a button that asks first, then deletes a course (L4), an
 * assignment (L6) or a team (L7). The dialog stays open until the server has
 * answered. When it refuses, its own reason shows in the dialog, which the
 * person can then close.
 */
export function DeleteButton({
  label,
  title,
  description,
  confirmText,
  onDelete,
}: {
  /** "Delete team", on the button and in the dialog. */
  label: string;
  title: string;
  /** What is deleted, and that it cannot be undone. */
  description: string;
  /** Has to be typed first, such as the course code. */
  confirmText?: string;
  /** Deletes the item and leaves the page. Throws the ApiError when it was not deleted. */
  onDelete: () => Promise<void>;
}) {
  const t = useTranslations();
  const [error, setError] = useState<{ message: string; requestId: string | null } | null>(null);

  async function confirm() {
    setError(null);
    try {
      await onDelete();
      return true;
    } catch (caught) {
      const apiError = caught instanceof ApiError ? caught : null;
      if (apiError?.code === "unauthenticated") {
        window.location.assign(signInPathFor(window.location.pathname));
        return false;
      }
      setError({
        message:
          apiError?.code === "network_error"
            ? t("apiErrors.network_error")
            : apiError?.hasServerMessage
              ? apiError.message
              : t("apiErrors.internal_error"),
        requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
      });
      return false;
    }
  }

  return (
    <ConfirmDialog
      trigger={<Button variant="secondary">{label}</Button>}
      title={title}
      description={description}
      confirmText={confirmText}
      confirmLabel={label}
      busyLabel={t("common.deleting")}
      error={
        error ? (
          <>
            {error.message}
            {error.requestId ? (
              <span className="mt-1 block text-13">{t("states.requestId", { id: error.requestId })}</span>
            ) : null}
          </>
        ) : null
      }
      onOpenChange={() => setError(null)}
      onConfirm={confirm}
    />
  );
}
