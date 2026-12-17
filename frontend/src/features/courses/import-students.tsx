"use client";

import { useTranslations } from "next-intl";

import { CsvImport, type CsvColumn } from "@/components/csv-import";
import { useImportStudents, usePreviewStudentImport } from "@/lib/api/people";
import type { StudentImportResult, StudentImportRow } from "@/lib/api/types";

/*
 * Import students from CSV, inside the inline panel on People and invites
 * (L3; design section 5, CSV files: name, student_id, email). An email
 * already in the course updates that student's ID, and their name until they
 * have joined.
 */
export function ImportStudents({
  courseId,
  onImported,
}: {
  courseId: string;
  onImported: (result: StudentImportResult) => void;
}) {
  const t = useTranslations("people.importForm");
  const preview = usePreviewStudentImport(courseId);
  const save = useImportStudents(courseId);

  const columns: CsvColumn<StudentImportRow>[] = [
    { key: "name", label: t("columns.name"), cell: (row) => row.name },
    { key: "student_id", label: t("columns.studentId"), cell: (row) => row.student_id },
    { key: "email", label: t("columns.email"), cell: (row) => row.email },
  ];

  return (
    <CsvImport
      id="students-csv"
      preview={preview}
      save={save}
      columns={columns}
      outcome={(row) =>
        row.kept_name === null
          ? t(`result.${row.action}`)
          : t(`result.${row.action}KeepsName`, { name: row.kept_name })
      }
      texts={{
        file: t("file"),
        fileHelp: t("fileHelp"),
        previewLabel: t("previewLabel"),
        summary: (ready) => {
          const added = ready.filter((row) => row.action === "add").length;
          return t("summary", { ready: ready.length, added, updated: ready.length - added });
        },
        submit: (count) => t("submit", { count }),
      }}
      onImported={onImported}
    />
  );
}
