"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import { useRequestPasswordReset } from "@/lib/api/auth";

/*
 * P3 step 1: ask for a reset link.
 * The answer is the same whether or not the account exists, so nobody can use
 * this form to find out who has an account (design section 13).
 */
type Result = { kind: "sent" } | { kind: "error"; message: string; requestId?: string | null };

export function RequestResetForm() {
  const t = useTranslations("resetPassword");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const requestReset = useRequestPasswordReset();
  const [result, setResult] = useState<Result | null>(null);

  const schema = useMemo(
    () => z.object({ email: z.string().trim().min(1, t("emailRequired")).pipe(z.email(t("emailInvalid"))) }),
    [t],
  );
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { email: "" } });

  const onSubmit = handleSubmit((values) => {
    setResult(null);
    requestReset.mutate(values, {
      onSuccess: () => setResult({ kind: "sent" }),
      onError: (error) => {
        // The backend answers OK for unknown emails too, so an error here is
        // never about the account: it is a limit, the connection or the server.
        if (error instanceof ApiError && error.code === "rate_limited") {
          setResult({ kind: "error", message: t("tooMany") });
        } else if (error instanceof ApiError && error.code === "validation_error" && error.fields.email) {
          setError("email", { message: error.fields.email });
        } else if (error instanceof ApiError && error.code === "network_error") {
          setResult({ kind: "error", message: tErrors("network_error") });
        } else {
          setResult({
            kind: "error",
            message: tErrors("internal_error"),
            requestId: error instanceof ApiError ? error.requestId : null,
          });
        }
      },
    });
  });

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={requestReset.isPending} className="flex flex-col gap-4.5">
      <Field id="email" label={t("email")} error={errors.email?.message}>
        <Input type="email" autoComplete="username" inputMode="email" spellCheck={false} {...register("email")} />
      </Field>
      <div>
        <Button type="submit" disabled={requestReset.isPending}>
          {requestReset.isPending ? t("sending") : t("send")}
        </Button>
      </div>
      {result?.kind === "sent" ? <Notice status>{t("sent")}</Notice> : null}
      {result?.kind === "error" ? (
        <Notice tone="error">
          {result.message}
          {result.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: result.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}
    </form>
  );
}
