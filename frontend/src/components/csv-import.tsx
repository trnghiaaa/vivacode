"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import type { UseMutationResult } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { CheckboxField } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Field } from "@/components/form-field";
import { Notice } from "@/components/notice";
import { StatusLabel } from "@/components/status-marker";
import { ApiError } from "@/lib/api/client";
import { signInPathFor } from "@/lib/auth/routes";
import { cn } from "@/lib/utils";

/*
 * CsvImport: every CSV import, inside an inline panel (students on L3, teams
 * on L5; design section 5, CSV files).
 *
 * 1. Choose a file and press Check file. The server reads it without saving
 *    (dry run) and answers row by row.
 * 2. The preview lists every row with what it will do, or its problems in
 *    red. Nothing is saved until every row is fine, or the person ticks
 *    "Skip the rows with problems".
 * 3. Import sends the same file again to be saved.
 *
 * The 1 MB limit is checked here first, so a large file is not uploaded for
 * nothing; the server checks it too (file_too_large).
 */

const MAX_BYTES = 1024 * 1024;

/** A row as the server read it: its line in the file and its problems, by column. */
export type CsvRow = { line: number; errors: Partial<Record<string, string>> };

export type CsvColumn<Row> = {
  key: string;
  label: string;
  cell: (row: Row) => React.ReactNode;
};

type FormError = { message: string; requestId?: string | null };

export function CsvImport<Row extends CsvRow, Result>({
  id,
  preview,
  save,
  columns,
  outcome,
  changes = () => true,
  texts,
  onImported,
}: {
  /** The file field's id. */
  id: string;
  preview: UseMutationResult<{ rows: Row[] }, ApiError, File>;
  save: UseMutationResult<Result, ApiError, { file: File; skipInvalid: boolean }>;
  /** The file's columns; a column whose key has an error shows in red. */
  columns: CsvColumn<Row>[];
  /** What a row without problems will do: "New", "Joins Team 2". */
  outcome: (row: Row) => React.ReactNode;
  /** False for a row that is fine but changes nothing; it is left out of the button's count. */
  changes?: (row: Row) => boolean;
  texts: {
    file: string;
    fileHelp: string;
    previewLabel: string;
    /** "3 rows are ready: 2 new, 1 already in the course." */
    summary: (ready: Row[]) => React.ReactNode;
    /** "Import 3 students" */
    submit: (count: number) => string;
  };
  onImported: (result: Result) => void;
}) {
  const t = useTranslations("csvImport");
  const tErrors = useTranslations("apiErrors");
  const tStates = useTranslations("states");

  const fileInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [formError, setFormError] = useState<FormError | null>(null);
  const [checked, setChecked] = useState<{ file: File; rows: Row[] } | null>(null);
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
        setChecked({ file, rows: result.rows });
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

  const errorNotice = formError ? (
    <Notice tone="error">
      {formError.message}
      {formError.requestId ? (
        <span className="mt-1 block text-13">{tStates("requestId", { id: formError.requestId })}</span>
      ) : null}
    </Notice>
  ) : null;

  if (checked) {
    const { rows } = checked;
    const valid = rows.filter((r) => Object.keys(r.errors).length === 0);
    const invalidCount = rows.length - valid.length;
    const changing = valid.filter(changes).length;
    const canImport = changing > 0 && (invalidCount === 0 || skipInvalid);
    const busy = save.isPending;

    return (
      <div className="mt-4 flex flex-col gap-4.5" aria-busy={busy}>
        {errorNotice}

        {rows.length === 0 ? (
          <p className="m-0">{t("noRows")}</p>
        ) : (
          <>
            <p className="m-0" role="status">
              {texts.summary(valid)}
              {invalidCount > 0 ? <span className="text-danger"> {t("summaryProblems", { count: invalidCount })}</span> : null}
            </p>
            <PreviewTable rows={rows} columns={columns} outcome={outcome} label={texts.previewLabel} />
          </>
        )}

        {invalidCount > 0 && changing > 0 ? (
          <CheckboxField
            label={t("skip", { count: invalidCount })}
            checked={skipInvalid}
            onChange={(event) => setSkipInvalid(event.target.checked)}
          />
        ) : null}

        <div className="flex flex-wrap items-center gap-4">
          {changing > 0 ? (
            <Button
              disabled={!canImport || busy}
              onClick={() => {
                setFormError(null);
                save.mutate({ file: checked.file, skipInvalid }, { onSuccess: onImported, onError: showError });
              }}
            >
              {busy ? t("submitting") : texts.submit(changing)}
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
      {errorNotice}

      <Field id={id} label={texts.file} help={texts.fileHelp} error={fileError ?? undefined} className="max-w-measure">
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

/* Every row as the server read it; a row with problems names them in red in the Result column. */
function PreviewTable<Row extends CsvRow>({
  rows,
  columns,
  outcome,
  label,
}: {
  rows: Row[];
  columns: CsvColumn<Row>[];
  outcome: (row: Row) => React.ReactNode;
  label: string;
}) {
  const t = useTranslations("csvImport");

  return (
    // Focusable, so a long preview also scrolls with the keyboard; the focus ring sits inside the box.
    <div
      role="group"
      tabIndex={0}
      aria-label={t("scroll", { label })}
      className="max-h-[360px] overflow-y-auto focus-visible:-outline-offset-2"
    >
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead className="w-[60px]">{t("line")}</TableHead>
            {columns.map((c) => (
              <TableHead key={c.key}>{c.label}</TableHead>
            ))}
            <TableHead>{t("result")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => {
            const problems = columns.filter((c) => row.errors[c.key]);
            return (
              <TableRow key={row.line}>
                <TableCell className="text-ink-muted">{row.line}</TableCell>
                {columns.map((c) => (
                  <TableCell key={c.key} className={cn(row.errors[c.key] && "text-danger")}>
                    {c.cell(row)}
                  </TableCell>
                ))}
                <TableCell>
                  {problems.length > 0 ? (
                    <StatusLabel state="failed">
                      <span>
                        {problems.map((c) => (
                          <span key={c.key} className="block">
                            {t("problem", { column: c.label, message: row.errors[c.key]! })}
                          </span>
                        ))}
                      </span>
                    </StatusLabel>
                  ) : (
                    <span className="text-ink-muted">{outcome(row)}</span>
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
