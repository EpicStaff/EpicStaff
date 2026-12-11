import { HttpErrorResponse } from '@angular/common/http';
import { extractErrorCode, extractHttpErrorMessage } from '@shared/utils';

/**
 * What a model dialog says when saving the model failed: a fixed text for a shared built-in model, which nobody may
 * change, else the server's own message; `fallback` when the failure says nothing readable.
 */
export function modelSaveErrorMessage(error: unknown, fallback: string): string {
    if (!(error instanceof HttpErrorResponse)) return fallback;
    if (extractErrorCode(error) === 'built_in_model_immutable') {
        return 'This model is a shared built-in and cannot be edited or deleted.';
    }
    return extractHttpErrorMessage(error, fallback);
}
