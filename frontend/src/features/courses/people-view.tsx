"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable, type Column } from "@/components/data-table";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { EmptyState, ErrorState, LoadingState, TableSkeleton } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { StatRow } from "@/components/stat-row";
import { StatusLabel, type MarkerState } from "@/components/status-marker";
import { AddStudentForm } from "@/features/courses/add-student-form";
import { CourseFrame } from "@/features/courses/course-frame";
import { ImportStudents } from "@/features/courses/import-students";
import { StaffInviteForm } from "@/features/courses/staff-invite-form";
import { ApiError } from "@/lib/api/client";
import {
  useInviteLink,
  usePeople,
  useRemoveMember,
  useResendInvite,
  useSendInvites,
} from "@/lib/api/people";
import type { CourseDetail, CoursePeople, CourseStaffEntry, CourseStudent, InviteStatus } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { formatDate, formatShortDate } from "@/lib/time";

/*
 * L3 · People and invites, /courses/[courseId]/people (design section 13).
 *
 * - The course header and tabs come from CourseFrame, with People current.
 * - Numbers: students, how many joined, invites not sent, and staff.
 * - Students: name, student ID, email, team, invite status. Lecturers import
 *   from CSV or add one student (inline panels), send the invites not sent
 *   yet, and per row send, resend, copy a link, or remove.
 * - Staff: owner, co-owners and tutors, with pending invites. Lecturers
 *   invite a tutor or co-owner by email, resend a pending invite or copy
 *   its link, and remove anyone but the owner and themselves.
 * - Tutors see the same tables read-only (M1).
 * - Accommodations (S5) are not part of the 20 core features, so the
 *   mockup's Accommodation column and Edit are left out.
 * - The result of a row action shows as one message above its table.
 */

/**
 * "Send invites" sends at most this many at once: the course's limit is 100
 * emailed invites per hour (design section 12, Limits), and a request over it
 * is refused whole. The rest are sent with the next click.
 */
export const INVITES_PER_SEND = 100;

type Section = "students" | "staff";
type Message = { section: Section; tone: "info" | "error"; content: React.ReactNode; requestId?: string | null };
type Removing = { id: string; name: string; section: Section };

export function PeopleView({ courseId, myUserId }: { courseId: string; myUserId: string }) {
  const t = useTranslations("people.students.columns");
  const columns = [t("name"), t("studentId"), t("email"), t("team"), t("invite")];
  return (
    <CourseFrame courseId={courseId} section="people" skeleton={<TableSkeleton columns={columns} rows={4} />}>
      {(course) => <People course={course} myUserId={myUserId} />}
    </CourseFrame>
  );
}

function People({ course, myUserId }: { course: CourseDetail; myUserId: string }) {
  const t = useTranslations("people");
  const tErrors = useTranslations("apiErrors");
  const people = usePeople(course.id);

  if (people.isPending || (people.isError && people.isFetching)) {
    const tc = (key: string) => t(`students.columns.${key}`);
    return (
      <LoadingState label={t("loading")} className="mt-5">
        <TableSkeleton columns={[tc("name"), tc("studentId"), tc("email"), tc("team"), tc("invite")]} rows={4} />
      </LoadingState>
    );
  }

  if (people.isError) {
    return (
      <ErrorState
        title={t("loadError")}
        onRetry={() => void people.refetch()}
        requestId={people.error.code === "internal_error" ? (people.error.requestId ?? undefined) : undefined}
      >
        {tErrors(people.error.code === "network_error" ? "network_error" : "internal_error")}
      </ErrorState>
    );
  }

  return <LoadedPeople course={course} people={people.data} myUserId={myUserId} />;
}

