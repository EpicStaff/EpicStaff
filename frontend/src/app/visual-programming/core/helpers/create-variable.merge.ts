/**
 * Pure helper for creating a new entry under the Start node's `initialState.variables`.
 *
 * `addVariableAtPath` is non-mutating: it structural-copies only along the written path,
 * leaves every sibling (including `persistent_variables`) alone, and auto-creates missing
 * intermediate objects so a path like `user.name` lands as `{ user: { name: value } }` on
 * an empty state.
 */

const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null && !Array.isArray(value);

/**
 * Returns a new state with `value` set under `variables.<segments…>`. Missing intermediate
 * segments are created as empty objects. The input is never mutated: every object on the
 * written path is a new reference; everything off that path is shared.
 *
 * New variables are created with the initial value `null`; the user edits the real value
 * afterwards in the Start-node panel.
 *
 * Caller is responsible for validating that the path is writable (no scalar parent, no
 * duplicate — see `create-variable.validator.ts`).
 */
export function addVariableAtPath(
    state: Record<string, unknown>,
    segments: string[],
    value: unknown
): Record<string, unknown> {
    if (segments.length === 0) return state;

    const existingVariables = isRecord(state['variables']) ? (state['variables'] as Record<string, unknown>) : {};

    const updatedVariables = writeAtPath(existingVariables, segments, value);

    return {
        ...state,
        variables: updatedVariables,
    };
}

function writeAtPath(container: Record<string, unknown>, segments: string[], value: unknown): Record<string, unknown> {
    const [head, ...rest] = segments;
    if (rest.length === 0) {
        return { ...container, [head]: value };
    }
    const existingChild = container[head];
    const childContainer = isRecord(existingChild) ? existingChild : {};
    return { ...container, [head]: writeAtPath(childContainer, rest, value) };
}
