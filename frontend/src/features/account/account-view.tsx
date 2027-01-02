"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { PageHeader } from "@/components/page-header";
import { SectionHeading } from "@/components/section-heading";
import { PASSWORD_MIN_LENGTH } from "@/features/auth/password-rules";
import { useUpdateMe } from "@/lib/api/account";
import { ApiError } from "@/lib/api/client";
import type { Me } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * L13 · Account, /account (design section 13), for lecturers and tutors.
 *
 * Three sections, each saved on its own with PATCH /me:
 * - Profile: display name (1 to 100 characters, design section 11).
 * - Password: current, new and confirm; the new one follows the M1 rules.
 * - Email me when: the two notification_prefs the data model has, invite
 *   accepted (lecturers only, since tutors do not invite) and viva submitted.
 *
 * Not here: the mockup's GitHub link (S10) and its two extra email choices
 * (paused vivas, S18, and appeals, S19), which have no preference in the data
 * model. The "Appeal sent" email always goes to the course's lecturers.
 */

const NAME_MAX = 100;

type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

/** Turns a failed PATCH /me into a message, or goes to Sign in when the session has ended. */
function useFailure() {
  const tErrors = useTranslations("apiErrors");
  return (error: unknown): Outcome | null => {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return null;
    }
    const apiError = error instanceof ApiError ? error : null;
    return {
      tone: "error",
      // A wrong current password 5 times shares the sign-in wait: the server's
      // message says how long ("Please wait 60 seconds").
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : apiError?.code === "rate_limited"
              ? tErrors("rate_limited")
              : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    };
  };
}

function ErrorNotice({ outcome }: { outcome: Outcome | null }) {
  const tStates = useTranslations("states");
  if (!outcome || outcome.tone !== "error") return null;
  return (
    <Notice tone="error" className="mt-4">
      {outcome.message}
      {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
    </Notice>
  );
}

function Saved({ outcome }: { outcome: Outcome | null }) {
  if (!outcome || outcome.tone !== "info") return null;
  return (
    <span role="status" className="text-ink-soft">
      {outcome.message}
    </span>
  );
}

export function AccountView({ me }: { me: Me }) {
  const t = useTranslations("account");
  return (
    <>
      <PageHeader title={t("title")} meta={me.email} />
      <div className="max-w-[720px]">
        <ProfileSection me={me} />
        <PasswordSection />
        <EmailSection me={me} />
      </div>
    </>
  );
}

function ProfileSection({ me }: { me: Me }) {
  const t = useTranslations("account.profile");
  const router = useRouter();
  const updateMe = useUpdateMe();
  const toOutcome = useFailure();
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const schema = useMemo(
    () =>
      z.object({
        display_name: z
          .string()
          .trim()
          .min(1, t("nameRequired"))
          .max(NAME_MAX, t("tooLong", { max: NAME_MAX })),
      }),
    [t],
  );
  type Values = z.infer<typeof schema>;
  const {
    register,
    handleSubmit,
    reset,
    setError,
    setFocus,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { display_name: me.display_name } });

  const busy = updateMe.isPending;
  const onSubmit = handleSubmit((values) => {
    setOutcome(null);
    updateMe.mutate(values, {
      onSuccess: (updated) => {
        reset({ display_name: updated.display_name });
        setOutcome({ tone: "info", message: t("saved") });
        // The top bar shows the name from the server: draw it again.
        router.refresh();
      },
      onError: (error) => {
        if (error.code === "validation_error" && error.fields.display_name) {
          setError("display_name", { message: error.fields.display_name });
          setFocus("display_name");
        } else {
          setOutcome(toOutcome(error));
        }
      },
    });
  });

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} aria-labelledby="profile-title">
      <SectionHeading>
        <span id="profile-title">{t("title")}</span>
      </SectionHeading>
      <ErrorNotice outcome={outcome} />
      <div className="mt-4 flex flex-wrap items-start gap-4">
        <Field
          id="account-name"
          label={t("displayName")}
          help={t("displayNameHelp")}
          error={errors.display_name?.message}
          className="w-[320px]"
        >
          <Input autoComplete="name" {...register("display_name")} />
        </Field>
        {/* Lines the button up with the field, under its label. */}
        <div className="mt-[27px] flex items-center gap-4">
          <Button type="submit" variant="secondary" disabled={busy}>
            {busy ? t("saving") : t("save")}
          </Button>
          <Saved outcome={outcome} />
        </div>
      </div>
    </form>
  );
}

