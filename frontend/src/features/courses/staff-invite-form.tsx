"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { ApiError } from "@/lib/api/client";
import { useInviteStaff } from "@/lib/api/people";
import type { StaffInviteRequest } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * Invite staff, beside the Staff heading on People and invites (L3, M1): an
 * email and a role, Tutor or Co-owner lecturer. The invite is emailed at
 * once; the person accepts it on Accept invite (P2). The two controls have
 * no visible labels, as drawn, so each carries an aria-label instead.
 */

const ROLES: readonly StaffInviteRequest["role"][] = ["tutor", "lecturer"];

export function StaffInviteForm({
  courseId,
  onInvited,
}: {
  courseId: string;
  /** `emailed` is false when the invite is saved but its email could not be sent. */
  onInvited: (invite: StaffInviteRequest, emailed: boolean) => void;
}) {
  const t = useTranslations("people.staff");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const inviteStaff = useInviteStaff(courseId);
  const [formError, setFormError] = useState<{ message: string; requestId?: string | null } | null>(null);

  const schema = useMemo(
    () =>
      z.object({
        email: z.string().trim().min(1, t("emailRequired")).pipe(z.email(t("emailInvalid"))),
        role: z.enum(ROLES),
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
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", role: "tutor" },
  });

  const busy = inviteStaff.isPending;
  const emailError = errors.email?.message;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    inviteStaff.mutate(values, {
      onSuccess: ({ sent }) => {
        reset();
        onInvited(values, sent > 0);
      },
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "validation_error":
            if (error.fields.email) {
              setError("email", { message: error.fields.email });
              setFocus("email");
            } else {
              setFormError({ message: error.hasServerMessage ? error.message : tErrors("internal_error") });
            }
            break;
          case "unauthenticated":
            window.location.assign(signInPathFor(window.location.pathname));
            break;
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          case "rate_limited":
            // The course's hourly invite limit; the server's message names it.
            setFormError({ message: error.hasServerMessage ? error.message : tErrors("rate_limited") });
            break;
          default:
            // For example a conflict: "Tutor 1 is already in ISYS2101."
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.code === "internal_error" ? error.requestId : null,
            });
        }
      },
    });
  }, () => setFormError(null));

  const message = emailError ?? formError?.message;

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} className="flex flex-col items-end gap-1.5">
      <div className="flex flex-wrap items-center gap-2.5">
        <Input
          type="email"
          aria-label={t("inviteEmail")}
          placeholder={t("inviteEmail")}
          autoComplete="off"
          spellCheck={false}
          className="w-[280px]"
          aria-invalid={emailError ? true : undefined}
          aria-describedby={message ? "staff-invite-error" : undefined}
          {...register("email")}
        />
        <NativeSelect aria-label={t("inviteRole")} className="w-[190px]" {...register("role")}>
          <NativeSelectOption value="tutor">{t("roleTutor")}</NativeSelectOption>
          <NativeSelectOption value="lecturer">{t("roleLecturer")}</NativeSelectOption>
        </NativeSelect>
        <Button type="submit" disabled={busy}>
          {busy ? t("inviting") : t("invite")}
        </Button>
      </div>
      {message ? (
        <span id="staff-invite-error" role={formError ? "alert" : undefined} className="text-13 text-danger">
          {message}
          {formError?.requestId ? <> {tStates("requestId", { id: formError.requestId })}</> : null}
        </span>
      ) : null}
    </form>
  );
}
