import { HttpErrorResponse } from '@angular/common/http';
import { extractErrorCode, extractServerMessage } from '@shared/utils';

import { CDT_TREE_COPY } from './cdt-decision-tree.constants';

/**
 * The explain endpoint's error codes, each with what Explain Step and Explain All
 * say for it: 404 for a model that is gone (deleted, another organization's, or
 * unusable), 422 for one with no key whose every batch failed, 502 for a keyed
 * one that failed upstream, 504 for one that did not answer before the request
 * deadline.
 */
const EXPLAIN_ERROR_MESSAGES: ReadonlyMap<string, string> = new Map([
    ['cdt_explain_llm_config_not_found', CDT_TREE_COPY.explainModelGone],
    ['cdt_explain_llm_config_missing_key', CDT_TREE_COPY.explainNoApiKey],
    ['cdt_explain_upstream_failed', CDT_TREE_COPY.explainUpstreamFailed],
    ['cdt_explain_timed_out', CDT_TREE_COPY.explainTimedOut],
]);

/**
 * What a failed explain request says, for Explain Step and Explain All alike.
 * Keyed on the backend's error codes, not the status. No interceptor handles
 * these statuses; `forbidden` covers only 403. An invalid config shows the server's
 * own reason: it names the config and what to do (e.g. it is in the recycle bin).
 */
export function explainErrorMessage(error: HttpErrorResponse): string {
    const code = extractErrorCode(error);
    if (code === 'cdt_explain_llm_config_invalid') return extractServerMessage(error) ?? CDT_TREE_COPY.explainFailed;
    return (code && EXPLAIN_ERROR_MESSAGES.get(code)) || CDT_TREE_COPY.explainFailed;
}
