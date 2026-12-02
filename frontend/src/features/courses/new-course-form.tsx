"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioItem } from "@/components/ui/radio-group";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { ApiError } from "@/lib/api/client";
import { useCreateCourse } from "@/lib/api/courses";
import type { CourseSummary, DataMode } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * New course, inside the inline panel on Courses (L1, design section 13):
 * name, code, term and data mode, with a plain note on what each mode sends
 * to which AI service (design section 9).
 *
 * Real students is chosen to start with: a course made for a real class by
 * mistake in Demo mode would send student code to Gemini's free tier, while
 * the other mistake costs nothing. The retention date is not asked here; the
 * server sets it 6 months ahead and it can be changed in Course settings (L4).
 */

/** Course.name is 1 to 200 characters (design section 11); code and term 1 to 50, as the backend checks (ShortText). */
const NAME_MAX = 200;
const SHORT_MAX = 50;

const DATA_MODES: readonly DataMode[] = ["real", "demo"];

type FormError = { message: string; requestId?: string | null };

export function NewCourseForm({ onCreated }: { onCreated: (course: CourseSummary) => void }) {
  const t = useTranslations("courses");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const createCourse = useCreateCourse();
  const [formError, setFormError] = useState<FormError | null>(null);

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
    defaultValues: { name: "", code: "", term: "", data_mode: "real" },
  });

  // The panel opens on a click: start typing straight away.
  useEffect(() => setFocus("name"), [setFocus]);

  const busy = createCourse.isPending;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    createCourse.mutate(values, {
      onSuccess: onCreated,
      onError: (error) => {
        if (!(error instanceof ApiError)) {
          setFormError({ message: tErrors("internal_error") });
          return;
        }
        switch (error.code) {
          case "validation_error": {
            const fieldNames = ["name", "code", "term", "data_mode"] as const;
            const named = fieldNames.filter((name) => error.fields[name]);
            for (const name of named) setError(name, { message: error.fields[name] });
            if (named.length === 0) {
              setFormError({ message: error.hasServerMessage ? error.message : tErrors("internal_error") });
            } else if (named[0] !== "data_mode") {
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
            // For example a conflict: "ISYS2101 already exists for 2027A."
            setFormError({
              message: error.hasServerMessage ? error.message : tErrors("internal_error"),
              requestId: error.code === "internal_error" ? error.requestId : null,
            });
        }
      },
    });
  });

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

      <div className="grid grid-cols-1 gap-4 md:grid-cols-[2fr_1fr_1fr]">
        <Field id="course-name" label={t("form.name")} error={errors.name?.message}>
          <Input placeholder={t("form.namePlaceholder")} autoComplete="off" {...register("name")} />
        </Field>
        <Field id="course-code" label={t("form.code")} error={errors.code?.message}>
          <Input placeholder={t("form.codePlaceholder")} autoComplete="off" spellCheck={false} {...register("code")} />
        </Field>
        <Field id="course-term" label={t("form.term")} error={errors.term?.message}>
          <Input placeholder={t("form.termPlaceholder")} autoComplete="off" spellCheck={false} {...register("term")} />
        </Field>
      </div>

      <RadioGroup legend={t("form.dataMode")} aria-describedby={errors.data_mode ? "course-mode-error" : undefined}>
        <RadioItem value="real" label={t("dataMode.real")} description={t("form.realHelp")} {...register("data_mode")} />
        <RadioItem value="demo" label={t("dataMode.demo")} description={t("form.demoHelp")} {...register("data_mode")} />
        {errors.data_mode ? (
          <span id="course-mode-error" className="text-13 text-danger">
            {errors.data_mode.message}
          </span>
        ) : null}
      </RadioGroup>

      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("form.submitting") : t("form.submit")}
        </Button>
      </div>
    </form>
  );
}
