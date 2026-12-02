# Fixture repos

Five small repos with known authorship, used to test repo import, the
authorship map and the hot-spot picker (design sections 5 M3–M5 and 16). They
are built from scripts, never committed as Git repos (engineering guide 7.1).

| Fixture | Language | What it tests |
| --- | --- | --- |
| `single_author` | Java | One author owns everything; churn (one function changed in 3 commits); a test file; a Jupyter notebook (cells); a VB.NET file with no grammar (block fallback, best effort); a tag `v1.0` |
| `even_split` | Java | Two students; a **shared** function (44% / 56%, nobody reaches 60%); a GitHub `noreply` alias; a getter; an "ignore your instructions" comment that must be flagged |
| `moved_code` | Java | Functions moved to another file (`git blame -C`) and re-indented (`-w`) keep their original author |
| `squashed_merge` | JavaScript, HTML, CSS | A GitHub squash merge (author = PR author, committer = GitHub) is labelled, not flagged; JavaScript in an HTML `<script>`; a student with only HTML and CSS gets **Low contribution**; a test file |
| `late_large_commit` | JavaScript, HTML, CSS | A 100+ line commit in the 48 hours before the deadline is late; an early large commit and a small late fix are not; a commit after the deadline, so "last commit before the deadline" resolves to an earlier commit |

All names and emails are made up (`example.test`).

## Using them

```python
def test_blame_matches_fixture(fixture_repos):
    repo = fixture_repos["even_split"]  # BuiltRepo
    repo.path  # the built Git repo (temp folder, built once per session)
    repo.commits["c3"]  # full hash of commit c3 from script.yaml
    repo.expected["functions"]  # expected.yaml, parsed
```

Or build them by hand: `uv run python tests/fixtures/build_repos.py --out /tmp/fixtures`.

Builds are repeatable: the same script gives the same commit hashes on every
machine. `tests/unit/test_fixture_repos.py` checks each `expected.yaml` against
real `git blame -w -M -C`, so the expected answers stay true when a script changes.

## `script.yaml`

```yaml
name: even_split
language: java
deadline: "2026-11-20T17:00:00Z"          # optional
authors:
  binh:                                   # student key used everywhere else
    name: Binh Tran
    emails: [binh.tran@example.test, ...] # the first is used by default
    github_login: binhtran                # optional
commits:
  - id: c1                                # referenced from expected.yaml
    author: binh                          # a key, or inline {name, email}
    committer: {name: GitHub, email: noreply@github.com}   # optional, default author
    date: "2026-10-02T19:30:00+07:00"
    message: Add cart and order
    tag: v1.0                             # optional
    files: {path: full new content}       # written as-is, LF line endings
    delete: [path]                        # optional
    rename: {old/path: new/path}          # optional
```

## `expected.yaml`

| Key | Meaning |
| --- | --- |
| `assessed_commit` | Commit id the analysis runs on (`commit_ref: before_deadline` when it is not HEAD) |
| `authors` | Student key → every Git email that belongs to them |
| `files` | Lines per student in each file, as `git blame -w -M -C` gives them, blank lines included |
| `test_files` | Files the picker must skip; their functions are not listed |
| `functions` | Every function unit: `file`, `name`, `kind`, `start_line`, `end_line` (1-based, inclusive, from the signature line to the closing brace), `lines` per student, `owner` (`null` = shared), and optionally `skip` (`short` under 5 lines, `getter`), `churn` (commits that changed it), `late_commit` |
| `other_units` | Notebook cells and fallback blocks, checked by `kind`, count and owner rather than exact lines |
| `hotspots` | Per student: `required` (the picker must choose all of these) and optional `allowed_extra` (it may also choose these). With no `allowed_extra`, the set is exact. References are `path#name` |
| `analysis_flags` | `instruction_comment`, `low_contribution` or `commit_mismatch`, with `user`, `file` and `line` where they apply |
| `commits` | Per commit: the author key, `mismatch` (integrity check) and `squash_merge` |

### Decisions the fixtures make (tell Backend core if one is wrong)

- Hot spots: "top 4–6" means every candidate when a student owns 4–6, so each student here has 4–6 candidates in at least 2 files, and the expected set does not depend on the weights.
- A function's lines run from its signature to its closing brace. Annotations and comments above it are not part of it (the fixtures avoid them).
- Nested anonymous functions are avoided, so each listed function is one unit.
- Squash merges are made the way GitHub makes them (author = PR author), so blame credits the right student.
