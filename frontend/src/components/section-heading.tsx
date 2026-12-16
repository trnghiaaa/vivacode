import { cn } from "@/lib/utils";

/*
 * SectionHeading: a 16px semibold heading over a 1px ink rule, 36px above,
 * with optional controls on the right ("Audit log" with its filters).
 */
export function SectionHeading({
  children,
  aside,
  as: Heading = "h2",
  className,
}: {
  children: React.ReactNode;
  aside?: React.ReactNode;
  as?: "h2" | "h3";
  className?: string;
}) {
  return (
    <div className={cn("mt-9 flex flex-wrap items-baseline gap-x-4 gap-y-1.5 border-b border-ink pb-2", className)}>
      <Heading className="type-section-title">{children}</Heading>
      {aside ? <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-2.5">{aside}</div> : null}
    </div>
  );
}
