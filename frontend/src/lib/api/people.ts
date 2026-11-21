"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import { courseQueryKey, coursesQueryKey } from "@/lib/api/courses";
import type {
  AddStudentRequest,
  CoursePeople,
  CourseStudent,
  InviteLink,
  SendInvitesRequest,
  SendInvitesResponse,
  StaffInviteRequest,
  StudentImportPreview,
  StudentImportResult,
} from "@/lib/api/types";

/*
 * People and invites hooks (L3, design section 12). The people list sits
 * under the course's key, so every change here refreshes the course too (its
 * header names the staff), and the course list's student count with it.
 */
export const peopleQueryKey = (courseId: string) => [...courseQueryKey(courseId), "people"] as const;

const coursePath = (courseId: string) => `/courses/${encodeURIComponent(courseId)}`;

/** GET /courses/{id}/people: students with their invite status, and staff. */
export function usePeople(courseId: string) {
  return useQuery<CoursePeople, ApiError>({
    queryKey: peopleQueryKey(courseId),
    queryFn: ({ signal }) => apiRequest<CoursePeople>(`${coursePath(courseId)}/people`, { signal }),
  });
}

/** Refreshes the course with its people, and the course list's counts. */
function useRefreshCourse(courseId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: courseQueryKey(courseId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey, exact: true }),
    ]);
}

/** POST /courses/{id}/members: add one student, without sending the invite. */
export function useAddStudent(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<CourseStudent, ApiError, Omit<AddStudentRequest, "role">>({
    mutationFn: (body) =>
      apiRequest<CourseStudent>(`${coursePath(courseId)}/members`, {
        method: "POST",
        body: { role: "student", ...body } satisfies AddStudentRequest,
      }),
    onSuccess: refresh,
  });
}

/** DELETE /courses/{id}/members/{userId}: remove a student or a member of staff. */
export function useRemoveMember(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<void, ApiError, string>({
    mutationFn: (userId) =>
      apiRequest<void>(`${coursePath(courseId)}/members/${encodeURIComponent(userId)}`, { method: "DELETE" }),
    onSuccess: refresh,
  });
}

/** POST /courses/{id}/invites: email invites to the given students. */
export function useSendInvites(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<SendInvitesResponse, ApiError, SendInvitesRequest>({
    mutationFn: (body) => apiRequest<SendInvitesResponse>(`${coursePath(courseId)}/invites`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /invites/{id}/resend: email the invite again. */
export function useResendInvite(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<void, ApiError, string>({
    mutationFn: (inviteId) => apiRequest<void>(`/invites/${encodeURIComponent(inviteId)}/resend`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/** POST /invites/{id}/link: a fresh link to copy and send another way. */
export function useInviteLink() {
  return useMutation<InviteLink, ApiError, string>({
    mutationFn: (inviteId) => apiRequest<InviteLink>(`/invites/${encodeURIComponent(inviteId)}/link`, { method: "POST" }),
  });
}

/** POST /courses/{id}/staff-invites: invite a co-owner lecturer or a tutor by email. */
export function useInviteStaff(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<void, ApiError, StaffInviteRequest>({
    mutationFn: (body) => apiRequest<void>(`${coursePath(courseId)}/staff-invites`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

function importForm(file: File, extra: Record<string, string>) {
  const form = new FormData();
  form.append("file", file);
  for (const [key, value] of Object.entries(extra)) form.append(key, value);
  return form;
}

/** POST /courses/{id}/students/import with dry_run: read the CSV and say what it would do. Saves nothing. */
export function usePreviewStudentImport(courseId: string) {
  return useMutation<StudentImportPreview, ApiError, File>({
    mutationFn: (file) =>
      apiRequest<StudentImportPreview>(`${coursePath(courseId)}/students/import`, {
        method: "POST",
        body: importForm(file, { dry_run: "true" }),
      }),
  });
}

/** POST /courses/{id}/students/import: save the CSV's students, skipping bad rows only when asked. */
export function useImportStudents(courseId: string) {
  const refresh = useRefreshCourse(courseId);
  return useMutation<StudentImportResult, ApiError, { file: File; skipInvalid: boolean }>({
    mutationFn: ({ file, skipInvalid }) =>
      apiRequest<StudentImportResult>(`${coursePath(courseId)}/students/import`, {
        method: "POST",
        body: importForm(file, { skip_invalid: String(skipInvalid) }),
      }),
    onSuccess: refresh,
  });
}
