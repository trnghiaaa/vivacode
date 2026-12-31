import { expect, request, type APIRequestContext, type APIResponse } from "@playwright/test";

import { DEMO_LECTURER, DEMO_PASSWORD } from "./demo";

/*
 * Test set-up through the API. Adding a student and sending the invite are
 * L3's job and L3 gets its own tests, so the invite and reset tests start from
 * the email instead of clicking through L3. Calls go through the frontend's
 * /api proxy with the same Origin and X-CSRF-Token headers the browser sends
 * (engineering guide 7.3).
 */
const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3000";

export type CourseStudent = { id: string; email: string };

/** The viva settings a test can change from the defaults (L6). */
export type VivaSettings = {
  thinking_seconds?: number;
  answer_seconds?: number;
  concurrency_cap?: number;
};

export class AppApi {
  private constructor(private readonly api: APIRequestContext) {}

  /** A visitor who is not signed in. */
  static async open(): Promise<AppApi> {
    const api = await request.newContext({
      baseURL: BASE_URL,
      extraHTTPHeaders: { Origin: new URL(BASE_URL).origin },
    });
    const app = new AppApi(api);
    // Any response sets the csrf_token cookie; GET /health is the cheapest.
    await app.ok(await api.get("/api/v1/health"));
    return app;
  }

  /** Signed in, as the demo lecturer unless told otherwise. */
  static async signIn(email = DEMO_LECTURER, password = DEMO_PASSWORD): Promise<AppApi> {
    const app = await AppApi.open();
    await app.post("/api/v1/auth/login", { email, password });
    return app;
  }

  /** The id of the demo course. The demo lecturer also owns LOAD101 once the load test was set up. */
  async demoCourseId(): Promise<string> {
    const response = await this.ok(await this.api.get("/api/v1/courses"));
    const { items } = (await response.json()) as { items: { id: string; code: string }[] };
    const demo = items.find((course) => course.code === "DEMO101");
    if (!demo) throw new Error("There is no DEMO101 course: is the stack seeded?");
    return demo.id;
  }

  /** Adds a student to the course without emailing them (L3, Add a student). */
  async addStudent(courseId: string, email: string, name: string): Promise<CourseStudent> {
    const studentNumber = `E2E${Date.now().toString(36).toUpperCase()}`;
    const response = await this.post(`/api/v1/courses/${courseId}/members`, {
      name,
      student_id: studentNumber,
      email,
    });
    return (await response.json()) as CourseStudent;
  }

  /** Emails the student their invite (L3, Send invites). */
  async sendInvite(courseId: string, studentId: string): Promise<void> {
    await this.post(`/api/v1/courses/${courseId}/invites`, { student_ids: [studentId] });
  }

  /** Invites a co-owner lecturer or a tutor by email (L3, Invite staff). */
  async inviteStaff(courseId: string, email: string, role: "lecturer" | "tutor"): Promise<void> {
    await this.post(`/api/v1/courses/${courseId}/staff-invites`, { email, role });
  }

  /** The user id of a lecturer or tutor in the course (L3's people list), if they are in it. */
  async staffId(courseId: string, email: string): Promise<string | undefined> {
    const response = await this.ok(await this.api.get(`/api/v1/courses/${courseId}/people`));
    const { staff } = (await response.json()) as { staff: { id: string; email: string }[] };
    return staff.find((entry) => entry.email === email)?.id;
  }

  /** Takes someone out of the course again, so a run leaves the demo course as it found it. */
  async removeMember(courseId: string, userId: string): Promise<void> {
    await this.ok(
      await this.api.delete(`/api/v1/courses/${courseId}/members/${userId}`, { headers: await this.csrf() }),
    );
  }

  /** Accepts an invite as a new account (P2), from the token in the invite link. */
  async acceptInvite(token: string, name: string, password: string): Promise<void> {
    await this.post(`/api/v1/invites/${token}/accept`, { display_name: name, password });
  }

  /** Creates a course owned by whoever is signed in, and returns its id. */
  async createCourse(name: string): Promise<string> {
    const response = await this.post("/api/v1/courses", { name, code: "E2E101", term: "Test term", data_mode: "demo" });
    return ((await response.json()) as { id: string }).id;
  }

