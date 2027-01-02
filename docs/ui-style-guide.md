# VivaCode UI style guide

How every page is built so they all look and behave the same. The look comes from the design canvas; this guide is the code side of it. Page behaviour is in [design section 13](design/09-frontend.md), and code rules in the [engineering guide](engineering-guide.md) (3.2, 4.3).

## Rules

1. **Tailwind classes with our tokens only.** No hex values, no copied `style="…"` from the mockups. The Tailwind defaults for colour, font size, tracking, radius and shadow are switched off in `globals.css`, so `bg-white`, `text-sm` or `rounded-lg` do not exist. If a class does nothing, it is not a token. `npm run lint:tokens` (part of `npm run lint`, so CI runs it on every pull request) fails on any colour literal (`#hex`, `rgb()`, `oklch()`…), arbitrary colour class (`bg-[#fff]`) or Tailwind default palette class (`bg-white`, `text-gray-500`) outside `globals.css`. A line that truly needs a literal ends with the comment `design-tokens-ignore` and says why.
2. **`style={…}` only for values computed from data**: a bar width (`width: 62%`), a timeline segment's flex grow, a Shiki token colour. Nothing else.
3. **Use the shared component** when one exists (list below). Do not restyle it per page; change the shared one so every page gets the fix.
4. **No hard-coded interface text.** Strings come from `messages/en.json` through next-intl (`useTranslations`). Shared components take page text as props.
5. **Flat and square.** 2px corners (`rounded-control`), no shadows, no gradients, no animation except the spinner. Structure comes from rules: a 1px **ink** rule opens a section, a 1px **hairline** (`border-line`) separates rows.

## Tokens (`frontend/src/styles/globals.css`)

### Colour

| Token | Hex | Use |
| --- | --- | --- |
| `paper` | #fbfaf7 | Page background |
| `surface` | #ffffff | Fields, code panel, inline panels, menus |
| `sunken` | #f3f1ec | Read-only fields, notices, banners |
| `chrome` | #f6f4ef | Code panel tab bar |
| `skeleton` | #ece8e1 | Loading bars |
| `highlight` | #fbf3d5 | Asked-about or cited code lines; the AI usage warning strip |
| `ink` | #1f1d1a | Text, section rules, primary button, focus outline |
| `ink-soft` | #46423c | Secondary body text, explanations, quotes |
| `ink-muted` | #66615a | Labels, meta, table headers, footer |
| `ink-faint` | #6f6a62 | Code line numbers |
| `line` | #e5e1d9 | Hairlines, meter tracks |
| `line-strong` | #857f73 | Control borders, outline markers, upcoming progress |
| `disabled` / `disabled-line` | #efece6 / #d6d1c7 | Disabled primary button |
| `danger` | #b3261e | Errors, failed steps, "Recording" |
| `record` | #d93025 | The recording dot only |
| `code`, `syntax-*` | One Light | Code text and syntax (used by Shiki, not by hand) |
| `author-1` … `author-4` | #2a78d6, #eb6834, #1baf7a, #eda100 | Team members on the authorship map, in roster order |

Write them as `bg-paper`, `text-ink-muted`, `border-line-strong`. The shadcn names (`primary`, `muted`, `border`…) also exist, but only so newly generated shadcn code renders in our colours. Do not use them in our code.

### Type

Fonts: **Hanken Grotesk** (`font-sans`, the default) and **Fragment Mono** (`font-mono`: code, file paths, emails, Git authors). Sizes are `text-10` … `text-48`, in px: 10, 11, 12, 13, 14, 15, 16, 17, 18, 20, 22, 24, 26, 28, 30, 32, 40, 48.

Body size comes from the shell: **14px** on staff pages (line height `leading-ui`, 1.45) and **16px** on public, student and viva pages (`leading-body`, 1.5).

Use a **type role** instead of combining size, weight and tracking by hand:

