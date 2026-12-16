"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { apiRequest, type ApiError } from "@/lib/api/client";
import type {
  AcceptInviteRequest,
  LoginRequest,
  Me,
  PasswordResetConfirm,
  PasswordResetRequest,
} from "@/lib/api/types";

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

/** POST /auth/logout: ends the session. The caller then loads Sign in as a new page. */
export function useSignOut() {
  return useMutation<void, ApiError, void>({
    mutationFn: () => apiRequest<void>("/auth/logout", { method: "POST" }),
  });
}

/**
 * The user menu's Sign out, for staff and student pages: end the session,
 * then load Sign in as a new page, so nothing cached for this person stays
 * in memory. If the server cannot be reached the cookie may outlive the
 * click; Sign in is shown anyway, as the menu has no room for an error.
 */
export function useSignOutAction() {
  const signOut = useSignOut();
  return async () => {
    try {
      await signOut.mutateAsync();
    } catch {
      // Go to Sign in anyway.
    }
    // A full page load on purpose: it drops every cached answer at once.
    window.location.assign("/login"); // eslint-disable-line @next/next/no-location-assign-relative-destination
  };
}

/** POST /invites/{token}/accept: create the account (or sign in) and join the course (P2). */
export function useAcceptInvite(token: string) {
  const queryClient = useQueryClient();
  return useMutation<Me, ApiError, AcceptInviteRequest>({
    mutationFn: (body) =>
      apiRequest<Me>(`/invites/${encodeURIComponent(token)}/accept`, { method: "POST", body }),
    onSuccess: (me) => {
      queryClient.setQueryData(meQueryKey, me);
    },
  });
}

/** POST /auth/password-reset: emails a reset link if the account exists (P3 step 1). */
export function useRequestPasswordReset() {
  return useMutation<void, ApiError, PasswordResetRequest>({
    mutationFn: (body) => apiRequest<void>("/auth/password-reset", { method: "POST", body }),
  });
}

/** POST /auth/password-reset/confirm: sets the new password from the link (P3 step 2). */
export function useConfirmPasswordReset() {
  return useMutation<void, ApiError, PasswordResetConfirm>({
    mutationFn: (body) => apiRequest<void>("/auth/password-reset/confirm", { method: "POST", body }),
  });
}
