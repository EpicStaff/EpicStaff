import { ReviewableEntry } from '../model/review-entry.model';

const CODE_CAUTION = 'After import, this code runs in your organization.';
const SECRETS_CAUTION = 'After import, the secrets of these tools and configs are sent to the services they use.';

/** What importing the entries the user has not reviewed leads to: code that runs, secrets that are sent, or both. */
export function unreviewedImportCaution(unreviewedEntries: ReviewableEntry[]): string {
    const cautions: string[] = [];
    if (unreviewedEntries.some((entry) => entry.kind === 'code')) cautions.push(CODE_CAUTION);
    if (unreviewedEntries.some((entry) => entry.kind !== 'code')) cautions.push(SECRETS_CAUTION);
    return cautions.join(' ');
}
