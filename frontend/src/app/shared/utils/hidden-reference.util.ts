/** Why an item the user can't see is shown by its name alone, e.g. "You don't have access to this agent". */
export function hiddenReferenceReason(kind: string): string {
    return `You don't have access to this ${kind}`;
}
