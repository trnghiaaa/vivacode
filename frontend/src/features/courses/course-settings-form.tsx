"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioItem } from "@/components/ui/radio-group";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { SectionHeading } from "@/components/section-heading";
import { ApiError } from "@/lib/api/client";
import { useUpdateCourse } from "@/lib/api/course-settings";
import type { CourseDetail, DataMode, UpdateCourseRequest } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDate, vietnamToday } from "@/lib/time";

/*
 * The first two sections of Course settings (L4): Course (name, code, term)
 * and Data and retention (data mode, retention date), saved together.
 *
 * Switching a course from Real students to Demo asks first: Demo is not for
 * real students, and would use Gemini's free tier if a Gemini key is ever set
 * (design section 9). Switching the other way needs no warning.
 *
 * Only the owner can move the retention date earlier; the server checks it.
 * The date is sent only when it was changed here, so a page left open can't
 * undo a date someone else has saved since.
 */

/** Course.name is 1 to 200 characters, code and term 1 to 50 (design section 11). */
const NAME_MAX = 200;
const SHORT_MAX = 50;
const DATA_MODES: readonly DataMode[] = ["real", "demo"];
const FIELDS = ["name", "code", "term", "data_mode", "retention_until"] as const;

type FormError = { message: string; requestId?: string | null };

export function CourseSettingsForm({ course }: { course: CourseDetail }) {
  const t = useTranslations("settings");
  const tCourses = useTranslations("courses");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const updateCourse = useUpdateCourse(course.id);
  const [formError, setFormError] = useState<FormError | null>(null);
  const [saved, setSaved] = useState(false);
  const [pendingDemo, setPendingDemo] = useState<UpdateCourseRequest | null>(null);
  // The date the field was last filled with. `course.retention_until` can move on
  // while the page is open, so it can't tell whether the date was changed here.
  const [filledDate, setFilledDate] = useState(course.retention_until);

  const schema = useMemo(
    () =>
      z.object({
        name: z
          .string()
          .trim()
          .min(1, t("form.nameRequired"))
          .max(NAME_MAX, t("form.tooLong", { max: NAME_MAX })),
        code: z
          .string()
          .trim()
          .min(1, t("form.codeRequired"))
          .max(SHORT_MAX, t("form.tooLong", { max: SHORT_MAX })),
        term: z
          .string()
          .trim()
          .min(1, t("form.termRequired"))
          .max(SHORT_MAX, t("form.tooLong", { max: SHORT_MAX })),
        data_mode: z.enum(DATA_MODES),
        retention_until: z
          .string()
          .regex(/^\d{4}-\d{2}-\d{2}$/, t("data.retentionRequired"))
          // ISO dates compare correctly as strings. Only a new date must be in
          // the future, so a course already past its date can still be renamed.
          .refine((value) => value === filledDate || value > vietnamToday(), t("data.retentionFuture")),
      }),
    [t, filledDate],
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
    defaultValues: {
      name: course.name,
      code: course.code,
      term: course.term,
      data_mode: course.data_mode,
      retention_until: course.retention_until,
    },
  });

  const busy = updateCourse.isPending;
  // The earliest date the picker offers: the day after today in Vietnam,
  // worked out once when the form opens.
  const [tomorrow] = useState(() => vietnamToday(new Date(Date.now() + 24 * 60 * 60 * 1000)));
  const isOwner = course.my_role === "owner";
  const earliest = !isOwner && course.retention_until > tomorrow ? course.retention_until : tomorrow;

  /** Resolves once the server has answered; an error is shown here, never thrown. */
  async function save(values: UpdateCourseRequest) {
    setFormError(null);
    setSaved(false);
    const request = updateCourse.mutateAsync(values, {
      onSuccess: (updated) => {
        reset({
          name: updated.name,
          code: updated.code,
          term: updated.term,
          data_mode: updated.data_mode,
          retention_until: updated.retention_until,
        });
        setFilledDate(updated.retention_until);
        setSaved(true);
      },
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
            } else if (named[0] !== "data_mode") {
              setFocus(named[0]!);
            }
            break;
          }
          case "unauthenticated":
            window.location.assign(signInPathFor(window.location.pathname));
            break;
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          default:
            // For example a conflict: "COSC2200 already exists for 2026C."
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.code === "internal_error" ? error.requestId : null,
            });
        }
      },
    });
    await request.catch(() => {});
  }

  const onSubmit = handleSubmit(({ retention_until, ...values }) => {
    const changes = retention_until === filledDate ? values : { ...values, retention_until };
    if (course.data_mode === "real" && values.data_mode === "demo") setPendingDemo(changes);
    else void save(changes);
  }, () => setFormError(null));

  return (
    <form noValidate onSubmit={onSubmit} aria-busy={busy} className="max-w-[860px]">
      <SectionHeading>{t("course.title")}</SectionHeading>
      {formError ? (
        <Notice tone="error" className="mt-4">
          {formError.message}
          {formError.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}
      <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-[2fr_1fr_1fr]">
        <Field id="settings-name" label={t("course.name")} error={errors.name?.message}>
          <Input autoComplete="off" {...register("name")} />
        </Field>
        <Field id="settings-code" label={t("course.code")} error={errors.code?.message}>
          <Input autoComplete="off" spellCheck={false} {...register("code")} />
        </Field>
        <Field id="settings-term" label={t("course.term")} error={errors.term?.message}>
          <Input autoComplete="off" spellCheck={false} {...register("term")} />
        </Field>
      </div>

      <SectionHeading>{t("data.title")}</SectionHeading>
      <RadioGroup legend={t("data.dataMode")} className="mt-4">
        <RadioItem value="real" label={tCourses("dataMode.real")} description={t("data.realHelp")} {...register("data_mode")} />
        <RadioItem value="demo" label={tCourses("dataMode.demo")} description={t("data.demoHelp")} {...register("data_mode")} />
        <span className="text-13 text-ink-muted">{t("data.modeNote")}</span>
      </RadioGroup>
      <Field
        id="settings-retention"
        label={t("data.retention")}
        help={
          isOwner ? (
            t("data.retentionHelp")
          ) : (
            <>
              {t("data.retentionHelp")}{" "}
              {t("data.retentionOwnerOnly", { date: formatDate(course.retention_until) })}
            </>
          )
        }
        error={errors.retention_until?.message}
        className="mt-4.5 w-[280px]"
      >
        <Input type="date" min={earliest} {...register("retention_until")} />
      </Field>

      <div className="mt-5 flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={busy}>
          {busy ? t("saving") : t("save")}
        </Button>
        {saved ? (
          <span role="status" className="text-ink-soft">
            {t("saved")}
          </span>
        ) : null}
      </div>

      <ConfirmDialog
        open={pendingDemo !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDemo(null);
        }}
        title={t("toDemo.title", { code: course.code })}
        description={t("toDemo.body")}
        confirmLabel={t("toDemo.confirm")}
        // The dialog stays until the save is done, so focus can go back to Save changes.
        onConfirm={() => (pendingDemo ? save(pendingDemo) : undefined)}
      />
    </form>
  );
}
