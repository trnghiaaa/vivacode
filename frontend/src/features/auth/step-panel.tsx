/*
 * One step of a short flow on a public page (Reset password): an ink rule on
 * top, the step in grey ("Step 1 of 2"), then the step's title and its form.
 */
export function StepPanel({
  step,
  title,
  children,
}: {
  step: React.ReactNode;
  title: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-4.5 border-t border-ink pt-4.5">
      <span className="text-ink-muted">{step}</span>
      <h1 className="-mt-2.5 type-list-title">{title}</h1>
      {children}
    </section>
  );
}
