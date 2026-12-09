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
import { ApiError } from "@/lib/api/client";
import { useCreateAssignment } from "@/lib/api/courses";
import type { AssignmentSummary } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { vietnamInputToUtc } from "@/lib/time";

/*
 * New assignment, inside the inline panel on Course overview (L2, design
 * section 13): title, code deadline, and when the viva window opens and
 * closes. Times are typed in Vietnam time and sent as UTC.
 *
 * Timings and the other settings are not asked here: they start from the
 * defaults (design section 6) and are changed in Assignment settings (L6).
 */

/** Assignment.title is 1 to 200 characters (design section 11). */
const TITLE_MAX = 200;

const FIELDS = ["title", "deadline", "viva_opens_at", "viva_closes_at"] as const;

type FormError = { message: string; requestId?: string | null };

export function NewAssignmentForm({
  courseId,
  onCreated,
}: {
  courseId: string;
  onCreated: (assignment: AssignmentSummary) => void;
}) {
  const t = useTranslations("course.form");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const createAssignment = useCreateAssignment(courseId);
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(() => {
    const dateTime = (message: string) =>
      z.string().refine((value) => vietnamInputToUtc(value) !== null, { message });
    return z
      .object({
        title: z
          .string()
          .trim()
          .min(1, t("nameRequired"))
          .max(TITLE_MAX, t("tooLong", { max: TITLE_MAX })),
        deadline: dateTime(t("deadlineRequired")),
        viva_opens_at: dateTime(t("opensRequired")),
        viva_closes_at: dateTime(t("closesRequired")),
      })
      .refine(
        // Assignment.viva_opens_at must come before viva_closes_at (design section 11).
        ({ viva_opens_at, viva_closes_at }) => {
          const opens = vietnamInputToUtc(viva_opens_at);
          const closes = vietnamInputToUtc(viva_closes_at);
          return !opens || !closes || Date.parse(closes) > Date.parse(opens);
        },
        { message: t("closesAfterOpens"), path: ["viva_closes_at"] },
      );
  }, [t]);
  type Values = z.infer<typeof schema>;

  const {
    register,
    handleSubmit,
    setError,
    setFocus,
    formState: { errors },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { title: "", deadline: "", viva_opens_at: "", viva_closes_at: "" },
  });

  // The panel opens on a click: start typing straight away.
  useEffect(() => setFocus("title"), [setFocus]);

  const busy = createAssignment.isPending;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    const body = {
      title: values.title,
      deadline: vietnamInputToUtc(values.deadline)!,
      viva_opens_at: vietnamInputToUtc(values.viva_opens_at)!,
      viva_closes_at: vietnamInputToUtc(values.viva_closes_at)!,
    };
    createAssignment.mutate(body, {
      onSuccess: onCreated,
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "validation_error": {
            const named = FIELDS.filter((name) => error.fields[name]);
            for (const name of named) setError(name, { message: error.fields[name] });
            if (named.length === 0) {
              setFormError({ message: error.hasServerMessage ? error.message : tErrors("internal_error") });
            } else {
              setFocus(named[0]!);
            }
            break;
          }
          case "unauthenticated":
            // The session ended while the panel was open.
            window.location.assign(signInPathFor(window.location.pathname));
            break;
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          default:
            // For example a conflict: "Assignment 2 already exists in ISYS2101."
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

      <Field id="assignment-title" label={t("name")} error={errors.title?.message} className="max-w-measure">
        <Input placeholder={t("namePlaceholder")} autoComplete="off" {...register("title")} />
      </Field>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Field id="assignment-deadline" label={t("deadline")} error={errors.deadline?.message}>
          <Input type="datetime-local" {...register("deadline")} />
        </Field>
        <Field id="assignment-opens" label={t("vivaOpens")} error={errors.viva_opens_at?.message}>
          <Input type="datetime-local" {...register("viva_opens_at")} />
        </Field>
        <Field id="assignment-closes" label={t("vivaCloses")} error={errors.viva_closes_at?.message}>
          <Input type="datetime-local" {...register("viva_closes_at")} />
        </Field>
      </div>

      <p className="m-0 max-w-measure text-ink-muted">
        {t("timesHelp")} {t("timingsNote")}
      </p>

      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("submitting") : t("submit")}
        </Button>
      </div>
    </form>
  );
}