| Class | Spec | Example |
| --- | --- | --- |
| `type-page-title` | 32 / 600 / −0.02em / 1.1 | "Courses", "Assignment 2", "Sign in" |
| `type-state-title` | 40 / 600 / −0.02em | "Waiting for a place", "Your viva is paused" |
| `type-question` | 30 / 500 / 1.28 / −0.015em | The question on the viva screen |
| `type-question-review` | 22 / 500 / 1.32 / −0.01em | The question on the review page |
| `type-list-title` | 22 / 600 | A course or viva in a list |
| `type-empty-title` | 24 / 600 | Empty state heading |
| `type-panel-title` | 18 / 600 | Inline panel and dialog title |
| `type-section-title` | 16 / 600 | Section heading over a rule |
| `type-stat` | 32 / 400 / 1 / tabular | Numbers in a stat row |
| `type-timer` | 48 / 300 / 1 / −0.03em / tabular | Answer countdown |
| `type-meta` | 13, ink-muted | Help under a field, captions |
| `type-badge` | 12 / 600 / 0.02em | Outlined tags |
| `link-button` | underlined ink text | "Cancel", "Override", "Retry" as buttons |

Field labels are semibold (`Label`). Numbers in tables use `tabular-nums` (already on `TableCell`).

### Sizes

| Token | Value | Use |
| --- | --- | --- |
| `h-control` | 44px | Every field and button |
| `h-control-md` / `-sm` / `-xs` | 40 / 36 / 30px | Row confirm button / viva top bar and decision bar / staff top-bar menus |
| `h-control-lg` / `-xl` | 56 / 60px | Start viva / Done, Start answering now |
| `h-topbar` / `h-topbar-student` | 52 / 56px | Staff / public, student and viva top bars |
| `w-sidebar`, `w-logo` | 168 / 144px | Staff sidebar and logo |
| `max-w-form` … `max-w-student` | 440 → 1200px | Content widths: `form` 440, `measure-sm` 560, `measure` 600, `prose` 640, `narrow` 720, `settings` 860, `step` 880, `question` 900, `split` 980, `page` 1040, `student` 1200 |

Spacing uses the normal 4px Tailwind scale. The design's 6, 10, 14, 18, 22 and 26px gaps are `1.5`, `2.5`, `3.5`, `4.5`, `5.5`, `6.5`. Recurring ones: section heading `mt-9` (36px), stat row padding `pt-3 pr-4.5 pb-3.5`, table cells `py-3 pr-3.5`, staff main `px-8 pt-6.5`.

Shadows exist only as inset bars: `shadow-tab` (active code tab) and `shadow-selected` (selected list row, 3px left bar). Focus is a 2px ink outline, 3px offset, on every focusable element (set globally).

## Components

`components/ui/` holds the shadcn/ui primitives, rewritten to the design. Everything else is in `components/`.

### Primitives (`components/ui/`)

| Component | Notes |
| --- | --- |
| `Button` | `variant`: `primary` (one per area), `secondary`, `link`. `size`: `default` 44, `md` 40, `sm` 36, `xs` 30, `lg` 56, `xl` 60. A disabled primary turns pale; a disabled secondary fades. `asChild` for links |
| `Input`, `Textarea` (`mono`), `NativeSelect` (`size="xs"`) | 44px fields. `readOnly` or `disabled` turns them sunken. Selects are the browser's own |
| `Label` | Semibold |
| `Checkbox`, `CheckboxField` | Native checkbox, ink accent. `CheckboxField` adds the label and a grey description |
| `RadioGroup`, `RadioItem`, `RadioInline` | Fieldset with legend. Options stacked with descriptions, or inline (decision bar) |
| `Badge` | Outlined tag: "Real students", "Demo" |
| `Table` and parts | Ink rule under the header, hairlines between rows, no fills. Needs an `aria-label`. Takes keyboard focus only while it is wider than its box |
| `Progress` | Flat bar: `size` 3, 4 or 6px, `tone` ink or muted |
| `Skeleton`, `Separator` (`tone="strong"` for an ink rule) | |
| `Tabs` | In-page tabs (review attempts). Page sections use `SectionTabs` |
| `DropdownMenu`, `Dialog`, `AlertDialog` | White, 1px ink border, no shadow. Prefer `InlinePanel` where the design draws one |

