"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { CodeViewer } from "@/components/code-viewer";
import { FlagItem } from "@/components/flag-badge";
import { Field } from "@/components/form-field";
import { ScoreCard } from "@/components/score-card";
import { TextToggleGroup } from "@/components/toggles";
import { TranscriptBlock } from "@/components/transcript-block";
import type { Criterion, ReviewFlag, ReviewQuestion, ReviewScore } from "@/lib/api/types";
import { useHighlightedCode } from "@/lib/code/use-highlighted-code";
import { evidenceRanges } from "@/lib/evidence";
import { formatOffset } from "@/lib/time";

/*
 * The four columns that can sit on the review page's desk (L11, M16):
 * the transcript with audio, the code, the AI scores with evidence and
 * Override, and the flags. Each shows the open question.
 */

/* The answer and its follow-ups, each with its audio; evidence underlined while the scores are on the desk. */
export function TranscriptColumn({
  question,
  flags,
  showEvidence,
  readOnly = false,
  onNotAccurate,
}: {
  question: ReviewQuestion;
  flags: ReviewFlag[];
  showEvidence: boolean;
  /** A reset attempt: its marks show but can't change. */
  readOnly?: boolean;
  onNotAccurate: (turnId: string, value: boolean) => void;
}) {
  const t = useTranslations("vivaReview");
  const [speed, setSpeed] = useState<"1" | "1.5">("1");
  const evidence = evidenceRanges(
    question.turns.map((turn) => turn.transcript),
    question.scores.map((s) => s.quote).filter((q): q is string => !!q),
  );

  return (
    <div className="flex flex-col gap-5.5">
      {question.turns.length === 0 ? <p className="m-0 text-ink-muted">{t("noAnswer")}</p> : null}
      {question.turns.map((turn, i) => {
        // A flag whose moment falls inside this answer is noted above its transcript.
        const end = turn.offset_seconds + turn.audio_seconds;
        const here = flags.filter((f) => f.at_seconds !== null && f.at_seconds >= turn.offset_seconds && f.at_seconds <= end);
        return (
          <TranscriptBlock
            key={turn.id}
            kind={turn.kind === "follow_up" ? "followUp" : "answer"}
            question={turn.question ?? undefined}
            audio={
              turn.audio_url
                ? { src: turn.audio_url, offsetSeconds: turn.offset_seconds, durationSeconds: turn.audio_seconds }
                : undefined
            }
            transcript={turn.transcript || t("nothingSaid")}
            evidence={evidence[i]}
            showEvidence={showEvidence}
            playbackRate={Number(speed)}
            controls={
              i === 0 ? (
                <TextToggleGroup
                  label={t("speed")}
                  value={speed}
                  onChange={setSpeed}
                  options={[
                    { value: "1", label: "1×" },
                    { value: "1.5", label: "1.5×" },
                  ]}
                />
              ) : undefined
            }
            note={
              here.length > 0
                ? here.map((f) => t("flagHere", { kind: t(`kinds.${f.kind}`), title: f.title, at: formatOffset(f.at_seconds!) })).join(" ")
                : undefined
            }
            notAccurate={turn.not_accurate}
            readOnly={readOnly}
            onNotAccurateChange={(value) => onNotAccurate(turn.id, value)}
          />
        );
      })}
    </div>
  );
}

/* The cited code, highlighted, with the asked lines marked. */
export function CodeColumn({ question }: { question: ReviewQuestion }) {
  const t = useTranslations("vivaReview");
  const lines = useHighlightedCode(question.code);
  const slash = question.file_path.lastIndexOf("/");
  return (
    <CodeViewer
      fileName={question.file_path.slice(slash + 1)}
      directory={slash > 0 ? question.file_path.slice(0, slash) : undefined}
      lines={lines}
      highlight={[{ start: question.start_line, end: question.end_line }]}
      caption
      ariaLabel={t("codeFor", { index: question.index })}
      className="max-h-[560px]"
    />
  );
}

