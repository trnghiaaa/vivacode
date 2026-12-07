"""Pydantic schemas for repository author mapping and authorship maps (M4, L7, L8)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from vivacode.schemas.repositories import AssessedCommit

FunctionUnitKind = Literal["function", "block", "notebook_cell"]
SkippedFileReason = Literal["lfs", "submodule", "binary", "too_large"]


class GitAuthor(BaseModel):
    """One Git author identity discovered in the repository (GET /repositories/{id}/authors)."""

    id: uuid.UUID
    name: str
    email: str
    commits: int
    lines: int
    user_id: uuid.UUID | None
    ignored: bool


class SaveAuthorItem(BaseModel):
    """One author mapping entry submitted to PUT /repositories/{id}/authors."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    user_id: uuid.UUID | None = None
    ignored: bool = False

    @model_validator(mode="after")
    def _reject_ignored_with_user(self) -> SaveAuthorItem:
        if self.ignored and self.user_id is not None:
            raise ValueError("An ignored Git author cannot also be mapped to a student.")
        return self


class SaveAuthorsRequest(BaseModel):
    """PUT /repositories/{id}/authors request body."""

    model_config = ConfigDict(extra="forbid")

    authors: list[SaveAuthorItem] = Field(max_length=500)

    @model_validator(mode="after")
    def _reject_duplicate_ids(self) -> SaveAuthorsRequest:
        seen: set[uuid.UUID] = set()
        for item in self.authors:
            if item.id in seen:
                raise ValueError("Duplicate author id in mapping request.")
            seen.add(item.id)
        return self


class OwnershipPart(BaseModel):
    """One member's ownership percentage (0 to 100) in a file or function, largest first."""

    user_id: uuid.UUID
    percent: float


class AuthorshipMember(BaseModel):
    """Team member entry in roster order (sets swatch colours on L8)."""

    id: uuid.UUID
    name: str


class AuthorshipTotals(BaseModel):
    """Analysed source file and line totals for the repository."""

    files: int
    lines: int


class AuthorshipFileSummary(BaseModel):
    """Per-file summary row on L8's file list (including skipped LFS/binary/submodule files)."""

    path: str
    lines: int
    shares: list[OwnershipPart]
    language: str | None = None
    best_effort: bool = False
    skip_reason: SkippedFileReason | None = None


class AuthorshipStudentStats(BaseModel):
    """Per-student authorship summary on L8."""

    user_id: uuid.UUID
    lines: int
    owned: int
    shared: int


class AuthorshipOverview(BaseModel):
    """GET /repositories/{id}/authorship (without ?file=): repo authorship overview for L8."""

    commit: AssessedCommit
    totals: AuthorshipTotals
    members: list[AuthorshipMember]
    files: list[AuthorshipFileSummary]
    students: list[AuthorshipStudentStats]


class FileFunctionAuthorship(BaseModel):
    """One function, notebook cell, or 30-line fallback block within a file (L8)."""

    id: uuid.UUID
    name: str
    kind: FunctionUnitKind
    best_effort: bool
    start_line: int
    end_line: int
    owner: uuid.UUID | None
    shares: list[OwnershipPart]


class FileAuthorship(BaseModel):
    """GET /repositories/{id}/authorship?file=<path>: code, line authors, and functions."""

    path: str
    language: str | None = None
    best_effort: bool = False
    skip_reason: SkippedFileReason | None = None
    code: str
    line_authors: list[uuid.UUID | None]
    functions: list[FileFunctionAuthorship]
