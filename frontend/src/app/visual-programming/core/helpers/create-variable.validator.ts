/**
 * Path-only validation for creating a new variable from the Input List picker's empty state.
 *
 * Returns true when it is safe to write `variables.<segments…> = <value>`: every segment is a
 * valid identifier, no intermediate crumb is a scalar/array, and the full path does not already
 * exist. The picker uses this to decide whether to show the `＋ Create "<path>"` button under
 * the "No matching variables" line — no inline error is displayed, so error codes and messages
 * from earlier form-based iterations are gone.
 */

const IDENTIFIER_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null && !Array.isArray(value);

/**
 * `segments` is the proposed path under `variables` (empty list, empty strings and non-identifier
 * segments are all rejected). `state` is the Start node's `initialState` root (its `variables`
 * child may be missing or empty).
 *
 * Only Python-identifier-like segments (`^[A-Za-z_][A-Za-z0-9_]*$`) are accepted; array-index
 * syntax (`foo[0]`) is not supported for creation — existing variables with non-standard names
 * may be present in state, but cannot be created here.
 */
export function canCreateVariableAtPath(segments: string[], state: Record<string, unknown>): boolean {
    if (segments.length === 0) return false;
    if (segments.some((segment) => segment === '')) return false;
    for (const segment of segments) {
        if (!IDENTIFIER_RE.test(segment)) return false;
    }

    // Walk the intermediate segments: each must be absent (the merger will auto-create it) or an
    // object (we may descend into it). A scalar/array at any crumb blocks writing a child under it.
    let cursor: Record<string, unknown> = isRecord(state['variables'])
        ? (state['variables'] as Record<string, unknown>)
        : {};
    for (let i = 0; i < segments.length - 1; i++) {
        const child = cursor[segments[i]];
        if (child === undefined) {
            // Missing intermediate: merger will create it as `{}`. Stop walking — nothing exists
            // below this point, so the final segment cannot already exist either.
            return true;
        }
        if (!isRecord(child)) return false;
        cursor = child;
    }

    // Final segment: it must not already exist (as any value) at the cursor.
    const last = segments[segments.length - 1];
    return !Object.prototype.hasOwnProperty.call(cursor, last);
}
