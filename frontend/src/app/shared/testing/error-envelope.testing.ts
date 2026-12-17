import type { ApiErrorDetail } from '@shared/models';

/** A failed request's body as the backend sends it: one error with its code, its sentence, its place and its data. */
export function errorEnvelope(
    code: string,
    detail: string,
    context: Record<string, unknown> | null = null,
    attr: string | null = null
): { type: 'client_error'; errors: ApiErrorDetail[] } {
    return { type: 'client_error', errors: [{ code, detail, attr, context }] };
}

/** What a refusal on items carries besides its sentence; a key left out is empty. */
export interface EntityRefusalItems {
    denied_entities?: readonly object[];
    has_hidden_denied_entities?: boolean;
    more_denied_count?: number;
}

/** A refusal on items (`entity_permission_denied` unless `code` says otherwise): its sentence and the items it names. */
export function entityRefusalEnvelope(
    detail: string,
    items: EntityRefusalItems = {},
    code = 'entity_permission_denied'
): { type: 'client_error'; errors: ApiErrorDetail[] } {
    return errorEnvelope(code, detail, {
        denied_entities: [],
        has_hidden_denied_entities: false,
        more_denied_count: 0,
        ...items,
    });
}
