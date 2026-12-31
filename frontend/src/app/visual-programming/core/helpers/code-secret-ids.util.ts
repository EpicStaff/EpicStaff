import { DeclaredSecretRef, NodeType } from '@shared/models';

import { NodeModel } from '../models/node.model';

/**
 * A secret id as a node keeps it: `null` for a secret the user can't see (the backend reads it as null). Kept, not
 * dropped, so a hidden secret still locks the code and blocks pasting it.
 */
export type CodeSecretId = number | null;

/** The node secret ids of the code's declared secrets, hidden ones included as `null`. */
export function toCodeSecretIds(secrets: DeclaredSecretRef[] | undefined): CodeSecretId[] {
    return (secrets ?? []).map((secret) => secret.id);
}

/** The ids of the secrets the user can see: the ones the secrets field shows and the save sends. */
export function visibleSecretIds(secretIds: readonly CodeSecretId[] | undefined): number[] {
    return (secretIds ?? []).filter((secretId): secretId is number => secretId !== null);
}

/**
 * The picked secrets followed by the node's hidden ones, which the secrets field neither shows nor changes. The
 * save leaves the hidden ones out: the backend keeps every hidden link whatever the list says.
 */
export function withHiddenSecretIds(
    pickedSecretIds: readonly number[],
    nodeSecretIds: readonly CodeSecretId[] | undefined
): CodeSecretId[] {
    return [...pickedSecretIds, ...(nodeSecretIds ?? []).filter((secretId) => secretId === null)];
}

/** The secrets of a node's code block as the node keeps them: `secret_names` follows `secret_ids` position by position. */
type CodeSecrets = { readonly secret_ids?: readonly CodeSecretId[]; readonly secret_names?: readonly string[] };

/** The names of the code's secrets the user can't see, in order. The secrets field shows them locked. */
export function hiddenSecretNames(code: CodeSecrets | null | undefined): string[] {
    const names = code?.secret_names ?? [];
    return (code?.secret_ids ?? []).flatMap((secretId, index) =>
        secretId === null && names[index] !== undefined ? [names[index]] : []
    );
}

/**
 * The names of the picked secrets, one per id in order: from `nameOf` (the secrets list), else the name the code held
 * for it, else `secret #id`. Followed by `hiddenSecretNames`, they line up with `withHiddenSecretIds`.
 */
export function pickedSecretNames(
    pickedSecretIds: readonly number[],
    code: CodeSecrets | null | undefined,
    nameOf: (secretId: number) => string | undefined
): string[] {
    const names = code?.secret_names ?? [];
    const heldNames = new Map((code?.secret_ids ?? []).map((secretId, index) => [secretId, names[index]]));
    return pickedSecretIds.map((secretId) => nameOf(secretId) ?? heldNames.get(secretId) ?? `secret #${secretId}`);
}

/** The ids of the secrets the node's Python code reads (both blocks of a classification table); empty for other nodes. */
export function codeSecretIds(node: NodeModel): CodeSecretId[] {
    switch (node.type) {
        case NodeType.PYTHON:
            return node.data.secret_ids ?? [];
        case NodeType.WEBHOOK_TRIGGER:
            return node.data.python_code.secret_ids ?? [];
        case NodeType.CLASSIFICATION_TABLE:
            return [
                ...(node.data.table.pre_computation?.secret_ids ?? []),
                ...(node.data.table.post_computation?.secret_ids ?? []),
            ];
        default:
            return [];
    }
}
