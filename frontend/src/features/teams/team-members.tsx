"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable, type Column } from "@/components/data-table";
import { Field } from "@/components/form-field";
import { InlinePanel } from "@/components/inline-panel";
import { Notice } from "@/components/notice";
import { EmptyState } from "@/components/page-states";
import { SectionHeading } from "@/components/section-heading";
import { ApiError } from "@/lib/api/client";
import { useAddMember, useMoveMember, useRemoveTeamMember } from "@/lib/api/teams";
import type { TeamDetail, TeamMember } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * 1 · Members, on Team and repo setup (L7, M2). Lecturers add a student who
 * is in no team yet, move a member to another team (with their Git emails),
 * or remove one. Moving and removing stop once questions are generated.
 * Tutors see the list only.
 */

type Panel = { kind: "add" } | { kind: "move"; member: TeamMember };
type Outcome = { tone: "info" | "error"; message: string; requestId?: string | null };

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
      message:
        apiError?.code === "network_error"
          ? tErrors("network_error")
          : apiError?.hasServerMessage
            ? apiError.message
            : tErrors("internal_error"),
      requestId: apiError?.code === "internal_error" ? apiError.requestId : null,
    };
  };
}

export function TeamMembers({ team }: { team: TeamDetail }) {
  const t = useTranslations("team");
  const tStates = useTranslations("states");
  const ref = { id: team.id, assignmentId: team.assignment.id };
  const canManage = team.my_role !== "tutor";
  const movable = canManage && !team.questions_generated;

  const removeMember = useRemoveTeamMember(ref);
  const toOutcome = useFailure();
  const [panel, setPanel] = useState<Panel | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [removing, setRemoving] = useState<TeamMember | null>(null);
  const returnFocus = useRef(false);
  const addButton = useRef<HTMLButtonElement>(null);

  // When the Add panel closes, put focus back on its button.
  useEffect(() => {
    if (panel === null && returnFocus.current) {
      addButton.current?.focus();
      returnFocus.current = false;
    }
  }, [panel]);

  function open(next: Panel) {
    setOutcome(null);
    setPanel(next);
  }

  function close(message?: string) {
    returnFocus.current = true;
    setPanel(null);
    if (message) setOutcome({ tone: "info", message });
  }

  async function confirmRemove() {
    if (!removing) return;
    const member = removing;
    setOutcome(null);
    try {
      await removeMember.mutateAsync(member.id);
      setOutcome({ tone: "info", message: t("done.removed", { name: member.name, team: team.name }) });
    } catch (error) {
      setOutcome(toOutcome(error));
    }
  }

  const columns: Column<TeamMember>[] = [
    { key: "name", header: t("members.columns.name"), cell: (m) => <span className="font-semibold">{m.name}</span> },
    { key: "studentId", header: t("members.columns.studentId"), cell: (m) => m.student_id },
  ];
  if (movable) {
    columns.push({
      key: "actions",
      header: <span className="sr-only">{t("members.columns.actions")}</span>,
      cellClassName: "whitespace-nowrap text-right",
      cell: (m) => (
        <span role="group" aria-label={t("members.actionsFor", { name: m.name })} className="inline-flex gap-3.5">
          <Button variant="link" onClick={() => open({ kind: "move", member: m })}>
            {t("members.move")}
          </Button>
          <Button variant="link" onClick={() => setRemoving(m)}>
            {t("members.remove")}
          </Button>
        </span>
      ),
    });
  }

  return (
    <section aria-labelledby="members-title">
      <SectionHeading
        aside={
          canManage && panel === null ? (
            <Button ref={addButton} variant="secondary" onClick={() => open({ kind: "add" })}>
              {t("members.add")}
            </Button>
          ) : undefined
        }
        className="items-center"
      >
        <span id="members-title">{t("members.title")}</span>
      </SectionHeading>

      {panel?.kind === "add" ? (
        <InlinePanel title={t("addForm.title")} onCancel={() => close()} className="mt-4">
          <AddMemberForm team={team} onAdded={(name) => close(t("done.added", { name, team: team.name }))} />
        </InlinePanel>
      ) : panel?.kind === "move" ? (
        <InlinePanel title={t("moveForm.title", { name: panel.member.name })} onCancel={() => close()} className="mt-4">
          <MoveMemberForm
            team={team}
            member={panel.member}
            onMoved={(to) => close(t("done.moved", { name: panel.member.name, team: to }))}
          />
        </InlinePanel>
      ) : null}

      {outcome ? (
        <Notice tone={outcome.tone} status={outcome.tone === "info"} className="mt-4">
          {outcome.message}
          {outcome.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: outcome.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}

      {canManage && team.questions_generated && team.members.length > 0 ? (
        <p className="m-0 mt-3 text-ink-muted">{t("members.locked")}</p>
      ) : null}

      {team.members.length === 0 ? (
        panel ? null : (
          <EmptyState title={t("members.emptyTitle")} className="mt-4 border-t-0">
            {canManage ? t("members.emptyBody") : t("members.emptyTutorBody")}
          </EmptyState>
        )
      ) : (
        <DataTable className="mt-1" label={t("members.label")} columns={columns} rows={team.members} getRowKey={(m) => m.id} />
      )}

      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) setRemoving(null);
        }}
        title={removing ? t("removeDialog.title", { name: removing.name, team: team.name }) : ""}
        description={t("removeDialog.body")}
        confirmLabel={t("removeDialog.confirm")}
        onConfirm={confirmRemove}
      />
    </section>
  );
}