/** The AI gave no score (its 0 means nothing), and no person has scored it yet. */
export const isUnscored = (score: ReviewScore) => score.confidence === null && !score.overridden;

const CRITERIA: readonly Criterion[] = ["understanding", "reasoning", "ownership"];

/* The three scores for the open question, each with its evidence and Override (a note is required). */
export function ScoresColumn({
  question,
  saving,
  readOnly = false,
  onOverride,
}: {
  question: ReviewQuestion;
  saving: boolean;
  /** No Override: the viva isn't submitted, or this attempt was reset. */
  readOnly?: boolean;
  /**
   * Saves over the score with the ID `basedOnId`, the one shown. Resolves once
   * saved; rejects to keep the form open.
   */
  onOverride: (criterion: Criterion, score: number, note: string, basedOnId: string) => Promise<void>;
}) {
  const t = useTranslations("vivaReview");
  const [editing, setEditing] = useState<Criterion | null>(null);
  const byCriterion = new Map(question.scores.map((s) => [s.criterion, s]));

  return (
    <div className="flex flex-col">
      <span className="text-13 text-ink-muted">{t("scoresIntro", { index: question.index })}</span>
      <div className="mt-2 border-t border-ink">
        {CRITERIA.map((criterion) => {
          const score = byCriterion.get(criterion);
          if (!score) return null;
          return editing === criterion ? (
            <OverrideForm
              key={criterion}
              score={score}
              saving={saving}
              onCancel={() => setEditing(null)}
              onSave={async (value, note) => {
                await onOverride(criterion, value, note, score.id);
                setEditing(null);
              }}
            />
          ) : (
            <div key={criterion}>
              <ScoreCard
                criterion={t(`criteria.${criterion}`)}
                score={isUnscored(score) ? null : score.score}
                levelText={score.level_text}
                confidence={score.confidence}
                quote={score.quote ?? undefined}
                onOverride={readOnly ? undefined : () => setEditing(criterion)}
                className={score.overridden ? "border-b-0 pb-1" : undefined}
              />
              {!score.quote && score.confidence !== null ? <span className="block pb-2 text-13 font-semibold">{t("noQuote")}</span> : null}
              {score.overridden ? (
                <span className="block border-b border-line pb-3 text-13 text-ink-muted">
                  {score.confidence === null
                    ? t("scoredBy", { by: score.overridden.by, note: score.overridden.note })
                    : t("overridden", { by: score.overridden.by, ai: score.ai_score, note: score.overridden.note })}
                </span>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function OverrideForm({
  score,
  saving,
  onCancel,
  onSave,
}: {
  score: ReviewScore;
  saving: boolean;
  onCancel: () => void;
  onSave: (score: number, note: string) => Promise<void>;
}) {
  const t = useTranslations("vivaReview.override");
  const tCriteria = useTranslations("vivaReview.criteria");
  const noAiScore = score.confidence === null;
  // Nothing is chosen for an unscored answer, so a 0 is never saved by accident.
  const [value, setValue] = useState(isUnscored(score) ? "" : String(score.score));
  const [note, setNote] = useState("");
  const [scoreError, setScoreError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const selectRef = useRef<HTMLSelectElement>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setScoreError(value ? null : t("scoreRequired"));
    setError(note.trim() ? null : t(noAiScore ? "noteRequiredNoAi" : "noteRequired"));
    if (!value) return selectRef.current?.focus();
    if (!note.trim()) return;
    try {
      await onSave(Number(value), note.trim());
    } catch {
      // The page shows what went wrong; the form stays open.
    }
  }

  return (
    <form
      noValidate
      onSubmit={(event) => void submit(event)}
      aria-label={t(noAiScore ? "labelNoAi" : "label", { criterion: tCriteria(score.criterion) })}
      className="flex flex-col gap-3 border-b border-line py-3"
    >
      <span className="font-semibold">
        {noAiScore
          ? t("titleNoAi", { criterion: tCriteria(score.criterion) })
          : t("title", { criterion: tCriteria(score.criterion), ai: score.ai_score })}
      </span>
      {score.overridden ? (
        <span className="text-13 text-ink-muted">
          {t("current", { score: score.score, by: score.overridden.by, note: score.overridden.note })}
        </span>
      ) : null}
      <Field id={`override-${score.criterion}`} label={t("score")} error={scoreError ?? undefined} className="w-[160px]">
        <NativeSelect
          ref={selectRef}
          value={value}
          onChange={(event) => setValue(event.target.value)}
          autoFocus={isUnscored(score)}
        >
          {value === "" ? <NativeSelectOption value="">{t("chooseScore")}</NativeSelectOption> : null}
          {[0, 1, 2, 3].map((n) => (
            <NativeSelectOption key={n} value={String(n)}>
              {t("scoreOption", { score: n })}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <Field id={`override-note-${score.criterion}`} label={t("note")} help={t(noAiScore ? "noteHelpNoAi" : "noteHelp")} error={error ?? undefined}>
        <Textarea rows={2} value={note} onChange={(event) => setNote(event.target.value)} autoFocus={!isUnscored(score)} />
      </Field>
      <div className="flex gap-3">
        <Button type="submit" size="md" disabled={saving}>
          {saving ? t("saving") : t("save")}
        </Button>
        <Button variant="secondary" size="md" disabled={saving} onClick={onCancel}>
          {t("cancel")}
        </Button>
      </div>
    </form>
  );
}

/*
 * The open question's flags; the rest behind "Show all flags", each with a way
 * to its question. A viva flag can be marked "not useful": it stays listed but
 * no longer counts.
 */
export function FlagsColumn({
  flags,
  current,
  readOnly = false,
  onGo,
  onNotUseful,
}: {
  flags: ReviewFlag[];
  current: number;
  /** A reset attempt: its marks show but can't change. */
  readOnly?: boolean;
  onGo: (question: number) => void;
  onNotUseful: (flagId: string, value: boolean) => void;
}) {
  const t = useTranslations("vivaReview");
  const [all, setAll] = useState(false);
  const here = flags.filter((f) => f.question === current);
  const elsewhere = flags.filter((f) => f.question !== current);
  const when = (f: ReviewFlag) => (f.at_seconds !== null ? t("flagAt", { at: formatOffset(f.at_seconds) }) : undefined);
  // An analysis flag (`not_useful` null) can't be marked.
  const mark = (f: ReviewFlag) => ({
    notUseful: f.not_useful === true,
    onNotUsefulChange: readOnly || f.not_useful === null ? undefined : (value: boolean) => onNotUseful(f.id, value),
  });

  return (
    <div className="flex flex-col">
      <span className="text-13 text-ink-muted">
        {here.length > 0 ? t("flagsOn", { index: current, count: here.length }) : t("flagsNone", { index: current })}
      </span>
      {here.map((f) => (
        <FlagItem key={f.id} kind={f.kind} title={f.title} description={f.description} when={when(f)} {...mark(f)} />
      ))}
      {elsewhere.length > 0 ? (
        <>
          <Button variant="link" aria-expanded={all} className="mt-3 self-start" onClick={() => setAll((on) => !on)}>
            {all ? t("hideOther") : t("showOther", { count: elsewhere.length })}
          </Button>
          {all ? (
            <div className="mt-2 border-t border-line">
              {elsewhere.map((f) => (
                <FlagItem
                  key={f.id}
                  kind={f.kind}
                  title={f.title}
                  description={f.description}
                  when={f.question !== null ? t("onQuestion", { index: f.question }) : t("wholeViva")}
                  {...mark(f)}
                  action={
                    f.question !== null ? (
                      <Button variant="link" onClick={() => onGo(f.question!)}>
                        {t("goTo", { index: f.question })}
                      </Button>
                    ) : undefined
                  }
                />
              ))}
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
