import { cn } from "@/lib/utils";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableSkeleton } from "@/components/page-states";

/*
 * DataTable: the tables on L3, L5, L10 and the audit log. Columns are plain
 * objects; sorting and filtering are done by the API (?sort=, ?status=), or by
 * the page when it loads every row (L10), and driven by the filter selects
 * above the table, as the design draws them.
 * While loading it shows a skeleton with the real column names; when empty
 * or failed it shows the `empty` or `error` node in its place.
 */
export type Column<Row> = {
  key: string;
  header: React.ReactNode;
  cell: (row: Row) => React.ReactNode;
  align?: "left" | "right";
  /** Width or other classes for the header cell, e.g. "w-[150px]". */
  headClassName?: string;
  cellClassName?: string;
};

export function DataTable<Row>({
  label,
  columns,
  rows,
  getRowKey,
  loading = false,
  empty,
  error,
  className,
}: {
  /** Accessible name for the table: "Vivas", "Teams". */
  label: string;
  columns: Column<Row>[];
  rows: Row[] | undefined;
  getRowKey: (row: Row) => string;
  loading?: boolean;
  /** An EmptyState, shown when there are no rows. */
  empty?: React.ReactNode;
  /** An ErrorState, shown instead of the table. */
  error?: React.ReactNode;
  className?: string;
}) {
  if (error) return <>{error}</>;
  if (loading || !rows) {
    return (
      <div className={className}>
        <TableSkeleton columns={columns.map((c) => (typeof c.header === "string" ? c.header : c.key))} />
      </div>
    );
  }
  if (rows.length === 0 && empty) return <>{empty}</>;

  return (
    <div className={className}>
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            {columns.map((c) => (
              <TableHead key={c.key} className={cn(c.align === "right" && "text-right", c.headClassName)}>
                {c.header}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={getRowKey(row)}>
              {columns.map((c) => (
                <TableCell key={c.key} className={cn(c.align === "right" && "text-right", c.cellClassName)}>
                  {c.cell(row)}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
