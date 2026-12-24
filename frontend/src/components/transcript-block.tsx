"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { formatOffset } from "@/lib/time";
import { Checkbox } from "@/components/ui/checkbox";

/*
 * TranscriptBlock: one answer on the review page (L11), and the transcript
 * the student sees on ST4.
 * - A follow-up starts with a grey "Follow-up" and its question (16px, 500),
 *   under a hairline.
 * - Play button (34px ink circle), "Answer", "03:05 · 24 s", and optional
 *   controls on the right (the audio speed toggle).
 * - The transcript in 16px on 1.6 lines. Quoted evidence is underlined in
 *   ink while scores are on the desk (`showEvidence`).
 * - "Mark transcript not accurate" under it.
 */
export function TranscriptBlock({
  kind = "answer",
  question,
  audio,
  transcript,
  evidence = [],
  showEvidence = false,
  playbackRate = 1,
  controls,
  note,
  notAccurate,
  onNotAccurateChange,
  readOnly = false,
  className,
}: {
  kind?: "answer" | "followUp";
  /** The follow-up question text. */
  question?: string;
  audio?: { src: string; offsetSeconds: number; durationSeconds: number };
  transcript: string;
  /** Exact phrases from the transcript quoted by the scores. */
  evidence?: string[];
  showEvidence?: boolean;
  playbackRate?: number;
  /** Right side of the player row, e.g. a TextToggleGroup for speed. */
  controls?: React.ReactNode;
  /** A line above the transcript, e.g. "○ Info flag here: left fullscreen at 04:12". */
  note?: React.ReactNode;
  notAccurate?: boolean;
  onNotAccurateChange?: (value: boolean) => void;
  /** Shows the "not accurate" mark without letting it change. */
  readOnly?: boolean;
  className?: string;
}) {
  const t = useTranslations("review");
  const tViva = useTranslations("viva");
  const isFollowUp = kind === "followUp";

  return (
    <article
      aria-label={isFollowUp ? tViva("followUp") : t("answer")}
      className={cn("flex flex-col gap-3", isFollowUp && "border-t border-line pt-5.5", className)}
    >
      {isFollowUp ? (
        <>
          <span className="text-ink-muted">{tViva("followUp")}</span>
          {question ? <p className="m-0 text-16 leading-tight font-medium">{question}</p> : null}
        </>
      ) : null}

      {audio ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <AudioPlayButton src={audio.src} durationSeconds={audio.durationSeconds} playbackRate={playbackRate} />
          <span className="font-semibold">{t("answer")}</span>
          <span className="text-ink-muted">
            {formatOffset(audio.offsetSeconds)} · {Math.round(audio.durationSeconds)} s
          </span>
          {controls ? <div className="ml-auto">{controls}</div> : null}
        </div>
      ) : null}

      {note ? <span className="text-ink-soft">{note}</span> : null}

      <p className="m-0 text-16 leading-relaxed">
        <EvidenceText text={transcript} evidence={evidence} show={showEvidence} />
      </p>

      {onNotAccurateChange ? (
        <label className="flex items-center gap-2 text-13 text-ink-muted">
          <Checkbox
            size="sm"
            checked={!!notAccurate}
            disabled={readOnly}
            onChange={(e) => onNotAccurateChange(e.target.checked)}
          />
          {t("markNotAccurate")}
        </label>
      ) : null}
    </article>
  );
}

/* Underlines each evidence phrase; the marks stay in place (transparent) when hidden, so text never shifts. */
function EvidenceText({ text, evidence, show }: { text: string; evidence: string[]; show: boolean }) {
  const parts: { text: string; mark: boolean }[] = [];
  let rest = text;
  while (rest.length > 0) {
    let next: { at: number; phrase: string } | null = null;
    for (const phrase of evidence) {
      if (!phrase) continue;
      const at = rest.indexOf(phrase);
      if (at >= 0 && (next === null || at < next.at)) next = { at, phrase };
    }
    if (!next) {
      parts.push({ text: rest, mark: false });
      break;
    }
    if (next.at > 0) parts.push({ text: rest.slice(0, next.at), mark: false });
    parts.push({ text: next.phrase, mark: true });
    rest = rest.slice(next.at + next.phrase.length);
  }
  return (
    <>
      {parts.map((p, i) =>
        p.mark ? (
          <mark key={i} className={cn("border-b-2 bg-transparent text-inherit", show ? "border-ink" : "border-transparent")}>
            {p.text}
          </mark>
        ) : (
          <span key={i}>{p.text}</span>
        ),
      )}
    </>
  );
}

/* AudioPlayButton: the 34px ink circle with a play or pause glyph. */
export function AudioPlayButton({
  src,
  durationSeconds,
  playbackRate = 1,
}: {
  src: string;
  durationSeconds: number;
  playbackRate?: number;
}) {
  const t = useTranslations("review");
  const ref = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    if (ref.current) ref.current.playbackRate = playbackRate;
  }, [playbackRate]);

  return (
    <>
      <audio
        ref={ref}
        src={src}
        preload="none"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
      />
      <button
        type="button"
        aria-label={playing ? t("pauseAudio") : t("playAudio", { seconds: Math.round(durationSeconds) })}
        onClick={() => {
          const el = ref.current;
          if (!el) return;
          if (el.paused) {
            el.playbackRate = playbackRate;
            void el.play();
          } else {
            el.pause();
          }
        }}
        className="flex size-8.5 flex-none items-center justify-center rounded-full border-0 bg-ink text-paper"
      >
        <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
          {playing ? (
            <>
              <rect x="5" y="3" width="5" height="18" />
              <rect x="14" y="3" width="5" height="18" />
            </>
          ) : (
            <polygon points="7 3 21 12 7 21 7 3" />
          )}
        </svg>
      </button>
    </>
  );
}
