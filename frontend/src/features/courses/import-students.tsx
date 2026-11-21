"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { StatusLabel } from "@/components/status-marker";
import { ApiError } from "@/lib/api/client";
import { useImportStudents, usePreviewStudentImport } from "@/lib/api/people";
import type { StudentImportPreview, StudentImportResult, StudentImportRow } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";
import { cn } from "@/lib/utils";

/*
 * Import students from CSV, inside the inline panel on People and invites
 * (L3; design section 5, CSV files).
 *
 * 1. Choose a file and press Check file. The server reads it without saving
 *    (dry run) and answers row by row.
 * 2. The preview lists every row: new, updates a student, or its problems in
 *    red. Nothing is saved until every row is fine, or the lecturer ticks
 *    "Skip the rows with problems".
 * 3. Import sends the same file again to be saved.
 *
 * The 1 MB limit is checked here first, so a large file is not uploaded for
 * nothing; the server checks it too (file_too_large).
 */

const MAX_BYTES = 1024 * 1024;

type FormError = { message: string; requestId?: string | null };

export function ImportStudents({
  courseId,
  onImported,
}: {
  courseId: string;
  onImported: (result: StudentImportResult) => void;
}) {
  const t = useTranslations("people.importForm");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");
  const preview = usePreviewStudentImport(courseId);
  const importStudents = useImportStudents(courseId);

  const fileInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [formError, setFormError] = useState<FormError | null>(null);
  const [checked, setChecked] = useState<{ file: File; preview: StudentImportPreview } | null>(null);
  const [skipInvalid, setSkipInvalid] = useState(false);

  // The panel opens on a click: start on the file field.
  useEffect(() => fileInput.current?.focus(), []);

  /**
   * A problem with the file goes under the file field while it is on screen;
   * on the preview, where there is no file field, it goes at the top.
   */
  function showFileError(message: string) {
    if (checked) {
      setFormError({ message });
    } else {
      setFileError(message);
      fileInput.current?.focus();
    }
  }

  function showError(error: unknown) {
    if (!(error instanceof ApiError)) {
      setFormError({ message: tErrors("internal_error") });
      return;
    }
    switch (error.code) {
      case "file_too_large":
        showFileError(t("fileTooLarge"));
        break;
      case "validation_error":
        // A file the server cannot read at all: missing columns, not UTF-8.
        if (error.fields.file) {
          showFileError(error.fields.file);
        } else {
          setFormError({ message: error.hasServerMessage ? error.message : tErrors("internal_error") });
        }
        break;
      case "unauthenticated":
        window.location.assign(signInPathFor(window.location.pathname));
        break;
      case "network_error":
        setFormError({ message: tErrors("network_error") });
        break;
      default:
        setFormError({
          message: error.hasServerMessage ? error.message : tErrors("internal_error"),
          requestId: error.code === "internal_error" ? error.requestId : null,
        });
    }
  }

  function check(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);
    setFileError(null);
    if (!file) {
      setFileError(t("fileRequired"));
      fileInput.current?.focus();
      return;
    }
    if (file.size > MAX_BYTES) {
      setFileError(t("fileTooLarge"));
      fileInput.current?.focus();
      return;
    }
    preview.mutate(file, {
      onSuccess: (result) => {
        setChecked({ file, preview: result });
        setSkipInvalid(false);
      },
      onError: showError,
    });
  }

  function chooseAnother() {
    setChecked(null);
    setFile(null);
    setFormError(null);
    // The file field comes back on the next render.
    requestAnimationFrame(() => fileInput.current?.focus());
  }

  if (checked) {
    const { rows } = checked.preview;
    const valid = rows.filter((r) => Object.keys(r.errors).length === 0);
    const invalidCount = rows.length - valid.length;
    const added = valid.filter((r) => r.action === "add").length;
    const canImport = valid.length > 0 && (invalidCount === 0 || skipInvalid);
    const busy = importStudents.isPending;

    return (
      <div className="mt-4 flex flex-col gap-4.5" aria-busy={busy}>
        {formError ? (
          <Notice tone="error">
            {formError.message}
            {formError.requestId ? (
              <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
            ) : null}
          </Notice>
        ) : null}

        {rows.length === 0 ? (
          <p className="m-0">{t("noRows")}</p>
        ) : (
          <>
            <p className="m-0" role="status">
              {t("summary", { ready: valid.length, added, updated: valid.length - added })}
              {invalidCount > 0 ? <span className="text-danger"> {t("summaryProblems", { count: invalidCount })}</span> : null}
            </p>
            <PreviewTable rows={rows} />
          </>
        )}

        {invalidCount > 0 && valid.length > 0 ? (
          <CheckboxField
            label={t("skip", { count: invalidCount })}
            checked={skipInvalid}
            onChange={(event) => setSkipInvalid(event.target.checked)}
          />
        ) : null}

        <div className="flex flex-wrap items-center gap-4">
          {valid.length > 0 ? (
            <Button
              disabled={!canImport || busy}
              onClick={() => {
                setFormError(null);
                importStudents.mutate({ file: checked.file, skipInvalid }, { onSuccess: onImported, onError: showError });
              }}
            >
              {busy ? t("submitting") : t("submit", { count: valid.length })}
            </Button>
          ) : null}
          <Button variant="link" onClick={chooseAnother} disabled={busy}>
            {t("another")}
          </Button>
        </div>
      </div>
    );
  }

  const busy = preview.isPending;
  return (
    <form noValidate onSubmit={check} aria-busy={busy} className="mt-4 flex flex-col gap-4.5">
      {formError ? (
        <Notice tone="error">
          {formError.message}
          {formError.requestId ? (
            <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
          ) : null}
        </Notice>
      ) : null}

      <Field id="students-csv" label={t("file")} help={t("fileHelp")} error={fileError ?? undefined} className="max-w-measure">
        <Input
          ref={fileInput}
          type="file"
          accept=".csv,text/csv"
          className="h-auto py-2.5"
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null);
            setFileError(null);
          }}
        />
      </Field>

      <div>
        <Button type="submit" disabled={busy}>
          {busy ? t("checking") : t("check")}
        </Button>
      </div>
    </form>
  );
}