  /**
   * Deletes every course of whoever is signed in. For an account the test made
   * (newLecturer), never the demo lecturer. The API refuses a course in which a
   * student has started a viva.
   */
  async deleteOwnCourses(): Promise<void> {
    const response = await this.ok(await this.api.get("/api/v1/courses"));
    const { items } = (await response.json()) as { items: { id: string; code: string }[] };
    if (items.some((course) => course.code !== "E2E101")) throw new Error("Not only test courses: nothing was deleted");
    for (const { id } of items) {
      await this.ok(await this.api.delete(`/api/v1/courses/${id}`, { headers: await this.csrf() }));
    }
  }

  /** Creates an assignment (L2) and returns its id. */
  async createAssignment(
    courseId: string,
    { title, deadline, vivaOpensAt, vivaClosesAt }: { title: string; deadline: Date; vivaOpensAt: Date; vivaClosesAt: Date },
  ): Promise<string> {
    const response = await this.post(`/api/v1/courses/${courseId}/assignments`, {
      title,
      deadline: deadline.toISOString(),
      viva_opens_at: vivaOpensAt.toISOString(),
      viva_closes_at: vivaClosesAt.toISOString(),
    });
    return ((await response.json()) as { id: string }).id;
  }

  /** Changes the viva settings (L6); the timings lock once a viva has started. */
  async changeVivaSettings(assignmentId: string, settings: VivaSettings): Promise<void> {
    await this.ok(
      await this.api.patch(`/api/v1/assignments/${assignmentId}`, { data: { settings }, headers: await this.csrf() }),
    );
  }

  /** Adds a team to the assignment (L5) and returns its id. */
  async addTeam(assignmentId: string, name: string): Promise<string> {
    const response = await this.post(`/api/v1/assignments/${assignmentId}/teams`, { name });
    return ((await response.json()) as { id: string }).id;
  }

  /** Puts a student of the course in the team (L7). */
  async addTeamMember(teamId: string, userId: string): Promise<void> {
    await this.post(`/api/v1/teams/${teamId}/members`, { user_id: userId });
  }

  /** Maps every Git author of an imported repo to one student (L8). */
  async mapAllAuthors(repositoryId: string, userId: string): Promise<void> {
    const url = `/api/v1/repositories/${repositoryId}/authors`;
    const authors = (await (await this.ok(await this.api.get(url))).json()) as { id: string }[];
    const data = { authors: authors.map(({ id }) => ({ id, user_id: userId, ignored: false })) };
    await this.ok(await this.api.put(url, { data, headers: await this.csrf() }));
  }

  /** Generates the assignment's questions (L5) and waits for the job to finish. */
  async generateQuestions(assignmentId: string): Promise<void> {
    const started = await this.post(`/api/v1/assignments/${assignmentId}/questions/generate`, {});
    const { id } = (await started.json()) as { id: string };
    await expect
      .poll(
        async () => {
          const job = await this.ok(await this.api.get(`/api/v1/jobs/${id}`));
          return ((await job.json()) as { status: string }).status;
        },
        { message: "the question generation job", timeout: 45_000 },
      )
      .toBe("done");
  }

  /** Auto-selects a student's 8 questions, approves them (L9) and opens the viva (L5). */
  async approveAndOpenViva(assignmentId: string, studentId: string): Promise<void> {
    const selection = `/api/v1/students/${studentId}/questions/selection?assignment=${assignmentId}`;
    await this.post(selection, { action: "auto" });
    await this.post(selection, { action: "approve" });
    await this.post(`/api/v1/assignments/${assignmentId}/vivas/open`, { student_ids: [studentId] });
  }

  async dispose(): Promise<void> {
    await this.api.dispose();
  }

  private async post(url: string, data: unknown): Promise<APIResponse> {
    return this.ok(await this.api.post(url, { data, headers: await this.csrf() }));
  }

  private async csrf(): Promise<Record<string, string>> {
    const { cookies } = await this.api.storageState();
    const token = cookies.find((cookie) => cookie.name === "csrf_token")?.value;
    if (!token) throw new Error("No csrf_token cookie: the API context was not opened with AppApi.open()");
    return { "X-CSRF-Token": token };
  }

  private async ok(response: APIResponse): Promise<APIResponse> {
    expect(response.ok(), `${response.url()} answered ${response.status()}: ${await response.text()}`).toBe(true);
    return response;
  }
}
