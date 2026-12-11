"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import { useConfirmPasswordReset } from "@/lib/api/auth";
import { PASSWORD_MIN_LENGTH } from "@/features/auth/password-rules";

/*
 * P3 step 2, opened from the emailed link: choose a new password, then go to
 * Sign in (design section 13). An expired or used link says so and offers a
 * new one.
 */
type FormError = { kind: "linkInvalid" } | { kind: "other"; message: string; requestId?: string | null };

export function ChoosePasswordForm({ token }: { token: string }) {
  const t = useTranslations("resetPassword");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const router = useRouter();
  const confirmReset = useConfirmPasswordReset();
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(
    () =>
      z
        .object({
          newPassword: z.string().min(PASSWORD_MIN_LENGTH, t("passwordTooShort", { min: PASSWORD_MIN_LENGTH })),
          confirmPassword: z.string().min(1, t("confirmRequired")),
        })
        .refine((values) => values.newPassword === values.confirmPassword, {
          path: ["confirmPassword"],
          message: t("passwordsDiffer"),
        }),
    [t],
  );
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    setFocus,
    formState: { errors },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { newPassword: "", confirmPassword: "" },
  });

  const busy = confirmReset.isPending || confirmReset.isSuccess;

  const onSubmit = handleSubmit(({ newPassword }) => {
    setFormError(null);
    confirmReset.mutate(
      { token, new_password: newPassword },
      {
        onSuccess: () => router.replace("/login?reset=done"),
        onError: (error) => {
          if (!(error instanceof ApiError)) {
            setFormError({ kind: "other", message: tErrors("internal_error") });
            return;
          }
          if (error.code === "validation_error" && error.fields.new_password) {
            // For example a password on the common-passwords list.
            setError("newPassword", { message: error.fields.new_password });
            setFocus("newPassword");
          } else if (
            error.code === "not_found" ||
            error.code === "conflict" ||
            (error.code === "validation_error" && error.fields.token)
          ) {
            setFormError({ kind: "linkInvalid" });
          } else if (error.code === "network_error") {
            setFormError({ kind: "other", message: tErrors("network_error") });
          } else {
            setFormError({
              kind: "other",
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.requestId,
            });
          }
        },
      },
    );
    // A dead link stays dead: keep saying so while the fields are fixed.
  }, () => setFormError((error) => (error?.kind === "linkInvalid" ? error : null)));

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} className="flex flex-col gap-4.5">
      {formError?.kind === "linkInvalid" ? (
        <Notice tone="error">
          {t("linkInvalid")}{" "}
          <Link href="/reset-password" className="text-danger hover:text-danger">
            {t("sendNewLink")}
          </Link>
        </Notice>
      ) : formError?.kind === "other" ? (
        <Notice tone="error">
          {formError.message}
          {formError.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}

      <Field
        id="new-password"
        label={t("newPassword")}
        help={t("newPasswordHelp", { min: PASSWORD_MIN_LENGTH })}
        error={errors.newPassword?.message}
      >
        <Input type="password" autoComplete="new-password" {...register("newPassword")} />
      </Field>

      <Field id="confirm-password" label={t("confirmPassword")} error={errors.confirmPassword?.message}>
        <Input type="password" autoComplete="new-password" {...register("confirmPassword")} />
      </Field>

      <div className="flex items-center gap-4">
        <Button type="submit" disabled={busy}>
          {busy ? t("saving") : t("save")}
        </Button>
      </div>
    </form>
  );
}
