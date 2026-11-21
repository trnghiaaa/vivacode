"use client";

import { useTranslations } from "next-intl";

import { CsvImport, type CsvColumn } from "@/components/csv-import";
import { useImportTeams, usePreviewTeamImport } from "@/lib/api/assignments";
import type { TeamImportResult, TeamImportRow } from "@/lib/api/types";

/*
 * Import teams from CSV, inside the inline panel on Assignment overview (L5;
 * design section 5, CSV files: team, email). One row per student; a new team
 * name creates the team; a student already in another team moves (M2).
 */
export function ImportTeams({
  assignmentId,
  onImported,
}: {
  assignmentId: string;
  onImported: (result: TeamImportResult) => void;
}) {
  const t = useTranslations("assignment.importForm");
  const preview = usePreviewTeamImport(assignmentId);
  const save = useImportTeams(assignmentId);

  const columns: CsvColumn<TeamImportRow>[] = [
    { key: "team", label: t("columns.team"), cell: (row) => row.team },
    { key: "email", label: t("columns.email"), cell: (row) => row.email },
    { key: "student", label: t("columns.student"), cell: (row) => row.student_name ?? "" },
  ];

  return (
    <CsvImport
      id="teams-csv"
      preview={preview}
      save={save}
      columns={columns}
      outcome={(row) =>
        row.action === "move"
          ? t("result.move", { from: row.from_team ?? "", team: row.team })
          : t(row.new_team ? "result.create" : "result.join", { team: row.team })
      }
      texts={{
        file: t("file"),
        fileHelp: t("fileHelp"),
        previewLabel: t("previewLabel"),
        summary: (ready) =>
          t("summary", {
            ready: ready.length,
            teams: new Set(ready.filter((row) => row.new_team).map((row) => row.team)).size,
          }),
        submit: (count) => t("submit", { count }),
      }}
      onImported={onImported}
    />
  );
}
