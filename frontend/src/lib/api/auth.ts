"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type { LoginRequest, Me, Role } from "@/lib/api/types";

export const meQueryKey = ["me"] as const;

/** POST /auth/login. On success the backend sets the session cookie and answers with the user. */
export function useSignIn() {
  const queryClient = useQueryClient();
  return useMutation<Me, ApiError, LoginRequest>({
    mutationFn: (body) => apiRequest<Me>("/auth/login", { method: "POST", body }),
    onSuccess: (me) => {
      queryClient.setQueryData(meQueryKey, me);
    },
  });
}

/** Where each role lands after signing in (design section 13, routing rules). */
export function homeFor(role: Role): string {
  return role === "student" ? "/home" : "/courses";
}

/**
 * The `next` page to return to after signing in, or null when it is missing or
 * unsafe. Only paths on this site are allowed, so a crafted link cannot send
 * someone to another website after they sign in.
 */
export function safeNextPath(next: string | null | undefined): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  if (next === "/login" || next.startsWith("/login?") || next.startsWith("/api/")) return null;
  return next;
}
