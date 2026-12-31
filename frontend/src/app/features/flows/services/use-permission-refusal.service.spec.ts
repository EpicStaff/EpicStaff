import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { throwError } from 'rxjs';

import { UsePermissionRefusalOperation, UsePermissionRefusalService } from './use-permission-refusal.service';

interface Outcome {
    error: unknown;
    completed: boolean;
}

describe('UsePermissionRefusalService', () => {
    let confirm: ReturnType<typeof vi.fn>;
    let service: UsePermissionRefusalService;

    beforeEach(() => {
        confirm = vi.fn();
        TestBed.configureTestingModule({
            providers: [{ provide: ConfirmationDialogService, useValue: { confirm } }],
        });
        service = TestBed.inject(UsePermissionRefusalService);
    });

    function run(failure: HttpErrorResponse, operation: UsePermissionRefusalOperation = 'copy'): Outcome {
        const outcome: Outcome = { error: undefined, completed: false };
        throwError(() => failure)
            .pipe(service.catchRefusal(operation))
            .subscribe({
                error: (error: unknown) => (outcome.error = error),
                complete: () => (outcome.completed = true),
            });
        return outcome;
    }

    function refusal(code: string): HttpErrorResponse {
        return new HttpErrorResponse({
            status: 403,
            error: { type: 'client_error', errors: [{ code, detail: 'Refused', attr: null, context: null }] },
        });
    }

    // The missing permission and its resource, as the caution names them (Run on flows, Use on secrets), and what
    // the message names as the reason (the content that needs it), so each refusal explains its own cause.
    it.each<[string, HttpErrorResponse, string, string, RegExp]>([
        ['over trigger nodes', refusal('flow_with_trigger_nodes_requires_use_permission'), 'Run', 'flows', /trigger/i],
        [
            'over code that reads secrets',
            refusal('code_with_secrets_requires_secrets_use_permission'),
            'Use',
            'secrets',
            /secret/i,
        ],
        ['over Human approval node approvers', refusal('approvers_need_run_permission'), 'Run', 'flows', /approver/i],
    ])(
        "explains the backend's refusal %s in an OK-only dialog, naming the missing permission, and completes silently",
        (_case, failure, permission, resource, reason) => {
            const outcome = run(failure);

            expect(confirm).toHaveBeenCalledExactlyOnceWith(
                expect.objectContaining({
                    message: expect.stringMatching(reason),
                    caution: expect.stringMatching(new RegExp(`${permission}\\b.*\\b${resource}\\b`)),
                    hideConfirm: true,
                })
            );
            expect(outcome).toEqual({ error: undefined, completed: true });
        }
    );

    // A file may name secrets in its settings too (a model config, a surface); everything else is refused over code.
    it.each<[UsePermissionRefusalOperation, string]>([
        ['import', 'This file contains code or settings that use secrets.'],
        ['partialImport', 'This file contains code or settings that use secrets.'],
        ['copy', 'This flow contains code that reads secrets.'],
        ['restore', 'This version contains code that reads secrets.'],
    ])('names what uses the secrets when the backend refuses %s', (operation, message) => {
        run(refusal('code_with_secrets_requires_secrets_use_permission'), operation);

        expect(confirm).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ message }));
    });

    it.each([
        [
            'the secrets refusal code on another status',
            new HttpErrorResponse({
                status: 400,
                error: {
                    type: 'client_error',
                    errors: [{ code: 'code_with_secrets_requires_secrets_use_permission', detail: 'Refused.' }],
                },
            }),
        ],
        [
            'the bulk-save trigger node 403',
            new HttpErrorResponse({
                status: 403,
                error: {
                    type: 'client_error',
                    errors: [{ code: 'trigger_nodes_require_use_permission', detail: 'Refused.' }],
                },
            }),
        ],
        [
            'another 403',
            new HttpErrorResponse({
                status: 403,
                error: { type: 'client_error', errors: [{ code: 'permission_denied', detail: 'Refused.' }] },
            }),
        ],
        [
            'the refusal code on another status',
            new HttpErrorResponse({
                status: 400,
                error: {
                    type: 'client_error',
                    errors: [{ code: 'flow_with_trigger_nodes_requires_use_permission', detail: 'Refused.' }],
                },
            }),
        ],
        ['a server error', new HttpErrorResponse({ status: 500 })],
    ])('passes %s through unchanged, without a dialog', (_case, failure) => {
        const outcome = run(failure);

        expect(confirm).not.toHaveBeenCalled();
        expect(outcome.error).toBe(failure);
    });
});
