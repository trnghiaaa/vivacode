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
import { useCountdown } from "@/components/countdown";
import { ApiError } from "@/lib/api/client";
import { useSignIn } from "@/lib/api/auth";
import { canOpen, homeFor, safeNextPath } from "@/lib/auth/routes";

/*
 * P1 · Sign in (design section 13).
 *
 * - Lecturers, tutors and students use the same form.
 * - A wrong email or password shows the server's message, which says how many
 *   tries are left. After 5 failures the server answers `rate_limited` and the
 *   form waits for the time in `Retry-After` (60 seconds), counting down.
 * - On success it goes to the `next` page, or to the role's home page when
 *   there is none or the role cannot open it.
 */

/** Used when the server does not send `Retry-After` (design: a 60-second pause). */
const DEFAULT_WAIT_SECONDS = 60;

type FormError = { message: string; requestId?: string | null };

export function SignInForm({ next }: { next?: string | null }) {
  const t = useTranslations("signIn");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const router = useRouter();
  const signIn = useSignIn();

  const [formError, setFormError] = useState<FormError | null>(null);
  const [waitUntil, setWaitUntil] = useState<string | null>(null);

  const schema = useMemo(
    () =>
      z.object({
        email: z.string().trim().min(1, t("emailRequired")).pipe(z.email(t("emailInvalid"))),
        password: z.string().min(1, t("passwordRequired")),
      }),
    [t],
  );
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    resetField,
    setFocus,
    formState: { errors },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "" },
  });

  const secondsLeft = useCountdown(waitUntil, 500);
  // Until the first tick, treat a set deadline as still running.
  const waiting = waitUntil !== null && (secondsLeft === null || secondsLeft > 0);
  const busy = signIn.isPending || signIn.isSuccess;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    signIn.mutate(values, {
      onSuccess: (me) => {
        const target = safeNextPath(next);
        router.replace(target && canOpen(target, me.role) ? target : homeFor(me.role));
        router.refresh();
      },
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "rate_limited": {
            const seconds = error.retryAfterSeconds ?? DEFAULT_WAIT_SECONDS;
            setWaitUntil(new Date(Date.now() + seconds * 1000).toISOString());
            resetField("password");
            break;
          }
          case "validation_error": {
            const fieldNames = ["email", "password"] as const;
            const named = fieldNames.filter((name) => error.fields[name]);
            if (named.length === 0) {
              setFormError({ message: error.hasServerMessage ? error.message : t("wrongDetails") });
            }
            for (const name of named) setError(name, { message: error.fields[name] });
            if (named[0]) setFocus(named[0]);
            break;
          }
          case "unauthenticated": {
            // The server's message names the tries left ("2 tries left before a 60-second wait").
            setFormError({ message: error.hasServerMessage ? error.message : t("wrongDetails") });
            resetField("password");
            setFocus("password");
            break;
          }
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          default:
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.requestId,
            });
        }
      },
    });
  }, () => setFormError(null));

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-busy={busy}
      className="mt-7 flex flex-col gap-4.5 border-t border-ink pt-5.5"
    >
      {/* Notice has role="alert", so a new message is read out as it appears. */}
      {waiting ? (
        <Notice tone="error">{t("waiting", { seconds: Math.ceil(secondsLeft ?? DEFAULT_WAIT_SECONDS) })}</Notice>
      ) : formError ? (
        <Notice tone="error">
          {formError.message}
          {formError.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}

      <Field id="email" label={t("email")} error={errors.email?.message}>
        <Input type="email" autoComplete="username" inputMode="email" spellCheck={false} {...register("email")} />
      </Field>

      <Field id="password" label={t("password")} error={errors.password?.message}>
        <Input type="password" autoComplete="current-password" {...register("password")} />
      </Field>

      <div className="flex items-center gap-4">
        <Button type="submit" disabled={busy || waiting}>
          {busy ? t("submitting") : t("submit")}
        </Button>
        <Link href="/reset-password">{t("forgotPassword")}</Link>
      </div>
    </form>
  );
}
