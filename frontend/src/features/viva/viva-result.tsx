"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { LoadingState } from "@/components/page-states";
import { NoteForm, NoteText } from "@/features/appeals/note-form";
import type { MyViva } from "@/lib/api/types";
import { useSendAppeal, useVivaResult } from "@/lib/api/vivas";
import { formatDateTime } from "@/lib/time";

const APPEAL_MIN = 10;

/*
 * The result on a reviewed viva's card (ST1, S19): the decision, one appeal
 * note, and the reply. Never scores, flags, the staff note or who decided.
 */
export function VivaResult({ viva }: { viva: MyViva & { id: string } }) {
  const t = useTranslations("studentHome.result");
  const result = useVivaResult(viva.id);
  const send = useSendAppeal(viva.id);
  const [writing, setWriting] = useState(false);
  const appealButton = useRef<HTMLButtonElement>(null);
  const sentNotice = useRef<HTMLParagraphElement>(null);
  // The button that was pressed is gone, so the focus moves to what replaced it.
  const moveFocus = useRef<"button" | "sent" | null>(null);

  useEffect(() => {
    if (moveFocus.current === null) return;
    (moveFocus.current === "button" ? appealButton : sentNotice).current?.focus();
    moveFocus.current = null;
  }, [writing]);

  if (!result.data) {
    if (result.isPending || result.isFetching) {
      return <LoadingState label={t("loading")} className="mt-3.5" />;
    }
    return (
      <div role="alert" className="mt-3.5 flex flex-wrap items-center gap-x-4 gap-y-2">
        <span>{t("loadError")}</span>
        <Button variant="secondary" size="sm" onClick={() => void result.refetch()}>
          {t("retry")}
        </Button>
      </div>
    );
  }

  const { decision, decided_at, appeal } = result.data;
  const title = viva.assignment.title;
  const fieldId = `appeal-${viva.id}`;

  return (
    <div className="mt-3.5">
      <p className="m-0 max-w-prose">
        <strong>{t(`decisions.${decision}`)}</strong>{" "}
        <span className="text-ink-muted">{t("decidedAt", { date: formatDateTime(decided_at, { withYear: true }) })}</span>
        <span className="mt-1 block text-ink-soft">
          {t(`explain.${decision}`)}
          {decision === "concern" && !appeal ? ` ${t("canExplain")}` : null}
        </span>
      </p>

      {appeal ? (
        <div className="mt-4 flex flex-col gap-2">
          <h3 className="m-0 text-14 font-semibold">{t("yourAppeal")}</h3>
          <NoteText>{appeal.text}</NoteText>
          <p ref={sentNotice} tabIndex={-1} className="m-0 text-ink-muted">
            {t(appeal.reply === null ? "sentWaiting" : "sent", { date: formatDateTime(appeal.sent_at, { withYear: true }) })}
          </p>
          {appeal.reply !== null && appeal.replied_at !== null ? (
            <>
              <h3 className="m-0 mt-2 text-14 font-semibold">{t("reply")}</h3>
              <NoteText>{appeal.reply}</NoteText>
              <p className="m-0 text-ink-muted">{t("repliedAt", { date: formatDateTime(appeal.replied_at, { withYear: true }) })}</p>
            </>
          ) : null}
        </div>
      ) : writing ? null : (
        <Button
          ref={appealButton}
          variant="secondary"
          aria-label={t("appealLabel", { title })}
          className="mt-3.5"
          onClick={() => setWriting(true)}
        >
          {t("appeal")}
        </Button>
      )}

      {writing ? (
        <NoteForm
          id={fieldId}
          field="text"
          label={t("note")}
          help={t("noteHelp")}
          min={APPEAL_MIN}
          tooShort={t("noteTooShort", { min: APPEAL_MIN })}
          submitLabel={t("send")}
          closed={appeal !== null}
          closedNote={t("alreadySent")}
          autoFocus
          onSend={async (text) => {
            await send.mutateAsync(text);
            moveFocus.current = "sent";
            setWriting(false);
          }}
          onCancel={() => {
            moveFocus.current = appeal ? "sent" : "button";
            setWriting(false);
          }}
        />
      ) : null}
    </div>
  );
}
