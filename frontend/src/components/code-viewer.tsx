"use client";

import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";
import { authorColorClass } from "@/components/ownership-bar";

/*
 * CodeViewer: the code panel on L8, L9, L11 and ST4.
 * A white panel with a hairline border; a tab bar (file tab underlined in
 * ink, its folder, a label on the right); numbered lines; asked-about lines
 * on the highlight fill with an ink bar beside the number; an optional
 * author gutter for the authorship map; optional function outlines (a line
 * beside each function's code, its label on a row above it); an optional
 * caption under the code.
 *
 * Lines come from lib/code/highlight.ts (Shiki, on the server). On the viva
 * screen (`protect`), the code cannot be selected, copied or right-clicked.
 */
export type CodeToken = { content: string; color?: string };

export type CodeLine = {
  number: number;
  tokens: CodeToken[];
  /** Authorship map only: who wrote this line. */
  author?: { name: string; initial: string; index: number };
};

export type LineRange = { start: number; end: number };

/** A function outlined in the code (authorship map): its lines and the label shown above them. */
export type CodeOutline = LineRange & { label: React.ReactNode };

type CodeViewerProps = {
  fileName: string;
  /** Folder shown after the tab: "src/main/java/shop". */
  directory?: string;
  lines: CodeLine[];
  highlight?: LineRange[];
  /** Functions to outline, each with a label row above its first line. */
  outlines?: CodeOutline[];
  /** Right side of the tab bar. Defaults to "Asked about: lines 46 to 50" when `highlight` is set. */
  label?: React.ReactNode;
  /** Under the code: "Lines 40 to 51 of Cart.java". Pass `true` for that default text. */
  caption?: React.ReactNode | true;
  /** "lg" is the viva screen: 15px on 26px lines. */
  size?: "default" | "lg";
  /** No selecting, copying or context menu (ST4). */
  protect?: boolean;
  /** Accessible name of the panel. */
  ariaLabel?: string;
  /** Gives each line an id, `${lineIdPrefix}${number}`, so a link can jump to it ("#L40"). */
  lineIdPrefix?: string;
  className?: string;
};

function inRanges(n: number, ranges: LineRange[] | undefined) {
  return !!ranges?.some((r) => n >= r.start && n <= r.end);
}

export function CodeViewer({
  fileName,
  directory,
  lines,
  highlight,
  outlines,
  label,
  caption,
  size = "default",
  protect = false,
  ariaLabel,
  lineIdPrefix,
  className,
}: CodeViewerProps) {
  const t = useTranslations("code");
  const first = highlight?.[0];
  const defaultLabel = first
    ? first.start === first.end
      ? t("askedAboutOne", { start: first.start })
      : t("askedAbout", { start: first.start, end: first.end })
    : undefined;
  const firstLine = lines[0]?.number;
  const lastLine = lines[lines.length - 1]?.number;
  // Lines without an author (template code, ignored emails) keep an empty gutter, so the numbers line up.
  const authorGutter = lines.some((line) => line.author);
  const gutter = (author?: CodeLine["author"]) =>
    author ? (
      <span aria-label={t("author", { name: author.name })} className="flex w-5.5 flex-none items-center gap-1 text-10 text-ink-muted">
        <span className={cn("w-1 self-stretch", authorColorClass(author.index))} />
        {author.initial}
      </span>
    ) : authorGutter ? (
      <span aria-hidden="true" className="w-5.5 flex-none" />
    ) : null;
  const outlineClass = (n: number) =>
    outlines ? cn("border-l pl-2", inRanges(n, outlines) ? "border-line-strong" : "border-transparent") : undefined;

  return (
    <section
      aria-label={ariaLabel ?? t("region")}
      className={cn("flex min-h-0 flex-col overflow-hidden rounded-control border border-line bg-surface text-code", className)}
    >
      <div
        className={cn(
          "flex flex-none items-stretch border-b border-line bg-chrome font-mono text-12 text-ink-muted",
          size === "lg" ? "h-9.5" : "h-9",
        )}
      >
        <span className="flex items-center border-r border-line bg-surface px-3.5 text-code shadow-tab">{fileName}</span>
        {directory ? <span className="flex items-center px-3 text-ink-muted">{directory}</span> : null}
        {(label ?? defaultLabel) ? (
          <span className="ml-auto flex items-center gap-2 px-3.5 font-sans text-13 text-code">{label ?? defaultLabel}</span>
        ) : null}
      </div>

      {/* Focusable, so long or wide code also scrolls with the keyboard; the focus ring sits inside the panel. */}
      <div
        role="group"
        tabIndex={0}
        aria-label={t("lines", { file: fileName })}
        className={cn(
          "min-h-0 flex-1 overflow-auto font-mono focus-visible:-outline-offset-2",
          size === "lg" ? "py-3.5 text-15 leading-code-lg" : "pt-3 pb-2.5 text-13 leading-code",
          protect && "select-none",
        )}
        onCopy={protect ? (e) => e.preventDefault() : undefined}
        onCut={protect ? (e) => e.preventDefault() : undefined}
        onContextMenu={protect ? (e) => e.preventDefault() : undefined}
        onDragStart={protect ? (e) => e.preventDefault() : undefined}
      >
        {/* As wide as the longest line, so the highlight fill reaches the end of every row when the code scrolls sideways. */}
        <div className="w-max min-w-full">
          {lines.map((line) => {
            const on = inRanges(line.number, highlight);
            const starting = outlines?.filter((o) => o.start === line.number) ?? [];
            return (
              <div key={line.number} className="contents">
                {starting.map((outline, i) => (
                  <div key={i} className="flex w-full">
                    {gutter()}
                    <span aria-hidden="true" className="w-10 flex-none" />
                    <span className={cn(outlineClass(line.number), "pt-1 font-sans text-12 text-ink-muted")}>{outline.label}</span>
                  </div>
                ))}
                <div
                  id={lineIdPrefix ? `${lineIdPrefix}${line.number}` : undefined}
                  className={cn("flex w-full scroll-mt-12", on && "bg-highlight")}
                >
                  {gutter(line.author)}
                  <span
                    className={cn(
                      "w-10 flex-none pr-3 text-right",
                      on ? "border-r-3 border-ink font-medium text-ink" : "text-ink-faint",
                    )}
                  >
                    {line.number}
                  </span>
                  <span className={cn("whitespace-pre", outlineClass(line.number))}>
                    {line.tokens.length === 0
                      ? " "
                      : line.tokens.map((token, i) => (
                          // Token colours are CSS variables from the Shiki theme in lib/code/highlight.ts.
                          <span key={i} style={token.color ? { color: token.color } : undefined}>
                            {token.content}
                          </span>
                        ))}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {caption ? (
        <div className="flex-none border-t border-line px-3.5 py-2 font-sans text-12 text-ink-muted">
          {caption === true && firstLine !== undefined && lastLine !== undefined
            ? t("linesOf", { start: firstLine, end: lastLine, file: fileName })
            : caption}
        </div>
      ) : null}
    </section>
  );
}
