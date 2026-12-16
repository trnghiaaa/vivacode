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
import { useAddStudent } from "@/lib/api/people";
import type { CourseStudent } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * Add a student, inside the inline panel on People and invites (L3): name,
 * student ID and email, the same columns as the CSV import. Adding does not
 * email anyone; the invite is sent from the students table.
 */

const FIELDS = ["name", "student_id", "email"] as const;

/** A student's name is 1 to 100 characters, their student ID 1 to 50 (design section 11). */
const NAME_MAX = 100;
const STUDENT_ID_MAX = 50;

type FormError = { message: string; requestId?: string | null };

export function AddStudentForm({
  courseId,
  onAdded,
}: {
  courseId: string;
  onAdded: (student: CourseStudent) => void;
}) {
  const t = useTranslations("people.addForm");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const addStudent = useAddStudent(courseId);
  const [formError, setFormError] = useState<FormError | null>(null);

  const schema = useMemo(
    () =>
      z.object({
        name: z
          .string()
          .trim()
          .min(1, t("nameRequired"))
          .max(NAME_MAX, t("tooLong", { max: NAME_MAX })),
        student_id: z
          .string()
          .trim()
          .min(1, t("studentIdRequired"))
          .max(STUDENT_ID_MAX, t("tooLong", { max: STUDENT_ID_MAX })),
        email: z.string().trim().min(1, t("emailRequired")).pipe(z.email(t("emailInvalid"))),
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
    defaultValues: { name: "", student_id: "", email: "" },
  });

  // The panel opens on a click: start typing straight away.
  useEffect(() => setFocus("name"), [setFocus]);

  const busy = addStudent.isPending;

  const onSubmit = handleSubmit((values) => {
    setFormError(null);
    addStudent.mutate(values, {
      onSuccess: onAdded,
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
            window.location.assign(signInPathFor(window.location.pathname));
            break;
          case "network_error":
            setFormError({ message: tErrors("network_error") });
            break;
          default:
            // For example a conflict: "s3900001@student.example.edu is already in ISYS2101."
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

      <div className="grid grid-cols-1 gap-4 md:grid-cols-[1.2fr_0.8fr_1.4fr]">
        <Field id="student-name" label={t("name")} error={errors.name?.message}>
          <Input placeholder={t("namePlaceholder")} autoComplete="off" {...register("name")} />
        </Field>
        <Field id="student-id" label={t("studentId")} error={errors.student_id?.message}>
          <Input placeholder={t("studentIdPlaceholder")} autoComplete="off" spellCheck={false} {...register("student_id")} />
        </Field>
        <Field id="student-email" label={t("email")} error={errors.email?.message}>
          <Input
            type="email"
            placeholder={t("emailPlaceholder")}
            autoComplete="off"
            spellCheck={false}
            {...register("email")}
          />
        </Field>
      </div>

      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("submitting") : t("submit")}
        </Button>
      </div>
    </form>
  );
}
