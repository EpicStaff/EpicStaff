/** Whether both lists hold the same members, in any order. */
export function hasSameApprovers(first: readonly number[], second: readonly number[]): boolean {
    return first.length === second.length && first.every((id) => second.includes(id));
}