function PasswordSection() {
  const t = useTranslations("account.password");
  const updateMe = useUpdateMe();
  const toOutcome = useFailure();
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const schema = useMemo(
    () =>
      z
        .object({
          current: z.string().min(1, t("currentRequired")),
          next: z.string().min(PASSWORD_MIN_LENGTH, t("tooShort", { min: PASSWORD_MIN_LENGTH })),
          confirm: z.string().min(1, t("confirmRequired")),
        })
        .refine((v) => v.next === v.confirm, { path: ["confirm"], message: t("differ") })
        .refine((v) => v.next !== v.current, { path: ["next"], message: t("same") }),
    [t],
  );
  type Values = z.infer<typeof schema>;
  const {
    register,
    handleSubmit,
    reset,
    setError,
    setFocus,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { current: "", next: "", confirm: "" } });

  const busy = updateMe.isPending;
  const onSubmit = handleSubmit((values) => {
    setOutcome(null);
    updateMe.mutate(
      { current_password: values.current, new_password: values.next },
      {
        onSuccess: () => {
          reset();
          setOutcome({ tone: "info", message: t("done") });
        },
        onError: (error) => {
          // For example "That is not your current password." or a common password.
          const fields = error.code === "validation_error" ? error.fields : {};
          if (fields.current_password) setError("current", { message: fields.current_password });
          if (fields.new_password) setError("next", { message: fields.new_password });
          if (fields.current_password) setFocus("current");
          else if (fields.new_password) setFocus("next");
          else setOutcome(toOutcome(error));
        },
      },
    );
  });

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} aria-labelledby="password-title">
      <SectionHeading>
        <span id="password-title">{t("title")}</span>
      </SectionHeading>
      <ErrorNotice outcome={outcome} />
      <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
        <Field id="account-current" label={t("current")} error={errors.current?.message}>
          <Input type="password" autoComplete="current-password" {...register("current")} />
        </Field>
        <Field
          id="account-new"
          label={t("new")}
          help={t("newHelp", { min: PASSWORD_MIN_LENGTH })}
          error={errors.next?.message}
        >
          <Input type="password" autoComplete="new-password" {...register("next")} />
        </Field>
        <Field id="account-confirm" label={t("confirm")} error={errors.confirm?.message}>
          <Input type="password" autoComplete="new-password" {...register("confirm")} />
        </Field>
      </div>
      <div className="mt-3.5 flex flex-wrap items-center gap-4">
        <Button type="submit" variant="secondary" disabled={busy}>
          {busy ? t("submitting") : t("submit")}
        </Button>
        <Saved outcome={outcome} />
      </div>
    </form>
  );
}

function EmailSection({ me }: { me: Me }) {
  const t = useTranslations("account.email");
  const updateMe = useUpdateMe();
  const toOutcome = useFailure();
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  // Missing keys count as true (design section 11).
  const [prefs, setPrefs] = useState({
    invite_accepted: me.notification_prefs?.invite_accepted ?? true,
    viva_submitted: me.notification_prefs?.viva_submitted ?? true,
  });

  const busy = updateMe.isPending;
  function submit(event: React.FormEvent) {
    event.preventDefault();
    setOutcome(null);
    updateMe.mutate(
      { notification_prefs: prefs },
      {
        onSuccess: () => setOutcome({ tone: "info", message: t("saved") }),
        onError: (error) => setOutcome(toOutcome(error)),
      },
    );
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={busy} aria-labelledby="email-title">
      <SectionHeading>
        <span id="email-title">{t("title")}</span>
      </SectionHeading>
      <ErrorNotice outcome={outcome} />
      <fieldset className="m-0 mt-4 flex flex-col gap-3 border-0 p-0" aria-labelledby="email-title">
        {me.role === "lecturer" ? (
          <CheckboxField
            label={t("inviteAccepted")}
            checked={prefs.invite_accepted}
            onChange={(event) => setPrefs((p) => ({ ...p, invite_accepted: event.target.checked }))}
          />
        ) : null}
        <CheckboxField
          label={t("vivaSubmitted")}
          checked={prefs.viva_submitted}
          onChange={(event) => setPrefs((p) => ({ ...p, viva_submitted: event.target.checked }))}
        />
      </fieldset>
      <div className="mt-4 flex flex-wrap items-center gap-4">
        <Button type="submit" variant="secondary" disabled={busy}>
          {busy ? t("saving") : t("save")}
        </Button>
        <Saved outcome={outcome} />
      </div>
    </form>
  );
}