### Shells

| Component | Pages |
| --- | --- |
| `AppShell` | Every lecturer and tutor page. Pass `user`, `courses`, the current `course` (adds its assignments to the sidebar) and `active`. Children start with `Breadcrumbs`, `PageHeader`, `SectionTabs` |
| `StudentShell` | Student home |
| `VivaShell` + `StepContent` | Consent to Submitted: locked top bar with `status`, `progress`, Help in a new tab, and a leave-page warning. `fill` for the viva screen; `banner` for "You left fullscreen" |
| `PublicShell` | Sign in, invite, reset, privacy, no access. `width`: `form`, `split`, `page` |
| `SiteFooter`, `UserMenu`, `CourseSwitcher` | Used by the shells |

### Page structure

| Component | What it is |
| --- | --- |
| `Breadcrumbs`, `PageHeader`, `SectionTabs` (`page-header.tsx`) | Top of every staff page |
| `SectionHeading` | 16px heading over an ink rule, controls on the right |
| `StatRow` | The row of big numbers under an ink rule |
| `Field`, `FieldRow` | Label, control, help or error; wires `id` and `aria-describedby` |
| `InlinePanel` | White panel with ink border and Cancel ("New course", "Reset viva") |
| `Notice` (`info`, `error`), `Banner` | In-page message; full-width strip. `Banner` is grey and read out at once (viva screen); `tone="warning"` is yellow and read out politely |
| `UsageBanner` | The warning strip on every lecturer page when an AI model is at 80% of a daily limit (S9). `StaffShell` adds it, for lecturers only |
| `DataTable` | Columns plus rows, with built-in loading skeleton, empty and error slots. Sorting and filtering go to the API |
| `ConfirmDialog` | Destructive or irreversible actions, optional type-to-confirm |
| `DeleteButton` | Asks first, then deletes a course, assignment or team; shows the server's reason if refused |

### Page states (`page-states.tsx`)

Every page shows exactly one of these until its content is ready:

- `LoadingState` with `TableSkeleton` (real column names) or `SkeletonLines`. Text such as "Loading vivas…".
- `EmptyState`: heading, one sentence, the next step as a primary button.
- `ErrorState`: red ✕ heading, what happened ("Nothing was changed."), **Try again**, an optional hint and the request ID.

### Status and progress

| Component | What it is |
| --- | --- |
| `StatusMarker`, `StatusLabel`, `StatusLegend` | The 9px square: `done` (filled), `partial` (half), `todo` (outline), `failed` (red ✕). Always next to a word |
| `StatusPipeline`, `StatusPipelineHeader` | A team's step cells on L2/L5 |
| `JobProgress` | A job's steps with durations, optional progress bar, error with Retry. The page polls `GET /jobs/{id}` every 2 s |
| `VivaProgress` | Question segments in the viva top bar |

### Viva screen

| Component | What it is |
| --- | --- |
| `CodeViewer` | Code panel: tab bar, numbered lines, `highlight` ranges, author gutter, caption. `size="lg"` and `protect` on ST4. Lines come from `highlightLines()` in `lib/code/highlight.ts` (server only) |
| `AnswerBar` | The four-cell bottom bar under an ink rule |
| `RecordingIndicator`, `BusyStatus`, `Spinner` | Red dot "Recording"; "Saving your answer…"; "Retrying…" |
| `CountdownText`, `CountdownRing`, `useCountdown` | Answer timer (48px) and thinking ring. They always count to the server's deadline |
| `LevelMeter` + `useAudioLevel` (`lib/audio/level-meter.ts`) | Live mic level: `compact` in the viva, `large` on the mic check |

### Review page

| Component | What it is |
| --- | --- |
| `VivaTimeline` | One segment per answer, widths by length, flags under the bar |
| `TranscriptBlock`, `AudioPlayButton` | Answer or follow-up with play button, evidence underlines and "Mark transcript not accurate" |
| `ScoreCard`, `ScoreSegments` | One rubric score with confidence, quote and Override; a 0 to 3 average as three bars |
| `FlagBadge`, `FlagCount`, `FlagItem` | ◆ Review / ○ Info |
| `ViewToggleGroup` | The Shelf: choose and order up to 3 columns |
| `TextToggleGroup` | 1× / 1.5× |
| `OwnershipBar`, `AuthorSwatch`, `authorColorClass` | Authorship colours |

