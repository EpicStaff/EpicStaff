import { ENTITY_TYPE_LABELS } from '@shared/constants';
import { FLOW_NODE_TYPE_LABELS } from '@shared/models';

import {
    EntityTypeResult,
    ImportResult,
    ImportResultItem,
    MissingImportSecret,
    MissingImportSecretReason,
} from './import-result.model';
import { mapBackendNodeType } from './review-item.model';

/** What an import did about the secrets its code reads: the placeholders it created and the names it left unbound. */
export interface ImportSecretsReport {
    created: ImportResultItem[];
    missing: MissingImportSecret[];
}

/** Long enough to read a list of secret names; the toast shows the whole text. */
export const SECRETS_WARNING_DURATION_MS = 12_000;

/** Why a secret name the imported code reads was (or would be) left unbound, in words. */
export const MISSING_SECRET_REASON_TEXT: Record<MissingImportSecretReason, string> = {
    not_found: 'no secret with this name',
    in_recycle_bin: 'the secret is in the recycle bin',
    invalid_name: 'the name is not allowed',
    not_referenceable: 'this credential may not use it',
};

/** A reason a newer server sends that this frontend does not know yet. */
const UNKNOWN_MISSING_SECRET_REASON_TEXT = 'not bound';

const CLASSIFICATION_DECISION_TABLE_NODE = 'ClassificationDecisionTableNode';

/** A Classification Decision Table's code fields in words, so its two entries for one node differ. */
const CLASSIFICATION_DECISION_TABLE_CODE_FIELD_TEXT: Record<string, string> = {
    pre_python_code: 'pre-computation code',
    post_python_code: 'post-computation code',
};

const CREATED_SECRETS_LEAD = 'Secrets created with a placeholder value:';

const MISSING_SECRETS_LEAD = 'Secrets not bound:';

/**
 * The `Secret` entry of an import's result: at its top level for an import, inside `summary` for a node paste.
 * Undefined when the import neither created nor bound a secret (or the result is not an object).
 */
export function importSecretsEntry(result: unknown): EntityTypeResult | undefined {
    if (!isObject(result)) return undefined;
    const summary = isObject(result['summary']) ? result['summary'] : result;
    const entry = summary['Secret'];
    return isObject(entry) ? (entry as unknown as EntityTypeResult) : undefined;
}

/**
 * The placeholders an import created and the names it left unbound; empty for a result without them (or a result
 * that is not an object). The secrets it reused already held their values, so they are not part of it.
 */
export function importSecretsReport(result: unknown): ImportSecretsReport {
    if (!isObject(result)) return { created: [], missing: [] };
    const { missing_secrets } = result as Pick<ImportResult, 'missing_secrets'>;
    return {
        created: importSecretsEntry(result)?.created.items ?? [],
        missing: Array.isArray(missing_secrets) ? missing_secrets : [],
    };
}

export function hasImportSecretsReport(report: ImportSecretsReport): boolean {
    return report.created.length > 0 || report.missing.length > 0;
}

/** An entity type of an import result or a flow node type of the file, named as the user knows it. */
export function importEntityTypeLabel(entityType: string): string {
    const nodeType = mapBackendNodeType(entityType);
    return ENTITY_TYPE_LABELS[entityType] ?? (nodeType && FLOW_NODE_TYPE_LABELS[nodeType]) ?? entityType;
}

/** What to do about the created placeholders: only a user who can find a secret and update it can enter its value. */
function createdSecretsFollowUp(canEnterValues: boolean): string {
    return canEnterValues
        ? 'Enter the real values in Settings → Secrets.'
        : 'Ask someone who can update secrets to enter the real values.';
}

/** One secret name left unbound, as "<owner> — <secret name>: <reason>". */
export function describeMissingSecret(entry: MissingImportSecret): string {
    const reason = MISSING_SECRET_REASON_TEXT[entry.reason] ?? UNKNOWN_MISSING_SECRET_REASON_TEXT;
    return `${missingSecretOwner(entry)} — ${entry.secret_name}: ${reason}`;
}

/** The whole report as one plain-text warning; null when the import created and left out nothing. */
export function importSecretsWarning(report: ImportSecretsReport, canEnterValues: boolean): string | null {
    const sentences: string[] = [];
    if (report.created.length > 0) {
        const names = report.created.map((secret) => secret.name).join(', ');
        sentences.push(`${CREATED_SECRETS_LEAD} ${names}. ${createdSecretsFollowUp(canEnterValues)}`);
    }
    if (report.missing.length > 0) {
        sentences.push(`${MISSING_SECRETS_LEAD} ${report.missing.map(describeMissingSecret).join('; ')}.`);
    }
    return sentences.length > 0 ? sentences.join(' ') : null;
}

function isObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** The node or tool whose code reads the secret; the file is untrusted, so the name may be missing or empty. */
function missingSecretOwner(entry: MissingImportSecret): string {
    const owner = entry.name || importEntityTypeLabel(entry.entity_type);
    if (entry.entity_type !== CLASSIFICATION_DECISION_TABLE_NODE) return owner;
    return `${owner} (${CLASSIFICATION_DECISION_TABLE_CODE_FIELD_TEXT[entry.field] ?? entry.field})`;
}
