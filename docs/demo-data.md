# Demo data

Every laptop starts with the same course, repos, questions and vivas. Use them in meetings, demos and while you build a page, so everyone sees the same thing. All names, emails and code are invented.

`python -m vivacode.seed` creates the data. The backend container runs it on every start, so with `docker compose up` you don't need to run anything.

## Sign in

The password for every account is `VivaCode-Demo-2026`.

| Role | Email | Name | Team |
| --- | --- | --- | --- |
| Lecturer | `lecturer@vivacode.test` | Demo Lecturer (owns the course) | |
| Tutor | `tutor@vivacode.test` | Demo Tutor | |
| Student | `student1@vivacode.test` | An Nguyen | Team 1 |
| Student | `student2@vivacode.test` | Binh Tran | Team 1 |
| Student | `student3@vivacode.test` | Chi Le | Team 2 |
| Student | `student4@vivacode.test` | Dung Pham | Team 2 |
| Student | `student5@vivacode.test` | Giang Vo | Team 1 |

The course is `DEMO101`, with one assignment, "Team project".

## Where each student starts

Each student is at a different step, so most pages have something to show straight away.

| Student | Starts with | Use it to show |
| --- | --- | --- |
| 1, An Nguyen | Viva submitted and scored, one flag to review (second tab, on question 5), no decision | Vivas list (L10), Viva review (L11), saving a decision, a submitted viva on Student home (ST1) |
| 2, Binh Tran | 8 questions approved, viva open | Taking a viva as a student (ST1 to ST5) |
| 3, Chi Le | 12 questions, none selected | Reviewing, selecting and approving questions (L9) |
| 4, Dung Pham | 8 questions approved, viva not open | Opening a viva (L5) |
| 5, Giang Vo | Low contribution, 6 questions, none selected | Approving a shorter viva of 3 to 7 questions (L9) |

Student 1's viva has a transcript but no recordings, so L11 has nothing to play. Its answers and scores were written by hand.

## The two repos

| Team | Repo | Language | About |
| --- | --- | --- | --- |
| Team 1 | `library-loans` | Java | A small library: catalogue, loans, fines and a waiting list |
| Team 2 | `study-planner` | JavaScript, HTML, CSS | A web page that spreads study tasks over the week |

Each has 12 commits, and each commit's email is the student's demo account. The seed builds the repos on disk and runs the real import on them, so what L7 and L8 show comes from the real analysis:

- Students 1 to 4 each have 6 hot spots.
- Student 5 wrote only 2 suitable functions, so the analysis itself raises the low-contribution flag.
- In Team 2, `update` in `js/app.js` is shared by both students.
- Student 4 pushed a large commit 20 hours before the deadline, so 3 of their hot spots are marked as a late commit.

The GitHub addresses on L7 are invented and don't open. **Don't press Re-import on Team 2:** it tries to download the repo, fails, and leaves the team with a failed import ([fix-later.md](fix-later.md), "Re-import fails for the demo repos").

## Try the whole flow

1. As the lecturer, open Team project and look at a team's authorship map.
2. On Questions, choose Chi Le, press Auto-select 8, then Approve.
3. On Teams, press Open vivas for Chi Le or Dung Pham.
4. Sign in as that student, or as student 2, and take the viva. Use a second browser or a private window, so you stay signed in as the lecturer.
5. Back as the lecturer, open Vivas, review the viva and save a decision.

With `LLM_PROVIDER_OVERRIDE=fake` (the default for local work), transcripts, follow-ups and scores are fixed samples. For real ones, put your own Groq key in `.env` and empty that setting.

## What a restart changes

A restart never undoes your changes to repos, questions, vivas, teams or names. Each time, the seed only:

- gives the demo accounts their password and role back, and clears a sign-in lockout
- puts back a demo account that was removed from the course
- moves the closing date 21 days ahead if the viva window has closed

The repos, questions and vivas are added once. If you delete all course data on Course settings, they stay deleted.

**A database from before week 9** gets student 5, the repos, the questions and the vivas at the next start, as long as its two teams still have their first members and nobody has added a repo, questions or a viva. Otherwise the seed leaves the data alone and says why in the backend log.

To start again from zero (**this deletes everything in your local database**):

```bash
docker compose down -v && docker compose up -d
```

To fix the accounts without restarting:

```bash
docker compose exec backend python -m vivacode.seed
```

## Load test

```bash
docker compose exec backend python -m vivacode.seed --load-test
```

This adds a separate course, `LOAD101`, with 20 students (`loadtest01@vivacode.test` to `loadtest20@vivacode.test`, same password) in 10 teams. Each has 8 approved questions and an open viva. The first run takes about a minute.

- Run it again to start over: it deletes the load-test students' vivas and recordings and opens new ones. The demo course is not touched.
- It only runs on a laptop or in CI with `LLM_PROVIDER_OVERRIDE=fake`.
- Set `COOKIE_SECURE=false` for the load test. The script calls the backend over plain `http`, and Python clients don't send secure cookies there.

## Large course

```bash
docker compose exec backend python -m vivacode.seed --large-course
```

This adds a separate course, `LARGE101`, with 200 students (`large001@vivacode.test` to `large200@vivacode.test`, same password) in 50 teams: the largest course the design allows. In each team, two students have a submitted viva, one has questions waiting for review, and one never committed. It takes one to two minutes; wait for it to finish before you sign in. A second run changes nothing, and the limits are the same as for the load test.

## Change the demo data

| To change | Edit |
| --- | --- |
| Accounts, course, teams | `backend/src/vivacode/seed.py` |
| A repo's code or commits | `backend/seed/repos/<repo>/`: `commits.json` lists the commits, and `commits/<commit>/` holds the full text of each file that commit writes |
| Questions | `backend/seed/questions.json`: `in_viva` marks the 8 that are asked (for student 3, only the load test uses it) |
| Student 1's answers and scores | `backend/seed/viva.json`: each quote must be copied exactly from one of that question's answers |
| Who starts where | `add_starting_points()` in `backend/src/vivacode/seed_content.py` |
| Load test | `backend/src/vivacode/seed_load_test.py` |
| Large course | `backend/src/vivacode/seed_large_course.py` |

- The questions were generated once with Groq and then checked by a person. The seed never calls an AI.
- Every question goes through the validator again when the seed runs. If you change code that a question quotes, update its lines and snippet too, or the seed stops with a message that names the question.
- Your own database keeps its old data after an edit: start again from zero to see the change.
- Run `uv run pytest tests/integration/test_seed.py tests/integration/test_seed_content.py` in `backend/`.
