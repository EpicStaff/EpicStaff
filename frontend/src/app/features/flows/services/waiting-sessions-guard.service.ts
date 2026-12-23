import { HttpErrorResponse } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ConfirmationDialogService } from '@shared/components';
import { HttpStatus } from '@shared/models';
import { escapeHtml, extractErrorCode, extractErrorContext } from '@shared/utils';
import { catchError, EMPTY, map, Observable, switchMap, throwError } from 'rxjs';

/** The code a save, restore or bin is refused with while sessions of the flow wait for approval. */
export const WAITING_SESSIONS_EXIST = 'waiting_sessions_exist';

/** A refusal for sessions waiting for approval, with their number when the backend gave it. */
export interface WaitingSessionsRefusal {
    count: number | undefined;
}

/** The refusal in `error` when the request was refused for waiting sessions; null when it failed for another reason. */
export function waitingSessionsRefusal(error: unknown): WaitingSessionsRefusal | null {
    if (!(error instanceof HttpErrorResponse) || error.status !== HttpStatus.Conflict) return null;
    if (extractErrorCode(error) !== WAITING_SESSIONS_EXIST) return null;
    const count = extractErrorContext(error)?.['count'];
    return { count: typeof count === 'number' ? count : undefined };
}

/** The dialog text for `count` waiting sessions across `flowCount` flows; `undefined` when the number is not known. */
export function waitingSessionsMessage(count: number | undefined, flowCount: number): string {
    const flows = flowCount > 1 ? 'the selected flows' : 'this flow';
    if (count === undefined) {
        return `Sessions of ${flows} are waiting for approval. Continuing stops them.`;
    }
    if (count === 1) {
        return `1 session of ${flows} is waiting for approval. Continuing stops it.`;
    }
    return `${escapeHtml(String(count))} sessions of ${flows} are waiting for approval. Continuing stops them.`;
}

/**
 * Changing a flow (save, version restore, bin) while its sessions wait for approval stops them, so the backend
 * refuses the change until it is told to go on. This asks the user, then sends the change again with that flag.
 */
@Injectable({
    providedIn: 'root',
})
export class WaitingSessionsGuardService {
    private readonly confirmationDialog = inject(ConfirmationDialogService);

    /**
     * Sends `request(false)`. When the backend refuses it for waiting sessions, asks whether to stop them: on yes,
     * sends `request(true)`; on cancel, completes without emitting. Any other error goes on to the caller.
     * With `knownCount` above zero (a dry run reported the sessions) it asks before the first request instead.
     * `flowCount` is how many flows the change covers; above one the dialog speaks of "the selected flows".
     */
    public send<T>(
        request: (stopWaitingSessions: boolean) => Observable<T>,
        knownCount = 0,
        flowCount = 1
    ): Observable<T> {
        if (knownCount > 0) {
            return this.confirmStop(knownCount, flowCount).pipe(switchMap((stop) => (stop ? request(true) : EMPTY)));
        }
        return request(false).pipe(
            catchError((error: unknown) => {
                const refusal = waitingSessionsRefusal(error);
                if (refusal === null) return throwError(() => error);
                return this.confirmStop(refusal.count, flowCount).pipe(
                    switchMap((stop) => (stop ? request(true) : EMPTY))
                );
            })
        );
    }

    private confirmStop(count: number | undefined, flowCount: number): Observable<boolean> {
        return this.confirmationDialog
            .confirmWithOptions({
                title: 'Stop waiting sessions?',
                message: waitingSessionsMessage(count, flowCount),
                confirmText: 'Stop and continue',
                cancelText: 'Cancel',
                type: 'warning',
            })
            .pipe(map((result) => result !== 'close' && result.confirmed));
    }
}
