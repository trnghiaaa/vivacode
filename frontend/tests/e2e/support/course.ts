import { AppApi, type VivaSettings } from "./api";
import { freshPassword, uniqueEmail } from "./demo";
import { importFixtureRepo } from "./fixture-repo";
import { newLecturer } from "./lecturer";
import { Inbox } from "./mailpit";

/*
 * A course of its own for a test that generates questions or opens vivas: a new
 * lecturer and one student (or more), each in a team of their own with the
 * single_author fixture repo imported and its Git author mapped to them. The
 * demo course stays as the seed made it, so the other tests and the demo data
 * are never affected. A test that starts no viva deletes the course at the end
 * (deleteCoursesOf). Once a viva has started the course can't be deleted, so
 * those tests leave it behind, where only its own lecturer sees it.
 */
export type VivaStudent = { id: string; email: string; name: string; password: string };

export type VivaCourse = {
  assignmentId: string;
  lecturer: { email: string; password: string };
  /** The first of `students`: the only one unless the test asks for more. */
  student: VivaStudent;
  students: VivaStudent[];
};

const DAY = 24 * 60 * 60 * 1000;

export async function courseWithImportedRepo(
  settings?: VivaSettings,
  studentNames = ["Viva Tester"],
): Promise<VivaCourse> {
  const lecturer = await newLecturer();
  const api = await AppApi.signIn(lecturer.email, lecturer.password);
  try {
    const courseId = await api.createCourse("End-to-end course");
    const students: VivaStudent[] = [];
    for (const name of studentNames) students.push(await joinCourse(api, courseId, name));
    const assignmentId = await api.createAssignment(courseId, {
      title: "Team project",
      deadline: new Date(Date.now() - DAY),
      vivaOpensAt: new Date(Date.now() - DAY),
      vivaClosesAt: new Date(Date.now() + 7 * DAY),
    });
    if (settings) await api.changeVivaSettings(assignmentId, settings);
    for (const [i, { id }] of students.entries()) await addTeamWithRepo(api, assignmentId, `Team ${i + 1}`, id);
    return { assignmentId, lecturer, student: students[0]!, students };
  } finally {
    await api.dispose();
  }
}

/** Adds a student to the course and accepts their emailed invite. */
async function joinCourse(api: AppApi, courseId: string, name: string): Promise<VivaStudent> {
  const { id, email } = await api.addStudent(courseId, uniqueEmail("student"), name);
  const password = freshPassword();
  const inbox = await Inbox.open(email);
  const visitor = await AppApi.open();
  await api.sendInvite(courseId, id);
  await visitor.acceptInvite((await inbox.nextLink("/invite/")).split("/invite/")[1]!, name, password);
  await visitor.dispose();
  await inbox.dispose();
  return { id, email, name, password };
}

/** A team of one student, with the single_author fixture repo as their work. */
async function addTeamWithRepo(api: AppApi, assignmentId: string, name: string, studentId: string): Promise<void> {
  const teamId = await api.addTeam(assignmentId, name);
  await api.addTeamMember(teamId, studentId);
  await api.mapAllAuthors(importFixtureRepo(teamId, "single_author"), studentId);
}
