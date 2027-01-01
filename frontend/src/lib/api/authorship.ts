"use client";

import { useQuery } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import { teamQueryKey } from "@/lib/api/teams";
import type { AuthorshipOverview, FileAuthorship } from "@/lib/api/types";

/*
 * Who wrote the team's code, read in the browser (design section 12), for
 * choosing the lines of a question written by hand (L9, S8). The authorship
 * map (L8) reads the same routes on the server. Under the team, so refreshing
 * the team refreshes its authorship too.
 */
const authorshipQueryKey = (teamId: string, repositoryId: string) =>
  [...teamQueryKey(teamId), "authorship", repositoryId] as const;
const authorshipPath = (repositoryId: string) => `/repositories/${encodeURIComponent(repositoryId)}/authorship`;

/** GET /repositories/{id}/authorship: the files of the repository, and each student's share of them. */
export function useAuthorship(teamId: string, repositoryId: string | undefined) {
  return useQuery<AuthorshipOverview, ApiError>({
    queryKey: authorshipQueryKey(teamId, repositoryId ?? ""),
    queryFn: ({ signal }) => apiRequest<AuthorshipOverview>(authorshipPath(repositoryId!), { signal }),
    enabled: repositoryId !== undefined,
  });
}

/** GET /repositories/{id}/authorship?file=: one file's code, who wrote each line, and its functions. */
export function useFileAuthorship(teamId: string, repositoryId: string, path: string) {
  return useQuery<FileAuthorship, ApiError>({
    queryKey: [...authorshipQueryKey(teamId, repositoryId), path],
    queryFn: ({ signal }) =>
      apiRequest<FileAuthorship>(`${authorshipPath(repositoryId)}?file=${encodeURIComponent(path)}`, { signal }),
    enabled: path !== "",
  });
}
