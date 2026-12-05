import { pluralize } from '@shared/utils';

import { StorageZipSkipped } from '../models/storage.models';

const NOTHING_SKIPPED: StorageZipSkipped = { count: 0, names: [] };

/** The most left-out names a message lists. */
const MAX_SKIPPED_NAMES_SHOWN = 3;

/** The `X-Download-Manifest` header of a zip download; a missing or unreadable one is read as nothing left out. */
export function readZipManifest(header: string | null): StorageZipSkipped {
    if (!header) return NOTHING_SKIPPED;
    try {
        const skipped: unknown = (JSON.parse(header) as { skipped?: unknown }).skipped;
        if (!isZipSkipped(skipped)) return NOTHING_SKIPPED;
        return { count: skipped.count, names: skipped.names };
    } catch {
        return NOTHING_SKIPPED;
    }
}

/**
 * Warning toast text for the files a zip download left out, or null when it left out none.
 *
 *  { count: 1, names: ['a.txt'] }  → "1 file was left out of the download because you can't export it: a.txt."
 *  { count: 5, names: [4 names] }  → "5 files were left out … you can't export them: a, b, c and 2 more."
 */
export function zipSkippedMessage(skipped: StorageZipSkipped): string | null {
    if (skipped.count === 0) return null;
    const single = skipped.count === 1;
    const sentence =
        `${pluralize(skipped.count, 'file', 'files')} ${single ? 'was' : 'were'} left out of the download ` +
        `because you can't export ${single ? 'it' : 'them'}`;
    if (skipped.names.length === 0) return `${sentence}.`;
    const shown = skipped.names.slice(0, MAX_SKIPPED_NAMES_SHOWN);
    const more = skipped.count - shown.length;
    return `${sentence}: ${shown.join(', ')}${more > 0 ? ` and ${more} more` : ''}.`;
}

function isZipSkipped(value: unknown): value is StorageZipSkipped {
    const candidate = value as Partial<StorageZipSkipped> | null;
    return (
        typeof candidate?.count === 'number' &&
        Array.isArray(candidate.names) &&
        candidate.names.every((name) => typeof name === 'string')
    );
}
