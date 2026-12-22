import { EntityTypeResult, ImportResult } from '../../../../../core/models/import-result.model';
import { ReviewItem, SecretOutcome, SecretOutcomes } from '../../../../../core/models/review-item.model';

/** The entity type the review lists the secrets of the reviewed code under, as the import result does. */
export const SECRET_ENTITY_TYPE = 'Secret';

/** How the review's state pill shows what the import will do with a secret name. */
export interface SecretOutcomePill {
    label: string;
    /** The secret exists and will be bound: the pill reads as done; any other outcome asks for attention. */
    positive: boolean;
}

const SECRET_OUTCOME_PILLS: Record<SecretOutcome, SecretOutcomePill> = {
    bound: { label: 'Exists', positive: true },
    created: { label: 'Will be created', positive: false },
    not_found: { label: 'Not bound: no secret with this name', positive: false },
    in_recycle_bin: { label: 'Not bound: in recycle bin', positive: false },
    invalid_name: { label: 'Not bound: name not allowed', positive: false },
    not_referenceable: { label: 'Not bound: not allowed for this credential', positive: false },
};

/**
 * The pill for what the import will do with a name; null when the caller may not know (no outcomes), the outcomes do
 * not cover the name, or a newer server sends an outcome not known here.
 */
export function secretOutcomePill(name: string, secretOutcomes: SecretOutcomes | null): SecretOutcomePill | null {
    const outcome = secretOutcomeOf(name, secretOutcomes);
    // Own keys only: an outcome such as "constructor" must not read an object's prototype.
    if (outcome === undefined || !Object.hasOwn(SECRET_OUTCOME_PILLS, outcome)) return null;
    return SECRET_OUTCOME_PILLS[outcome as SecretOutcome];
}

/** Whether the import leaves a name unbound because the org's secret of that name sits in the recycle bin. */
export function isSecretInRecycleBin(name: string, secretOutcomes: SecretOutcomes | null): boolean {
    return secretOutcomeOf(name, secretOutcomes) === ('in_recycle_bin' satisfies SecretOutcome);
}

/** The outcome the server sent for a name, as sent; undefined when the caller may not know or it covers no such name. */
function secretOutcomeOf(name: string, secretOutcomes: SecretOutcomes | null): string | undefined {
    // Own keys only: a name such as "constructor" must not read an object's prototype.
    return secretOutcomes && Object.hasOwn(secretOutcomes, name) ? secretOutcomes[name] : undefined;
}

/** The secret names the code the review shows declares, as declared; a model config's secrets are no code. */
function reviewedCodeSecretNames(reviewItems: ReviewItem[]): string[] {
    return reviewItems.flatMap((item) => {
        if (item.kind === 'python_code_tool') return item.secret_names ?? [];
        if (item.kind === 'flow_node') return Object.values(item.secret_names ?? {}).flat();
        return [];
    });
}

/**
 * The secret names the import deals with, each once, sorted. With outcomes, exactly the names they cover: the server
 * leaves out the names of a tool the import reuses, as the import binds nothing for them. Without outcomes, the names
 * the reviewed code declares.
 */
export function reviewedSecretNames(reviewItems: ReviewItem[], secretOutcomes: SecretOutcomes | null): string[] {
    const names = secretOutcomes !== null ? Object.keys(secretOutcomes) : reviewedCodeSecretNames(reviewItems);
    return Array.from(new Set(names)).sort();
}

/**
 * The preview with the secrets of the reviewed code as one more entity type, so the review lists them as it lists the
 * file's entities: all of them under `created`, as the preview lists every entity. Unchanged when there are none.
 */
export function withSecretsEntry(importResult: ImportResult, secretNames: string[]): ImportResult {
    if (secretNames.length === 0) return importResult;
    const secrets: EntityTypeResult = {
        total: secretNames.length,
        created: { count: secretNames.length, items: secretNames.map((name) => ({ id: name, name })) },
        reused: { count: 0, items: [] },
    };
    return { ...importResult, [SECRET_ENTITY_TYPE]: secrets };
}

/**
 * The one line telling, when the caller may not learn which secrets exist, what the import does about a declared
 * name that has none; null when the outcomes are known or the reviewed code declares no name.
 */
export function secretsGeneralNote(
    reviewItems: ReviewItem[],
    secretOutcomes: SecretOutcomes | null,
    createsMissingSecrets: boolean
): string | null {
    if (secretOutcomes !== null || reviewedCodeSecretNames(reviewItems).length === 0) return null;
    return createsMissingSecrets
        ? 'Secrets that do not exist yet will be created with a placeholder value.'
        : 'Secrets that do not exist will not be bound.';
}

/** The warning naming the secrets the import will create with a placeholder value; null when it creates none. */
export function secretsPlaceholderWarning(secretOutcomes: SecretOutcomes | null): string | null {
    // The outcomes are keyed by name, so each name comes once.
    const names = Object.entries(secretOutcomes ?? {})
        .filter(([, outcome]) => outcome === 'created')
        .map(([name]) => name)
        .sort();
    if (names.length === 0) return null;
    return `This import will create secrets with a placeholder value: ${names.join(', ')}.`;
}
