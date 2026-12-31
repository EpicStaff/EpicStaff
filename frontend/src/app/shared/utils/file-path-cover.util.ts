/** Whether `outer` covers `inner`: the same path, or a folder (its path ending in "/") holding it. */
export function coversPath(outer: string, inner: string): boolean {
    return outer === inner || (outer.endsWith('/') && inner.startsWith(outer));
}

/**
 * The row of `rows` that decides the item at `path`: its own row, else the nearest folder row above it; undefined when
 * none does (then nothing is given there).
 */
export function decidingRow<T extends { path: string }>(path: string, rows: readonly T[]): T | undefined {
    let nearest: T | undefined;
    for (const row of rows) {
        if (coversPath(row.path, path) && (!nearest || row.path.length > nearest.path.length)) nearest = row;
    }
    return nearest;
}
