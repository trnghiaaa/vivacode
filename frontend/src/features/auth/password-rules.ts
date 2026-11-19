/*
 * Password rules (design section 5, M1): at least 10 characters. The backend
 * also checks a list of common passwords and answers `validation_error` with
 * a message for the field, which the forms show under it.
 * Used by Reset password (P3) and Accept invite (P2).
 */
export const PASSWORD_MIN_LENGTH = 10;
