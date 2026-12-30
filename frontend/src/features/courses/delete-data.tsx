"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { DeleteButton } from "@/components/delete-button";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { SectionHeading } from "@/components/section-heading";
import { ApiError } from "@/lib/api/client";
import { useDeleteCourse, useDeleteCourseData, useDeleteStudentData } from "@/lib/api/course-settings";
import { usePeople } from "@/lib/api/people";
import type { CourseDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * Delete data on Course settings (L4, M1): one student's data (any lecturer; also
 * a removed student's), and all course data now (owner only). Both cannot be undone, so each
 * button stays disabled until the course code is typed, as drawn, in place
 * of a separate dialog.
 *
 * Under them, the course itself (M2, owner only), which the other two keep.
 * It asks for the code in a dialog that lists what goes with the course.
 */

type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

export function DeleteData({ course, onDeleted }: { course: CourseDetail; onDeleted: () => void }) {
  const t = useTranslations("settings.delete");
  const isOwner = course.my_role === "owner";

  return (
    <section aria-labelledby="delete-data-title" className="max-w-[860px]">
      <SectionHeading>
        <span id="delete-data-title">{t("title")}</span>
      </SectionHeading>
      <div className="mt-4 grid grid-cols-1 gap-8 md:grid-cols-2">
        <DeleteStudentData course={course} />
        {isOwner ? (
          <DeleteCourseData course={course} />
        ) : (
          <div className="flex flex-col gap-3">
            <span className="font-semibold">{t("allTitle")}</span>
            <span className="text-ink-soft">{t("allOwnerOnly")}</span>
          </div>
        )}
      </div>
      <div className="mt-8 flex flex-col gap-3 border-t border-line pt-6">
        <span className="font-semibold">{t("courseTitle")}</span>
        {isOwner ? (
          <DeleteCourse course={course} onDeleted={onDeleted} />
        ) : (
          <span className="text-ink-soft">{t("courseOwnerOnly")}</span>
        )}
      </div>
    </section>
  );
}

function DeleteCourse({ course, onDeleted }: { course: CourseDetail; onDeleted: () => void }) {
  const t = useTranslations("settings.delete");
  const deleteCourse = useDeleteCourse(course.id);
  return (
    <>
      <span className="text-ink-soft">{t("courseBody")}</span>
      <div>
        <DeleteButton
          label={t("courseSubmit")}
          title={t("courseConfirmTitle", { code: course.code, name: course.name })}
          description={t("courseConfirmBody")}
          confirmText={course.code}
          onDelete={async () => {
            await deleteCourse.mutateAsync();
            onDeleted();
          }}
        />
      </div>
    </>
  );
}

function useOutcome() {
  const tErrors = useTranslations("apiErrors");
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  function failed(error: unknown) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    setOutcome({
      tone: "error",
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  return { outcome, setOutcome, failed };
}

function OutcomeNotice({ outcome }: { outcome: Outcome | null }) {
  const tStates = useTranslations("states");
  if (!outcome) return null;
  return (
    <Notice tone={outcome.tone} status={outcome.tone === "info"}>
      {outcome.message}
      {outcome.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span> : null}
    </Notice>
  );
}

function DeleteStudentData({ course }: { course: CourseDetail }) {
  const t = useTranslations("settings.delete");
  const people = usePeople(course.id);
  const deleteStudentData = useDeleteStudentData(course.id);
  const { outcome, setOutcome, failed } = useOutcome();
  const [studentId, setStudentId] = useState("");
  const [typed, setTyped] = useState("");

  // Students removed from the course are listed too, for as long as their data is in it.
  const students = [
    ...(people.data?.students ?? []).map((s) => ({ id: s.id, name: s.name, label: `${s.name} (${s.student_id})` })),
    ...(people.data?.removed_students ?? []).map((s) => ({ id: s.id, name: s.name, label: t("removedStudent", s) })),
  ];
  const busy = deleteStudentData.isPending;
  // Someone who left with no data while the page was open is no longer listed.
  const chosen = students.find((s) => s.id === studentId);
  const ready = chosen !== undefined && typed === course.code;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;
    const { name } = chosen;
    setOutcome(null);
    deleteStudentData.mutate(chosen.id, {
      onSuccess: () => {
        setStudentId("");
        setTyped("");
        setOutcome({ tone: "info", message: t("studentDone", { name }) });
      },
      onError: (error) => {
        // If the lecturer lost their own place instead, the course reloads as not found.
        if (error.code === "not_found") setOutcome({ tone: "error", message: t("studentGone", { name }) });
        else failed(error);
      },
    });
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={busy} className="flex flex-col gap-3">
      <span className="font-semibold">{t("studentTitle")}</span>
      <span className="text-ink-soft">{t("studentBody")}</span>
      <Field id="delete-student" label={t("student")} help={people.isError ? t("studentsError") : undefined}>
        <NativeSelect value={chosen?.id ?? ""} onChange={(event) => setStudentId(event.target.value)} disabled={!people.data}>
          <NativeSelectOption value="">{people.isPending ? t("loadingStudents") : t("chooseStudent")}</NativeSelectOption>
          {students.map((s) => (
            <NativeSelectOption key={s.id} value={s.id}>
              {s.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <Field id="delete-student-confirm" label={t("typeCode", { code: course.code })}>
        <Input autoComplete="off" spellCheck={false} value={typed} onChange={(event) => setTyped(event.target.value)} />
      </Field>
      <div>
        <Button type="submit" variant="secondary" disabled={!ready || busy}>
          {busy ? t("deleting") : t("studentSubmit")}
        </Button>
      </div>
      <OutcomeNotice outcome={outcome} />
    </form>
  );
}

function DeleteCourseData({ course }: { course: CourseDetail }) {
  const t = useTranslations("settings.delete");
  const deleteCourseData = useDeleteCourseData(course.id);
  const { outcome, setOutcome, failed } = useOutcome();
  const [typed, setTyped] = useState("");

  const busy = deleteCourseData.isPending;
  const ready = typed === course.code;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setOutcome(null);
    deleteCourseData.mutate(undefined, {
      onSuccess: () => {
        setTyped("");
        setOutcome({ tone: "info", message: t("allDone", { code: course.code }) });
      },
      onError: failed,
    });
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={busy} className="flex flex-col gap-3">
      <span className="font-semibold">{t("allTitle")}</span>
      <span className="text-ink-soft">{t("allBody")}</span>
      <Field id="delete-all-confirm" label={t("typeCode", { code: course.code })}>
        <Input autoComplete="off" spellCheck={false} value={typed} onChange={(event) => setTyped(event.target.value)} />
      </Field>
      <div>
        <Button type="submit" variant="secondary" disabled={!ready || busy}>
          {busy ? t("deleting") : t("allSubmit")}
        </Button>
      </div>
      <OutcomeNotice outcome={outcome} />
    </form>
  );
}
