"use client";

import { useEffect, useRef } from "react";
import { useTranslations } from "next-intl";

import { NoteForm, NoteText } from "@/features/appeals/note-form";
import type { VivaReview } from "@/lib/api/types";
import { useReplyToAppeal } from "@/lib/api/vivas-review";
import { formatDateTime } from "@/lib/time";

/*
 * The student's appeal on Viva review (L11, S19), with a reply box until
 * someone on the course has replied. On an attempt that was reset it is
 * read-only. A refresh after another action keeps a half-typed reply.
 */
export function AppealPanel({
  data,
  appeal,
  readOnly,
}: {
  data: VivaReview;
  appeal: NonNullable<VivaReview["appeal"]>;
  readOnly: boolean;
}) {
  const t = useTranslations("vivaReview.appeal");
  const reply = useReplyToAppeal(data.id, data.assignment.id);
  const replied = useRef<HTMLParagraphElement>(null);

  // The form is gone once the reply is saved, so the focus moves to the reply.
  const saved = reply.isSuccess && appeal.reply !== null;
  useEffect(() => {
    if (saved) replied.current?.focus();
  }, [saved]);

  return (
    <section id="appeal" aria-labelledby="appeal-title" className="mt-8 border-t border-ink pt-3.5">
      <h2 id="appeal-title" className="type-panel-title">
        {t("title")}
      </h2>
      <div className="mt-2.5 flex flex-col gap-2">
        <NoteText>{appeal.text}</NoteText>
        <p className="m-0 text-ink-muted">
          {t("sent", { name: data.student.name, date: formatDateTime(appeal.sent_at, { withYear: true }) })}
        </p>
      </div>
      {appeal.reply ? (
        <div className="mt-4 flex flex-col gap-2">
          <h3 className="m-0 text-14 font-semibold">{t("reply")}</h3>
          <NoteText>{appeal.reply.text}</NoteText>
          <p ref={replied} tabIndex={-1} className="m-0 text-ink-muted">
            {t("replied", { by: appeal.reply.by, date: formatDateTime(appeal.reply.at, { withYear: true }) })}
          </p>
        </div>
      ) : readOnly ? (
        <p className="m-0 mt-4 text-ink-muted">{t("resetFirst")}</p>
      ) : null}
      {readOnly ? null : (
        <NoteForm
          id="appeal-reply"
          field="reply"
          label={t("write")}
          help={t("help", { name: data.student.name })}
          tooShort={t("required")}
          submitLabel={t("send")}
          closed={appeal.reply !== null}
          closedNote={t("alreadyReplied")}
          onSend={(text) => reply.mutateAsync({ appealId: appeal.id, reply: text })}
        />
      )}
    </section>
  );
}