const COLUMNS = ["name", "student_id", "email"] as const;

/* Every row as the server read it; a row with problems names them in red in the Result column. */
function PreviewTable({ rows }: { rows: StudentImportRow[] }) {
  const t = useTranslations("people.importForm");
  const columnLabel = { name: t("columns.name"), student_id: t("columns.studentId"), email: t("columns.email") };

  return (
    <div className="max-h-[360px] overflow-y-auto">
      <Table aria-label={t("previewLabel")}>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[60px]">{t("columns.line")}</TableHead>
            <TableHead>{t("columns.name")}</TableHead>
            <TableHead>{t("columns.studentId")}</TableHead>
            <TableHead>{t("columns.email")}</TableHead>
            <TableHead>{t("columns.result")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => {
            const problems = COLUMNS.filter((c) => row.errors[c]);
            return (
              <TableRow key={row.line}>
                <TableCell className="text-ink-muted">{row.line}</TableCell>
                {COLUMNS.map((c) => (
                  <TableCell key={c} className={cn(row.errors[c] && "text-danger")}>
                    {row[c]}
                  </TableCell>
                ))}
                <TableCell>
                  {problems.length > 0 ? (
                    <StatusLabel state="failed">
                      <span>
                        {problems.map((c) => (
                          <span key={c} className="block">
                            {columnLabel[c]}: {row.errors[c]}
                          </span>
                        ))}
                      </span>
                    </StatusLabel>
                  ) : (
                    <span className="text-ink-muted">{t(`result.${row.action}`)}</span>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
