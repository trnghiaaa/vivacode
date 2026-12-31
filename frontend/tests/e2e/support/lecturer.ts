import { AppApi } from "./api";
import { freshPassword, uniqueEmail } from "./demo";
import { Inbox } from "./mailpit";

export type Lecturer = { email: string; password: string };

/**
 * A new lecturer account, for a test that creates courses: made from an invite
 * to the demo course and then taken out of it, so the demo lecturer still owns
 * just the demo course. The test deletes its courses with deleteCoursesOf when
 * no viva was started in them; the account itself stays.
 */
export async function newLecturer(): Promise<Lecturer> {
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

/** Deletes the courses a test made as this lecturer. Call it in a `finally`, so a failed test cleans up too. */
export async function deleteCoursesOf(lecturer: Lecturer): Promise<void> {
  const api = await AppApi.signIn(lecturer.email, lecturer.password);
  try {
    await api.deleteOwnCourses();
  } finally {
    await api.dispose();
  }
}