For a single show/hide switch ("Lines around the asked ones", "Use this desk for every viva"), use `CheckboxField`.

### AI usage (L12)

| Component | What it is |
| --- | --- |
| `RequestsChart` (`features/usage/requests-chart.tsx`) | Bars per day, made of plain elements and tokens (no chart library). Bars are `ink`; the `author-*` colours stay for people. The chart is one labelled image, with every number under "Show as a table" |

## Page recipes

**Staff page**

```tsx
<AppShell user={me} courses={courses} course={course} active={{ area: "assignment", assignmentId }}>
  <Breadcrumbs items={[{ label: t("nav.courses"), href: "/courses" }, { label: course.code, href: `/courses/${course.id}` }, { label: a.title }]} />
  <PageHeader title={a.title} meta={…} actions={<Button>…</Button>} />
  <SectionTabs items={…} />
  <StatRow className="mt-5" stats={…} />
  {/* content, or LoadingState / EmptyState / ErrorState */}
</AppShell>
```

**Student step page** (consent, mic check, waiting, paused, submitted)

```tsx
<VivaShell status={t("…")} progress={{ current: 0, total: 8 }}>
  <StepContent>
    <span className="text-ink-muted">{assignment} viva</span>
    <h1 className="mt-1.5 type-state-title">…</h1>
  </StepContent>
</VivaShell>
```

**Viva screen**: `VivaShell fill`, then a `main` of `max-w-page` with the `type-question` heading and a `CodeViewer size="lg" protect`, then an `AnswerBar` whose cells change with the viva state.

**Form** (sign in is the reference: `features/auth/sign-in-form.tsx`)

- React Hook Form with a Zod schema built inside the component, so its messages come from `en.json`. Put `noValidate` on the `<form>` so our messages show, not the browser's.
- Each control goes in a `Field` with `error={errors.x?.message}`. One form-level `Notice tone="error"` sits at the top of the form.
- Submit through a mutation hook in `lib/api/` (for example `useSignIn`), never `fetch`. Hooks call `apiRequest`, which adds the CSRF header and throws an `ApiError`.
- Handle errors by `error.code`. A `validation_error` puts `error.fields` onto the matching fields. Other codes show the server's message (it is safe to show) or an `apiErrors.*` text, plus the request ID for `internal_error`.
- While submitting, disable the button and change its label ("Signing in…").

**Data loaded on the server** (Accept invite is the reference: `app/(public)/invite/[token]/page.tsx`): call `serverGet` from `lib/api/server.ts` in the page, catch the `ApiError`, and show `ServerErrorState` for failures. Its Try again reloads the page's data.

**API types**: `lib/api/types.ts` is written by hand until the backend publishes `openapi.json`, then each type is replaced by its generated one (`npm run gen:api`).

**Tests**: Vitest and Testing Library, next to the file (`*.test.tsx`). Render with `renderWithProviders` from `src/test/render.tsx` and stub `fetch` with `jsonResponse`. Run `npm test`.

## Accessibility checklist

- Every control has a visible label (`Field`, `CheckboxField`, `RadioItem`) or an `aria-label` when it has no visible text.
- Markers, bars and meters always have a word beside them or an `aria-label` (the components do this).
- Timers use `role="timer"` with a spoken label; progress uses `role="progressbar"`.
- Keep focus outlines; never remove `:focus-visible`.
- Text contrast: `ink-muted` (#66615a) is the lightest colour allowed for text on `paper` or `surface`.

## Not built yet

These mockups are on the canvas but are beyond the 20 core features (M1 to M20), so they have no components here yet: practice viva (S1), lecturer sign-up (C8), contribution report (C6), text-answer mode (S5), show me the line (S17). Report a technical problem (S18) has a slot (`VivaShell actions`) but no button.
