import { MarketProposedKey, MarketSource } from '../models/market.model';

/** The pinned key that signed the `market.json` proposing a key. */
export interface MarketKeyEndorsement {
    keyId: string;
    /** `null` when the source no longer pins the endorsing key. */
    fingerprint: string | null;
}

/** Which of the source's pinned keys endorsed `key`; `null` when the server names none. */
export function endorsementOf(source: MarketSource, key: MarketProposedKey): MarketKeyEndorsement | null {
    const keyId = key.endorsed_by_key_id;
    if (keyId === null) return null;
    const pinned = source.pinned_keys.find((candidate) => candidate.key_id === keyId);
    return { keyId, fingerprint: pinned?.fingerprint ?? null };
}