/* Choose a course student who is in no team of this assignment. */
function AddMemberForm({ team, onAdded }: { team: TeamDetail; onAdded: (name: string) => void }) {
  const t = useTranslations("team.addForm");
  const add = useAddMember({ id: team.id, assignmentId: team.assignment.id });
  const toOutcome = useFailure();
  const [userId, setUserId] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [error, setError] = useState<Outcome | null>(null);
  const select = useRef<HTMLSelectElement>(null);

  useEffect(() => select.current?.focus(), []);

  if (team.available.length === 0) return <p className="m-0 mt-4 max-w-measure">{t("none")}</p>;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    if (!userId) {
      setFieldError(t("required"));
      select.current?.focus();
      return;
    }
    const name = team.available.find((s) => s.id === userId)?.name ?? "";
    add.mutate(userId, { onSuccess: () => onAdded(name), onError: (e) => setError(toOutcome(e)) });
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={add.isPending} className="mt-4 flex flex-col gap-4">
      {error ? <Notice tone="error">{error.message}</Notice> : null}
      <Field id="add-member" label={t("student")} help={t("help")} error={fieldError ?? undefined} className="w-[360px]">
        <NativeSelect
          ref={select}
          value={userId}
          onChange={(event) => {
            setUserId(event.target.value);
            setFieldError(null);
          }}
        >
          <NativeSelectOption value="">{t("choose")}</NativeSelectOption>
          {team.available.map((s) => (
            <NativeSelectOption key={s.id} value={s.id}>
              {s.name} ({s.student_id})
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <div>
        <Button type="submit" disabled={add.isPending}>
          {add.isPending ? t("submitting") : t("submit", { team: team.name })}
        </Button>
      </div>
    </form>
  );
}

/* Choose the team to move a member to (M2). */
function MoveMemberForm({
  team,
  member,
  onMoved,
}: {
  team: TeamDetail;
  member: TeamMember;
  onMoved: (to: string) => void;
}) {
  const t = useTranslations("team.moveForm");
  const move = useMoveMember({ id: team.id, assignmentId: team.assignment.id });
  const toOutcome = useFailure();
  const [teamId, setTeamId] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [error, setError] = useState<Outcome | null>(null);
  const select = useRef<HTMLSelectElement>(null);

  useEffect(() => select.current?.focus(), []);

  if (team.other_teams.length === 0) return <p className="m-0 mt-4 max-w-measure">{t("none")}</p>;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    if (!teamId) {
      setFieldError(t("required"));
      select.current?.focus();
      return;
    }
    const to = team.other_teams.find((x) => x.id === teamId)?.name ?? "";
    move.mutate({ userId: member.id, teamId }, { onSuccess: () => onMoved(to), onError: (e) => setError(toOutcome(e)) });
  }

  return (
    <form noValidate onSubmit={submit} aria-busy={move.isPending} className="mt-4 flex flex-col gap-4">
      {error ? <Notice tone="error">{error.message}</Notice> : null}
      <Field id="move-member" label={t("to")} help={t("help")} error={fieldError ?? undefined} className="w-[280px]">
        <NativeSelect
          ref={select}
          value={teamId}
          onChange={(event) => {
            setTeamId(event.target.value);
            setFieldError(null);
          }}
        >
          <NativeSelectOption value="">{t("choose")}</NativeSelectOption>
          {team.other_teams.map((x) => (
            <NativeSelectOption key={x.id} value={x.id}>
              {x.name}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <div>
        <Button type="submit" disabled={move.isPending}>
          {move.isPending ? t("submitting") : t("submit")}
        </Button>
      </div>
    </form>
  );
}
