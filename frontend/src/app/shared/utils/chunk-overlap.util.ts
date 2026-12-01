/**
 * The largest chunk overlap the server accepts for chunks of `chunkSize`: half of it, rounded down. Each chunk must
 * advance by at least half its size, which keeps the chunked output at most about twice the document.
 */
export function maxChunkOverlap(chunkSize: number): number {
    return Math.floor(chunkSize / 2);
}

/** The smallest chunk size `chunkOverlap` is at most half of. */
export function minChunkSizeForOverlap(chunkOverlap: number): number {
    return chunkOverlap * 2;
}