function LoadedPeople({ course, people, myUserId }: { course: CourseDetail; people: CoursePeople; myUserId: string }) {
  const t = useTranslations("people");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const canManage = course.my_role !== "tutor";

  const sendInvites = useSendInvites(course.id);
  const resendInvite = useResendInvite(course.id);
  const inviteLink = useInviteLink();
  const removeMember = useRemoveMember(course.id);

  const [panel, setPanel] = useState<"import" | "add" | null>(null);
  const returnFocus = useRef<"import" | "add" | null>(null);
  const importButton = useRef<HTMLButtonElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const [message, setMessage] = useState<Message | null>(null);
  /** The row action waiting on the server, e.g. "resend:u7", so only its button shows busy. */
  const [pending, setPending] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Removing | null>(null);

  // When a panel closes, put focus back on the button that opened it.
  useEffect(() => {
    if (panel === null && returnFocus.current) {
      (returnFocus.current === "import" ? importButton : addButton).current?.focus();
      returnFocus.current = null;
    }
  }, [panel]);

  function openPanel(which: "import" | "add") {
    setMessage(null);
    setPanel(which);
  }

  function closePanel() {
    returnFocus.current = panel;
    setPanel(null);
  }

  function done(section: Section, content: React.ReactNode) {
    setMessage({ section, tone: "info", content });
  }

  function failed(section: Section, error: unknown) {
    if (error instanceof ApiError && error.code === "unauthenticated") {
      window.location.assign(signInPathFor(window.location.pathname));
      return;
    }
    const apiError = error instanceof ApiError ? error : null;
    // The server's own message is safe to show (guide 6.1) and says more, for
    // example "Too many invites sent for this course" for the hourly limit.
    const content =
      apiError?.code === "network_error"
        ? tErrors("network_error")
        : apiError?.hasServerMessage
          ? apiError.message
          : apiError?.code === "rate_limited"
            ? tErrors("rate_limited")
            : tErrors("internal_error");
    setMessage({
      section,
      tone: "error",
      content,
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    });
  }

  /** Runs one row or section action: marks it busy, clears the last message, reports the outcome. */
  async function run(key: string, section: Section, action: () => Promise<React.ReactNode>) {
    setPending(key);
    setMessage(null);
    try {
      done(section, await action());
    } catch (error) {
      failed(section, error);
    } finally {
      setPending(null);
    }
  }

  const { students, staff } = people;
  const notSent = students.filter((s) => s.invite_status === "not_sent");
  const joined = students.filter((s) => s.invite_status === "joined").length;
  const joinedStaff = staff.filter((s) => s.invite_status === "joined");
  const lecturerCount = joinedStaff.filter((s) => s.role !== "tutor").length;

  const sendOne = (student: CourseStudent) =>
    run(`send:${student.id}`, "students", async () => {
      // The server counts the emails that went out; 0 when the email failed or the hourly limit is used up.
      const result = await sendInvites.mutateAsync({ student_ids: [student.id] });
      return result.sent > 0 ? t("done.inviteSent", { name: student.name }) : t("done.inviteNotSent", { name: student.name });
    });

  const resend = (inviteId: string, name: string, section: Section) =>
    run(`resend:${inviteId}`, section, async () => {
      const result = await resendInvite.mutateAsync(inviteId);
      return t(result.sent > 0 ? "done.inviteResent" : "done.inviteNotSent", { name });
    });

  const copyLink = (inviteId: string, name: string, section: Section) =>
    run(`link:${inviteId}`, section, async () => {
      const link = await inviteLink.mutateAsync(inviteId);
      const values = { name, date: formatDate(link.expires_at) };
      try {
        await navigator.clipboard.writeText(link.url);
        return t("done.linkCopied", values);
      } catch {
        // No clipboard (blocked, or not a secure page): show the link to copy by hand.
        return (
          <>
            {t("done.linkToCopy", values)} <span className="break-all font-mono text-13">{link.url}</span>
          </>
        );
      }
    });

  const sendBatch = notSent.slice(0, INVITES_PER_SEND);

  const sendAll = () =>
    run("send:all", "students", async () => {
      const result = await sendInvites.mutateAsync({ student_ids: sendBatch.map((s) => s.id) });
      const left = notSent.length - sendBatch.length;
      if (result.sent === 0) return t("done.invitesNoneSent");
      return left > 0
        ? t("done.invitesSentSome", { count: result.sent, left })
        : t("done.invitesSent", { count: result.sent });
    });

  async function confirmRemove() {
    if (!removing) return;
    const { id, name, section } = removing;
    await run(`remove:${id}`, section, async () => {
      await removeMember.mutateAsync(id);
      return t("done.removed", { name });
    });
  }

  const messageFor = (section: Section) =>
    message?.section === section ? (
      <Notice tone={message.tone} status={message.tone === "info"} className="mt-4">
        {message.content}
        {message.requestId ? (
          <span className="mt-1 block text-13">{tStates("requestId", { id: message.requestId })}</span>
        ) : null}
      </Notice>
    ) : null;

  const studentActions = canManage ? (
    <>
      {panel === null ? (
        <>
          <Button ref={importButton} variant="secondary" onClick={() => openPanel("import")}>
            {t("students.importCsv")}
          </Button>
          <Button ref={addButton} variant="secondary" onClick={() => openPanel("add")}>
            {t("students.add")}
          </Button>
        </>
      ) : null}
      {notSent.length > 0 ? (
        <Button onClick={() => void sendAll()} disabled={pending !== null}>
          {pending === "send:all" ? t("students.sendingInvites") : t("students.sendInvites", { count: sendBatch.length })}
        </Button>
      ) : null}
    </>
  ) : undefined;

  return (
    <>
      <StatRow
        className="mt-5"
        label={t("stats.label", { code: course.code })}
        stats={[
          { label: t("stats.students"), value: students.length },
          { label: t("stats.joined"), value: joined, unit: t("stats.ofStudents", { count: students.length }) },
          { label: t("stats.notSent"), value: notSent.length },
          {
            label: t("stats.staff"),
            value: joinedStaff.length,
            unit: t("stats.staffMix", { lecturers: lecturerCount, tutors: joinedStaff.length - lecturerCount }),
          },
        ]}
      />

      <SectionHeading aside={studentActions}>{t("students.title")}</SectionHeading>

      {panel === "import" ? (
        <InlinePanel title={t("importForm.title")} onCancel={closePanel} className="mt-4">
          <ImportStudents
            courseId={course.id}
            onImported={(result) => {
              closePanel();
              done("students", t("done.imported", result));
            }}
          />
        </InlinePanel>
      ) : panel === "add" ? (
        <InlinePanel title={t("addForm.title")} onCancel={closePanel} className="mt-4">
          <AddStudentForm
            courseId={course.id}
            onAdded={(student) => {
              closePanel();
              done("students", t("done.added", { name: student.name }));
            }}
          />
        </InlinePanel>
      ) : null}

      {messageFor("students")}

      {students.length === 0 ? (
        panel ? null : canManage ? (
          <EmptyState title={t("students.emptyTitle")} className="mt-4 border-t-0">
            {t("students.emptyBody")}
          </EmptyState>
        ) : (
          <EmptyState title={t("students.emptyTutorTitle")} className="mt-4 border-t-0">
            {t("students.emptyTutorBody")}
          </EmptyState>
        )
      ) : (
        <StudentsTable
          students={students}
          canManage={canManage}
          pending={pending}
          onSend={(s) => void sendOne(s)}
          onResend={(s) => void resend(s.invite_id!, s.name, "students")}
          onCopyLink={(s) => void copyLink(s.invite_id!, s.name, "students")}
          onRemove={(s) => setRemoving({ id: s.id, name: s.name, section: "students" })}
        />
      )}

      <SectionHeading
        aside={
          canManage ? (
            <StaffInviteForm
              courseId={course.id}
              onInvited={(invite, emailed) =>
                done(
                  "staff",
                  emailed
                    ? t("done.staffInvited", { email: invite.email, role: t(`staff.roleName.${invite.role}`) })
                    : t("done.inviteNotSent", { name: invite.email }),
                )
              }
            />
          ) : undefined
        }
        className="items-start"
      >
        {t("staff.title")}
      </SectionHeading>

      {messageFor("staff")}

      <StaffTable
        staff={staff}
        canManage={canManage}
        myUserId={myUserId}
        pending={pending}
        onResend={(s) => void resend(s.invite_id!, s.email, "staff")}
        onCopyLink={(s) => void copyLink(s.invite_id!, s.email, "staff")}
        onRemove={(s) => setRemoving({ id: s.id, name: s.display_name ?? s.email, section: "staff" })}
      />

      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
        }}
        title={
          removing
            ? t(removing.section === "students" ? "removeStudent.title" : "removeStaff.title", {
                name: removing.name,
                code: course.code,
              })
            : ""
        }
        description={removing?.section === "students" ? t("removeStudent.body") : t("removeStaff.body")}
        confirmLabel={removing?.section === "students" ? t("removeStudent.confirm") : t("removeStaff.confirm")}
        onConfirm={confirmRemove}
      />
    </>
  );
}

