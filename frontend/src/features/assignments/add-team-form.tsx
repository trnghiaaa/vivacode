"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { useAddTeam } from "@/lib/api/assignments";
import { ApiError } from "@/lib/api/client";
import type { TeamCreated } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * Add team, inside the inline panel on Assignment overview (L5): only the
 * name. Members and the repository are added on Team and repo setup (L7).
 */

/** Team names are short labels ("Team 7"); the data model has no limit, so 100 keeps the table readable. */
const NAME_MAX = 100;

type FormError = { message: string; requestId?: string | null };

export function AddTeamForm({ assignmentId, onAdded }: { assignmentId: string; onAdded: (team: TeamCreated) => void }) {
  const t = useTranslations("assignment.addForm");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const addTeam = useAddTeam(assignmentId);
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(
    () =>
      z.object({
        name: z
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
    setError,
    setFocus,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { name: "" } });

  // The panel opens on a click: start typing straight away.
  useEffect(() => setFocus("name"), [setFocus]);

  const busy = addTeam.isPending;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    addTeam.mutate(values, {
      onSuccess: onAdded,
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "validation_error":
            if (error.fields.name) {
              setError("name", { message: error.fields.name });
              setFocus("name");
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
          default:
            // For example a conflict: "Team 2 already exists in Assignment 2."
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.code === "internal_error" ? error.requestId : null,
            });
        }
      },
    });
  }, () => setFormError(null));

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} className="mt-4 flex flex-col gap-4.5">
      {formError ? (
        <Notice tone="error">
          {formError.message}
          {formError.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}
      <Field id="team-name" label={t("name")} help={t("help")} error={errors.name?.message} className="w-[320px]">
        <Input placeholder={t("namePlaceholder")} autoComplete="off" {...register("name")} />
      </Field>
      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("submitting") : t("submit")}
        </Button>
      </div>
    </form>
  );
}
