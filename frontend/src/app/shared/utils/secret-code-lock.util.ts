export const SECRET_CODE_NEEDS_USE_MESSAGE =
    "This code reads secrets you can't use. Editing it requires the Use permission on each of them.";

export const SECRET_CODE_COPY_NEEDS_USE_MESSAGE =
    "This code reads secrets you can't use. Copying it requires the Use permission on each of them.";

/**
 * The backend refuses changing Python code that reads a secret the user may not use (its code, entrypoint, venv,
 * global kwargs) and copying it: the secrets are handed to that code at run time. Each secret is judged by its own
 * Use action; a secret the user can't see (its id reads as null) is one they can't use. Whatever holds the code
 * (a tool, a flow node) keeps its other fields editable.
 */
export function isSecretCodeLocked(
    secretIds: readonly (number | null)[],
    canUseSecret: (secretId: number) => boolean
): boolean {
    return secretIds.some((secretId) => secretId === null || !canUseSecret(secretId));
}
