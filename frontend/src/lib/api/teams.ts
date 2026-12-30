"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { assignmentQueryKey } from "@/lib/api/assignments";
import { apiRequest, type ApiError } from "@/lib/api/client";
import { coursesQueryKey } from "@/lib/api/courses";
import { deleteMutationKey } from "@/lib/api/deleted";
import type {
  AddTeamMemberRequest,
  AssignmentDetail,
  GitAuthor,
  Job,
  MoveTeamMemberRequest,
  SaveAuthorsRequest,
  SaveRepositoryRequest,
  TeamDetail,
} from "@/lib/api/types";

/*
 * Team and repo setup hooks (L7, design section 12). Every change refreshes
 * the team, and the assignment and courses too, since its pipeline (L5) and
 * the course progress (L2) follow the team.
 */
export const teamQueryKey = (teamId: string) => ["teams", teamId] as const;
/** Under the team, so refreshing the team refreshes its authors too. */
export const authorsQueryKey = (teamId: string, repositoryId: string) =>
  [...teamQueryKey(teamId), "authors", repositoryId] as const;

const teamPath = (teamId: string) => `/teams/${encodeURIComponent(teamId)}`;

/** GET /teams/{id}: members, repository, the latest import and what is locked. */
export function useTeam(teamId: string | undefined) {
  return useQuery<TeamDetail, ApiError>({
    queryKey: teamQueryKey(teamId ?? ""),
    queryFn: ({ signal }) => apiRequest<TeamDetail>(teamPath(teamId!), { signal }),
    enabled: teamId !== undefined,
  });
}

function useRefreshTeam(team: { id: string; assignmentId: string }) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: teamQueryKey(team.id) }),
      queryClient.invalidateQueries({ queryKey: assignmentQueryKey(team.assignmentId) }),
      queryClient.invalidateQueries({ queryKey: coursesQueryKey }),
    ]);
}

type TeamRef = { id: string; assignmentId: string };

/** POST /teams/{id}/members: add a student who is in no team yet. */
export function useAddMember(team: TeamRef) {
  const refresh = useRefreshTeam(team);
  return useMutation<void, ApiError, string>({
    mutationFn: (userId) => apiRequest<void>(`${teamPath(team.id)}/members`, {
        method: "POST",
        body: { user_id: userId } satisfies AddTeamMemberRequest,
      }),
    onSuccess: refresh,
  });
}

/** DELETE /teams/{id}/members/{userId}: take a student out of the team. */
export function useRemoveTeamMember(team: TeamRef) {
  const refresh = useRefreshTeam(team);
  return useMutation<void, ApiError, string>({
    mutationFn: (userId) =>
      apiRequest<void>(`${teamPath(team.id)}/members/${encodeURIComponent(userId)}`, { method: "DELETE" }),
    onSuccess: refresh,
  });
}

/** POST /teams/{id}/members/{userId}/move: move a student, with their Git emails, to another team (M2). */
export function useMoveMember(team: TeamRef) {
  const refresh = useRefreshTeam(team);
  return useMutation<void, ApiError, { userId: string; teamId: string }>({
    mutationFn: ({ userId, teamId }) =>
      apiRequest<void>(`${teamPath(team.id)}/members/${encodeURIComponent(userId)}/move`, {
        method: "POST",
        body: { team_id: teamId } satisfies MoveTeamMemberRequest,
      }),
    onSuccess: refresh,
  });
}

/**
 * DELETE /teams/{id}: the team with its repository, and its students'
 * questions and unstarted vivas for the assignment (M2). Owner and co-owners;
 * once a viva has started in the assignment, only a team with no members and no
 * repository. The assignment drops it at once, then reloads. The page then
 * leaves with useLeaveDeleted.
 */
export function useDeleteTeam(team: TeamRef) {
  const queryClient = useQueryClient();
  const refresh = useRefreshTeam(team);
  return useMutation<void, ApiError, void>({
    mutationKey: deleteMutationKey(team.id),
    mutationFn: () => apiRequest<void>(teamPath(team.id), { method: "DELETE" }),
    onSuccess: () => {
      queryClient.setQueryData<AssignmentDetail>(
        assignmentQueryKey(team.assignmentId),
        (assignment) => {
          const deleted = assignment?.teams.find((t) => t.id === team.id);
          if (!assignment || !deleted) return assignment;
          return {
            ...assignment,
            teams: assignment.teams.filter((t) => t !== deleted),
            // A student names their team, and names are unique in an assignment.
            students: assignment.students.map((s) => (s.team === deleted.name ? { ...s, team: null } : s)),
          };
        },
      );
      void queryClient.invalidateQueries({ queryKey: assignmentQueryKey(team.assignmentId) });
      void queryClient.invalidateQueries({ queryKey: coursesQueryKey });
    },
    // It changed while this page was open: a viva has started, or it is gone or no longer theirs.
    onError: (error) => (error.code === "conflict" || error.code === "not_found" ? refresh() : undefined),
  });
}

/** POST /teams/{id}/repository: save the repository and start importing it. Answers with the import job. */
export function useSaveRepository(team: TeamRef) {
  const refresh = useRefreshTeam(team);
  return useMutation<Job, ApiError, SaveRepositoryRequest>({
    mutationFn: (body) => apiRequest<Job>(`${teamPath(team.id)}/repository`, { method: "POST", body }),
    onSuccess: refresh,
  });
}

/** POST /jobs/{id}/retry: run a failed import again (up to 3 times). */
export function useRetryImport(team: TeamRef) {
  const refresh = useRefreshTeam(team);
  return useMutation<Job, ApiError, string>({
    mutationFn: (jobId) => apiRequest<Job>(`/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }),
    onSuccess: refresh,
  });
}

/**
 * GET /repositories/{id}/authors: every Git name and email found, mapped or
 * not. `ready` once the import has read the history; until then it waits.
 */
export function useAuthors(teamId: string, repositoryId: string | undefined, ready: boolean) {
  return useQuery<GitAuthor[], ApiError>({
    queryKey: authorsQueryKey(teamId, repositoryId ?? ""),
    queryFn: ({ signal }) =>
      apiRequest<GitAuthor[]>(`/repositories/${encodeURIComponent(repositoryId!)}/authors`, { signal }),
    enabled: repositoryId !== undefined && ready,
  });
}

/** PUT /repositories/{id}/authors: save the mapping of every author. */
export function useSaveAuthors(team: TeamRef, repositoryId: string) {
  const refresh = useRefreshTeam(team);
  return useMutation<GitAuthor[], ApiError, SaveAuthorsRequest>({
    mutationFn: (body) =>
      apiRequest<GitAuthor[]>(`/repositories/${encodeURIComponent(repositoryId)}/authors`, { method: "PUT", body }),
    onSuccess: refresh,
  });
}
