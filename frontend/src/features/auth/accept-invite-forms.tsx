"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useForm, type FieldValues, type Path, type UseFormSetError } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import { useAcceptInvite } from "@/lib/api/auth";
import { homeFor } from "@/lib/auth/routes";
import type { Me, Role } from "@/lib/api/types";
import { PASSWORD_MIN_LENGTH } from "@/features/auth/password-rules";

/*
 * P2 · Accept invite: the two forms (design section 13).
 * - NewAccountForm: name and password, then the account is made and joins.
 * - ExistingAccountForm: the invited email already has an account, so its
 *   password signs in and joins the course in one step.
 * Both go to the role's home page afterwards.
 */

const NAME_MAX_LENGTH = 100;

type FormError = { message: string; requestId?: string | null };

/** Turns an accept error into a field error or a message at the top of the form. */
function useAcceptErrorHandler<T extends FieldValues>(
  setError: UseFormSetError<T>,
  fieldsByApiName: Record<string, Path<T>>,
) {
  const t = useTranslations("invite");
  const tSignIn = useTranslations("signIn");
  const tErrors = useTranslations("apiErrors");

  return (error: unknown, onWrongPassword: () => void): FormError | null => {
    if (!(error instanceof ApiError)) return { message: tErrors("internal_error") };
    switch (error.code) {
      case "validation_error": {
        const named = Object.entries(fieldsByApiName).filter(([apiName]) => error.fields[apiName]);
        for (const [apiName, field] of named) setError(field, { message: error.fields[apiName] });
        return named.length > 0 ? null : { message: error.hasServerMessage ? error.message : tErrors("internal_error") };
      }
      case "unauthenticated":
        onWrongPassword();
        return { message: error.hasServerMessage ? error.message : t("wrongPassword") };
      case "not_found":
        return { message: t("goneDuringSubmit") };
      case "conflict":
        // Not only a link that expired or was used meanwhile: also an invite
        // for the other kind of account, or an account made in another tab.
        // The server's message says which.
        return { message: error.hasServerMessage ? error.message : t("goneDuringSubmit") };
      case "rate_limited":
        // Five wrong passwords on the account: wait, as on Sign in.
        return {
          message:
            error.retryAfterSeconds !== null
              ? tSignIn("waiting", { seconds: error.retryAfterSeconds })
              : error.hasServerMessage
                ? error.message
                : tErrors("rate_limited"),
        };
      case "network_error":
        return { message: tErrors("network_error") };
      default:
        return {
          message: error.hasServerMessage ? error.message : tErrors("internal_error"),
          requestId: error.requestId,
        };
    }
  };
}

function useGoHome() {
  const router = useRouter();
  return (me: Me) => {
    router.replace(homeFor(me.role));
    router.refresh();
  };
}

function FormErrorNotice({ error }: { error: FormError | null }) {
  const tStates = useTranslations("states");
  if (!error) return null;
  return (
    <Notice tone="error">
      {error.message}
      {error.requestId ? (
        <span className="mt-1 block text-13">{tStates("requestId", { id: error.requestId })}</span>
      ) : null}
    </Notice>
  );
}

export function NewAccountForm({ token, email, role }: { token: string; email: string; role: Role }) {
  const t = useTranslations("invite");
  const accept = useAcceptInvite(token);
  const goHome = useGoHome();
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(
    () =>
      z
        .object({
          name: z
            .string()
            .trim()
            .min(1, t("nameRequired"))
            .max(NAME_MAX_LENGTH, t("nameTooLong", { max: NAME_MAX_LENGTH })),
          password: z.string().min(PASSWORD_MIN_LENGTH, t("passwordTooShort", { min: PASSWORD_MIN_LENGTH })),
          confirmPassword: z.string().min(1, t("confirmRequired")),
        })
        .refine((values) => values.password === values.confirmPassword, {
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
    defaultValues: { name: "", password: "", confirmPassword: "" },
  });
  const toFormError = useAcceptErrorHandler(setError, { display_name: "name", password: "password" });

  const busy = accept.isPending || accept.isSuccess;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    accept.mutate(
      { display_name: values.name, password: values.password },
      {
        onSuccess: goHome,
        onError: (error) => {
          setFormError(toFormError(error, () => setFocus("password")));
          if (error instanceof ApiError && error.fields.display_name) setFocus("name");
          else if (error instanceof ApiError && error.fields.password) setFocus("password");
        },
      },
    );
  }, () => setFormError(null));

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-busy={busy}
      className="mt-7 flex flex-col gap-4.5 border-t border-ink pt-5.5"
    >
      <FormErrorNotice error={formError} />

      <Field id="invite-email" label={t("email")} help={t("emailHelp")}>
        <Input type="email" value={email} readOnly autoComplete="username" />
      </Field>

      <Field id="invite-name" label={t("name")} error={errors.name?.message}>
        <Input autoComplete="name" placeholder={t("namePlaceholder")} {...register("name")} />
      </Field>

      <Field
        id="invite-password"
        label={t("password")}
        help={t("passwordHelp", { min: PASSWORD_MIN_LENGTH })}
        error={errors.password?.message}
      >
        <Input type="password" autoComplete="new-password" {...register("password")} />
      </Field>

      <Field id="invite-confirm" label={t("confirmPassword")} error={errors.confirmPassword?.message}>
        <Input type="password" autoComplete="new-password" {...register("confirmPassword")} />
      </Field>

      {/* Only students take vivas, so only they see what is recorded. */}
      {role === "student" ? (
        <Notice className="mt-1">
          {t("privacyNote")} <Link href="/privacy">{t("privacyLink")}</Link>.
        </Notice>
      ) : null}

      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("creating") : t("create")}
        </Button>
      </div>
    </form>
  );
}

export function ExistingAccountForm({ token, email }: { token: string; email: string }) {
  const t = useTranslations("invite");
  const accept = useAcceptInvite(token);
  const goHome = useGoHome();
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(() => z.object({ password: z.string().min(1, t("passwordRequired")) }), [t]);
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    setFocus,
    resetField,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { password: "" } });
  const toFormError = useAcceptErrorHandler(setError, { password: "password" });

  const busy = accept.isPending || accept.isSuccess;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    accept.mutate(
      { password: values.password },
      {
        onSuccess: goHome,
        onError: (error) => {
          setFormError(
            toFormError(error, () => {
              resetField("password");
              setFocus("password");
            }),
          );
        },
      },
    );
  }, () => setFormError(null));

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-busy={busy}
      className="mt-7 flex flex-col gap-4.5 border-t border-ink pt-5.5"
    >
      <FormErrorNotice error={formError} />

      <Field id="invite-email" label={t("email")}>
        <Input type="email" value={email} readOnly autoComplete="username" />
      </Field>

      <Field id="invite-password" label={t("password")} error={errors.password?.message}>
        <Input type="password" autoComplete="current-password" {...register("password")} />
      </Field>

      <div className="flex items-center gap-4">
        <Button type="submit" disabled={busy}>
          {busy ? t("creating") : t("signInAndJoin")}
        </Button>
        <Link href="/reset-password">{t("forgotPassword")}</Link>
      </div>
    </form>
  );
}
