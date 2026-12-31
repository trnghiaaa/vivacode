"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { EmptyState, LoadingState, SkeletonLines } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { AuditLog } from "@/features/courses/audit-log";
import { CourseFrame } from "@/features/courses/course-frame";
import { CourseSettingsForm } from "@/features/courses/course-settings-form";
import { DeleteData } from "@/features/courses/delete-data";
import { ApiError } from "@/lib/api/client";
import { useTransferOwnership } from "@/lib/api/course-settings";
import { courseQueryKey } from "@/lib/api/courses";
import { useLeaveDeleted } from "@/lib/api/deleted";
import type { CourseDetail } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * L4 · Course settings, /courses/[courseId]/settings (design section 13).
 * Lecturers only (M1); the route guard sends other roles to No access.
 *
 * In order, as drawn:
 * 1. Course and Data and retention: one form, Save changes.
 * 2. Transfer ownership: owner only. The new owner must be a co-owner.
 * 3. Audit log (M18): read-only, filtered by person and type of change.
 * 4. Delete data: one student's data, all course data and the course itself
 *    (both owner only). Once the course is deleted, back to Courses (L1).
 *
 * A lecturer account that is only a tutor in this course sees a short
 * explanation instead, since course settings belong to its lecturers.
 */
export function SettingsView({ courseId }: { courseId: string }) {
  const t = useTranslations("settings.delete");
  const { leaving, leave } = useLeaveDeleted();
  if (leaving) {
    return (
      <LoadingState label={leaving.message} className="mt-0">
        <SkeletonLines lines={6} />
      </LoadingState>
    );
  }

  const deleted = (course: CourseDetail) =>
    leave({ href: "/courses", message: t("courseDone", { code: course.code }), forget: courseQueryKey(course.id) });

  return (
    <CourseFrame courseId={courseId} section="settings" skeleton={<SkeletonLines lines={6} />}>
      {(course) => (course.my_role === "tutor" ? <TutorNotice course={course} /> : <Settings course={course} onDeleted={() => deleted(course)} />)}
    </CourseFrame>
  );
}

function TutorNotice({ course }: { course: CourseDetail }) {
  const t = useTranslations("settings");
  return (
    <EmptyState
      title={t("tutorTitle")}
      action={
        <Button asChild>
          <Link href={`/courses/${course.id}`}>{t("backToCourse")}</Link>
        </Button>
      }
    >
      {t("tutorBody")}
    </EmptyState>
  );
}

function Settings({ course, onDeleted }: { course: CourseDetail; onDeleted: () => void }) {
  // After a transfer this person is a co-owner, so the section is replaced by its outcome.
  const [transferredTo, setTransferredTo] = useState<string | null>(null);
  return (
    <>
      <CourseSettingsForm key={course.id} course={course} />
      {course.my_role === "owner" ? (
        <TransferOwnership course={course} onTransferred={setTransferredTo} />
      ) : transferredTo ? (
        <Transferred name={transferredTo} />
      ) : null}
      <AuditLog course={course} />
      <DeleteData course={course} onDeleted={onDeleted} />
    </>
  );
}

/* What the transfer section becomes. It takes the focus, since the button that had it is gone. */
function Transferred({ name }: { name: string }) {
  const t = useTranslations("settings.transfer");
  const section = useRef<HTMLElement>(null);
  useEffect(() => section.current?.focus(), []);
  return (
    <section ref={section} tabIndex={-1} aria-labelledby="transfer-title" className="max-w-[860px]">
      <SectionHeading>
        <span id="transfer-title">{t("title")}</span>
      </SectionHeading>
      <Notice status className="mt-4">
        {t("done", { name })}
      </Notice>
    </section>
  );
}

function TransferOwnership({
  course,
  onTransferred,
}: {
  course: CourseDetail;
  onTransferred: (newOwnerName: string) => void;
}) {
  const t = useTranslations("settings.transfer");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const transfer = useTransferOwnership(course.id);
  const coOwners = course.staff.filter((s) => s.role === "co_owner");
  const [userId, setUserId] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string | null } | null>(null);

  // The first one until another is chosen, or when the one chosen is no longer a co-owner.
  const chosen = coOwners.find((s) => s.id === userId) ?? coOwners[0];

  async function confirm() {
    if (!chosen) return;
    setError(null);
    try {
      // Resolves once the course has reloaded with this person as a co-owner.
      await transfer.mutateAsync({ user_id: chosen.id });
      onTransferred(chosen.display_name);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "unauthenticated") {
        window.location.assign(signInPathFor(window.location.pathname));
        return;
      }
      const apiError = caught instanceof ApiError ? caught : null;
      setError({
        message:
          apiError?.code === "network_error"
            ? tErrors("network_error")
            : apiError?.hasServerMessage
              ? (apiError.fields.user_id ?? apiError.message)
              : tErrors("internal_error"),
        requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
      });
    }
  }

  return (
    <section aria-labelledby="transfer-title" className="max-w-[860px]">
      <SectionHeading>
        <span id="transfer-title">{t("title")}</span>
      </SectionHeading>
      {error ? (
        <Notice tone="error" className="mt-4">
          {error.message}
          {error.requestId ? <span className="mt-1 block text-13">{tStates("requestId", { id: error.requestId })}</span> : null}
        </Notice>
      ) : null}
      {coOwners.length === 0 ? (
        <p className="m-0 mt-4 text-ink-soft">
          {t.rich("noCoOwners", { link: (chunks) => <Link href={`/courses/${course.id}/people`} className="underline">{chunks}</Link> })}
        </p>
      ) : (
        <div className="mt-4 flex flex-wrap items-start gap-3">
          <Field id="transfer-to" label={t("newOwner")} help={t("help")} className="w-[280px]">
            <NativeSelect value={chosen?.id ?? ""} onChange={(event) => setUserId(event.target.value)}>
              {coOwners.map((s) => (
                <NativeSelectOption key={s.id} value={s.id}>
                  {t("coOwner", { name: s.display_name })}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          {/* Lines the button up with the select, under the label. */}
          <Button variant="secondary" className="mt-[27px]" disabled={!chosen} onClick={() => setConfirming(true)}>
            {t("submit")}
          </Button>
        </div>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={chosen ? t("confirmTitle", { name: chosen.display_name, code: course.code }) : ""}
        description={t("confirmBody")}
        confirmLabel={t("confirm")}
        onConfirm={confirm}
      />
    </section>
  );
}