/* An email address that may wrap only after its "@", so a narrow table never splits a word in two. */
function Email({ address }: { address: string }) {
  const at = address.indexOf("@");
  if (at < 0) return <>{address}</>;
  return (
    <>
      {address.slice(0, at + 1)}
      <wbr />
      {address.slice(at + 1)}
    </>
  );
}

const inviteMarker: Record<InviteStatus, MarkerState> = { joined: "done", sent: "partial", not_sent: "todo" };

function StudentsTable({
  students,
  canManage,
  pending,
  onSend,
  onResend,
  onCopyLink,
  onRemove,
}: {
  students: CourseStudent[];
  canManage: boolean;
  pending: string | null;
  onSend: (student: CourseStudent) => void;
  onResend: (student: CourseStudent) => void;
  onCopyLink: (student: CourseStudent) => void;
  onRemove: (student: CourseStudent) => void;
}) {
  const t = useTranslations("people.students");
  const busy = pending !== null;

  const columns: Column<CourseStudent>[] = [
    { key: "name", header: t("columns.name"), cell: (s) => <span className="font-semibold">{s.name}</span> },
    { key: "studentId", header: t("columns.studentId"), cell: (s) => s.student_id },
    { key: "email", header: t("columns.email"), cell: (s) => <Email address={s.email} /> },
    {
      key: "team",
      header: t("columns.team"),
      cell: (s) => s.team ?? <span className="text-ink-muted">{t("noTeam")}</span>,
    },
    {
      key: "invite",
      header: t("columns.invite"),
      cellClassName: "whitespace-nowrap",
      cell: (s) => (
        <StatusLabel state={inviteMarker[s.invite_status]}>
          {s.invite_status === "sent"
            ? t("invite.sent", { date: s.invite_sent_at ? formatShortDate(s.invite_sent_at) : "" })
            : t(`invite.${s.invite_status}`)}
        </StatusLabel>
      ),
    },
  ];

  if (canManage) {
    columns.push({
      key: "actions",
      header: <span className="sr-only">{t("columns.actions")}</span>,
      cellClassName: "whitespace-nowrap text-right",
      cell: (s) => (
        <span role="group" aria-label={t("actionsFor", { name: s.name })} className="inline-flex gap-3.5">
          {s.invite_status === "not_sent" ? (
            <Button variant="link" disabled={busy} onClick={() => onSend(s)}>
              {t("sendInvite")}
            </Button>
          ) : null}
          {s.invite_status === "sent" && s.invite_id ? (
            <>
              <Button variant="link" disabled={busy} onClick={() => onResend(s)}>
                {t("resend")}
              </Button>
              <Button variant="link" disabled={busy} onClick={() => onCopyLink(s)}>
                {t("copyLink")}
              </Button>
            </>
          ) : null}
          <Button variant="link" disabled={busy} onClick={() => onRemove(s)}>
            {t("remove")}
          </Button>
        </span>
      ),
    });
  }

  return <DataTable className="mt-1" label={t("title")} columns={columns} rows={students} getRowKey={(s) => s.id} />;
}

