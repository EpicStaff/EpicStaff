import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { HttpStatus } from '@shared/models';
import { extractErrorCode, extractServerMessage } from '@shared/utils';
import { catchError, throwError } from 'rxjs';

import { ToastService } from '../../services/notifications';

const ORG_SAVE_IN_PROGRESS_CODE = 'org_save_in_progress';

/** True for the 409 the backend sends when another save of the organization holds its lock too long. */
export function isOrgSaveInProgress(error: unknown): boolean {
    return (
        error instanceof HttpErrorResponse &&
        error.status === HttpStatus.Conflict &&
        extractErrorCode(error) === ORG_SAVE_IN_PROGRESS_CODE
    );
}

/**
 * Tells the user about that 409 once, with the server's sentence, and passes the error on. Nothing was
 * written, so the caller keeps its unsaved state and stays quiet (`wasHandledByForbiddenInterceptor`).
 */
export const saveInProgressInterceptor: HttpInterceptorFn = (req, next) => {
    const toast = inject(ToastService);

    return next(req).pipe(
        catchError((err: HttpErrorResponse) => {
            if (isOrgSaveInProgress(err)) {
                toast.warning(extractServerMessage(err) ?? 'Another save is in progress. Try again in a moment.');
            }
            return throwError(() => err);
        })
    );
};
