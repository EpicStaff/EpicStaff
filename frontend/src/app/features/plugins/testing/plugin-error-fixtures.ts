import { ApiErrorDetail } from '@shared/models';

/** An error answer as every endpoint sends it: whose fault it is (a 4xx or a 5xx), and each error it reports. */
export interface ApiErrorBody {
    type: 'client_error' | 'server_error';
    errors: ApiErrorDetail[];
}

/** One error the answer reports; it belongs to the whole request unless `attr` names a field. */
export interface ErrorBodyOptions {
    attr?: string | null;
    context?: Record<string, unknown> | null;
    /** `server_error` for a 5xx answer. */
    type?: ApiErrorBody['type'];
}

/** A refusal with one error: its `code` and the server's sentence about it. */
export function buildErrorBody(code: string, detail: string, options: ErrorBodyOptions = {}): ApiErrorBody {
    return {
        type: options.type ?? 'client_error',
        errors: [{ code, detail, attr: options.attr ?? null, context: options.context ?? null }],
    };
}

/**
 * A refusal that lists problems (a refused package, an invalid market file, refused CA certificates): one error per
 * problem, all under the same `code`, each at the place `attr` names.
 */
export function buildProblemListErrorBody(
    code: string,
    problems: readonly (readonly [attr: string | null, detail: string])[],
    type: ApiErrorBody['type'] = 'client_error'
): ApiErrorBody {
    return {
        type,
        errors: problems.map(([attr, detail]) => ({ code, detail, attr, context: null })),
    };
}
