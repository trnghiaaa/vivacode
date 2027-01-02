"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

/*
 * Tables as drawn: no fills, an ink rule under the header, hairlines between
 * rows, small grey header text, tabular numbers, cells padded on the right only.
 *
 * A table wider than its box scrolls sideways inside it. Only then does the box
 * take the focus, as a region with the table's name, so the arrow keys reach
 * the last columns and no other table gets an extra tab stop.
 */
function Table({
  className,
  "aria-label": label,
  ...props
}: React.ComponentProps<"table"> & { "aria-label": string }) {
  const box = React.useRef<HTMLDivElement>(null);
  const [scrolls, setScrolls] = React.useState(false);

  React.useEffect(() => {
    const el = box.current;
    // jsdom has no ResizeObserver.
    if (!el || typeof ResizeObserver === "undefined") return;
    // Runs once at the start, then when the box (the window) or the table (its rows) changes size.
    const observer = new ResizeObserver(() => setScrolls(el.scrollWidth > el.clientWidth));
    observer.observe(el);
    observer.observe(el.firstElementChild!);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={box}
      data-slot="table-container"
      className="overflow-x-auto"
      {...(scrolls ? { tabIndex: 0, role: "region", "aria-label": label } : {})}
    >
      <table data-slot="table" aria-label={label} className={cn("w-full border-collapse", className)} {...props} />
    </div>
  );
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return <thead data-slot="table-header" className={cn("[&_tr]:border-b [&_tr]:border-ink", className)} {...props} />;
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return <tbody data-slot="table-body" className={cn("[&_tr]:border-b [&_tr]:border-line", className)} {...props} />;
}

function TableRow({ className, ...props }: React.ComponentProps<"tr">) {
  return <tr data-slot="table-row" className={className} {...props} />;
}

function TableHead({ className, scope = "col", ...props }: React.ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      scope={scope}
      className={cn("py-2.5 pr-3.5 text-left align-bottom text-13 font-normal text-ink-muted", className)}
      {...props}
    />
  );
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return (
    <td
      data-slot="table-cell"
      className={cn("py-3 pr-3.5 text-left align-top tabular-nums", className)}
      {...props}
    />
  );
}

function TableCaption({ className, ...props }: React.ComponentProps<"caption">) {
  return <caption data-slot="table-caption" className={cn("mt-2.5 caption-bottom text-left text-ink-muted", className)} {...props} />;
}

export { Table, TableHeader, TableBody, TableHead, TableRow, TableCell, TableCaption };