function StaffTable({
  staff,
  canManage,
  myUserId,
  pending,
  onResend,
  onCopyLink,
  onRemove,
}: {
  staff: CourseStaffEntry[];
  canManage: boolean;
  myUserId: string;
  pending: string | null;
  onResend: (entry: CourseStaffEntry) => void;
  onCopyLink: (entry: CourseStaffEntry) => void;
  onRemove: (entry: CourseStaffEntry) => void;
}) {
  const t = useTranslations("people.staff");
  const busy = pending !== null;

  const columns: Column<CourseStaffEntry>[] = [
    {
      key: "name",
      header: t("columns.name"),
      cell: (s) =>
        s.invite_status === "sent" ? (
          <StatusLabel state="partial" className="text-ink-muted">
            {t("invited", { date: s.invite_sent_at ? formatShortDate(s.invite_sent_at) : "" })}
          </StatusLabel>
        ) : (
          <span className="font-semibold">
            {s.id === myUserId ? t("you", { name: s.display_name ?? s.email }) : s.display_name}
          </span>
        ),
    },
    { key: "role", header: t("columns.role"), cell: (s) => t(`role.${s.role}`) },
    { key: "email", header: t("columns.email"), cell: (s) => <Email address={s.email} /> },
  ];

  if (canManage) {
    columns.push({
      key: "actions",
      header: <span className="sr-only">{t("columns.actions")}</span>,
      cellClassName: "whitespace-nowrap text-right",
      cell: (s) => {
        const action =
          s.invite_status === "sent" && s.invite_id ? (
            <>
              <Button variant="link" disabled={busy} onClick={() => onResend(s)}>
                {t("resend")}
              </Button>
              <Button variant="link" disabled={busy} onClick={() => onCopyLink(s)}>
                {t("copyLink")}
              </Button>
            </>
          ) : s.role !== "owner" && s.id !== myUserId ? (
            <Button variant="link" disabled={busy} onClick={() => onRemove(s)}>
              {t("remove")}
            </Button>
          ) : null;
        return action ? (
          <span role="group" aria-label={t("actionsFor", { name: s.display_name ?? s.email })} className="inline-flex gap-3.5">
            {action}
          </span>
        ) : null;
      },
    });
  }

  return <DataTable className="mt-1" label={t("title")} columns={columns} rows={staff} getRowKey={(s) => s.id} />;
}
