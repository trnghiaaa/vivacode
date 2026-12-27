import { cn } from "@/lib/utils";

/*
 * Notice: a message inside the page.
 * - error: red outline and red text, starts with ✕ (sign-in failure).
 * - info:  sunken panel, soft text, an optional bold lead ("Timing is locked.").
 * With a `ref` it can take the focus, for when the button that led to it is gone.
 *
 * Banner: a full-width strip under a top bar, with an action on the right
 * ("You left fullscreen." · Go back to fullscreen).
 * - alert:   grey, read out at once (the viva screen).
 * - warning: yellow, read out when there is a pause (the AI usage warning).
 */
export function Notice({
  tone = "info",
  lead,
  status = false,
  ref,
  className,
  children,
}: {
  tone?: "info" | "error";
  lead?: React.ReactNode;
  /** Info only: read the message out when it appears (role="status"), like "we sent a link". */
  status?: boolean;
  ref?: React.Ref<HTMLParagraphElement>;
  className?: string;
  children: React.ReactNode;
}) {
  const focusable = ref ? { ref, tabIndex: -1 } : {};
  if (tone === "error") {
    return (
      <p {...focusable} role="alert" className={cn("m-0 border border-danger px-3 py-2.5 text-danger", className)}>
        <span aria-hidden="true">✕ </span>
        {children}
      </p>
    );
  }
  // Links inside the sentence are underlined, not told apart by colour alone (WCAG 1.4.1).
  return (
    <p {...focusable} role={status ? "status" : undefined} className={cn("m-0 bg-sunken px-3.5 py-3 text-ink-soft [&_a]:underline", className)}>
      {lead ? <strong>{lead} </strong> : null}
      {children}
    </p>
  );
}

export function Banner({
  tone = "alert",
  title,
  action,
  className,
  children,
}: {
  tone?: "alert" | "warning";
  title: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}) {
  const warning = tone === "warning";
  return (
    <div
      role={warning ? "status" : "alert"}
      className={cn(
        "flex items-center border-b border-ink",
        warning ? "flex-wrap gap-x-3.5 gap-y-1 bg-highlight px-6 py-2.5" : "gap-5 bg-sunken px-10 py-3",
        className,
      )}
    >
      <span className="font-semibold">{title}</span>
      {children ? <span className="text-ink-soft">{children}</span> : null}
      {action ? <div className="ml-auto">{action}</div> : null}
    </div>
  );
}
