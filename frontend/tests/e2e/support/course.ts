import { AppApi } from "./api";
import { freshPassword, uniqueEmail } from "./demo";
import { importFixtureRepo } from "./fixture-repo";
import { Inbox } from "./mailpit";

/*
 * A course of its own for a test that generates questions or opens vivas: a new
 * lecturer, one student in one team, and the single_author fixture repo imported
 * with its Git author mapped to that student. The demo course stays as the seed
 * made it, so the other tests and the demo data are never affected. A course
 * can't be deleted yet, so each run leaves this one behind in the local
 * database, where only its own lecturer sees it.
 */
export type VivaCourse = {
  assignmentId: string;
  lecturer: { email: string; password: string };
  student: { id: string; email: string; name: string };
};

const DAY = 24 * 60 * 60 * 1000;

/** A new lecturer account, made from an invite to the demo course and then taken out of it. */
async function newLecturer(): Promise<{ email: string; password: string }> {
  const demoLecturer = await AppApi.signIn();
  const visitor = await AppApi.open();
  const lecturer = { email: uniqueEmail("lecturer"), password: freshPassword() };
  const inbox = await Inbox.open(lecturer.email);
  const demoCourse = await demoLecturer.demoCourseId();
  try {
    await demoLecturer.inviteStaff(demoCourse, lecturer.email, "lecturer");
    const token = (await inbox.nextLink("/invite/")).split("/invite/")[1]!;
    await visitor.acceptInvite(token, "Course Tester", lecturer.password);
  } finally {
    const id = await demoLecturer.staffId(demoCourse, lecturer.email);
    if (id) await demoLecturer.removeMember(demoCourse, id);
    await inbox.dispose();
    await visitor.dispose();
    await demoLecturer.dispose();
  }
  return lecturer;
}

export async function courseWithImportedRepo(): Promise<VivaCourse> {
  const lecturer = await newLecturer();
  const api = await AppApi.signIn(lecturer.email, lecturer.password);
  try {
    const courseId = await api.createCourse("End-to-end course");
    const name = "Viva Tester";
    const student = await api.addStudent(courseId, uniqueEmail("student"), name);
    const assignmentId = await api.createAssignment(courseId, {
      title: "Team project",
      deadline: new Date(Date.now() - DAY),
      vivaOpensAt: new Date(Date.now() - DAY),
      vivaClosesAt: new Date(Date.now() + 7 * DAY),
    });
    const teamId = await api.addTeam(assignmentId, "Team 1");
    await api.addTeamMember(teamId, student.id);
    const repositoryId = importFixtureRepo(teamId, "single_author");
    await api.mapAllAuthors(repositoryId, student.id);
    return { assignmentId, lecturer, student: { id: student.id, email: student.email, name } };
  } finally {
    await api.dispose();
  }
}
