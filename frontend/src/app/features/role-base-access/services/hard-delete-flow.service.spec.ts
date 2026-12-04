import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { UserDeleteReport } from '@shared/models';
import { firstValueFrom, Observable, of, throwError } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { HardDeleteContent } from '../models/hard-delete-content.model';
import { HardDeleteFlowService, HardDeleteOptions } from './hard-delete-flow.service';

type DeleteRequest = (dryRun: boolean, verificationPhrase?: string) => Observable<UserDeleteReport>;

const OPTIONS: HardDeleteOptions = {
    title: 'Delete user permanently',
    verificationTarget: 'jane@example.com',
    successMessage: 'User deleted.',
    previewErrorFallback: 'Failed to preview user deletion.',
    deleteErrorFallback: 'Failed to delete user.',
};

const PREVIEW_REPORT: UserDeleteReport = { user_id: 42, affected_resources: { memberships: 2 } };

describe('HardDeleteFlowService', () => {
    let service: HardDeleteFlowService;
    let confirmationService: { confirm: ReturnType<typeof vi.fn> };
    let deleteFunction: ReturnType<typeof vi.fn<DeleteRequest>>;
    const buildContent = (): HardDeleteContent => ({ message: 'impact' });

    beforeEach(() => {
        confirmationService = { confirm: vi.fn() };
        deleteFunction = vi.fn<DeleteRequest>(() => of(PREVIEW_REPORT));

        TestBed.configureTestingModule({
            providers: [
                {
                    provide: ConfirmationDialogService,
                    useValue: confirmationService as unknown as ConfirmationDialogService,
                },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } as unknown as ToastService },
            ],
        });

        service = TestBed.inject(HardDeleteFlowService);
    });

    it('deletes for real with the verification phrase only after the user confirms', async () => {
        confirmationService.confirm.mockReturnValue(of(true));

        const result = await firstValueFrom(service.run(deleteFunction, buildContent, OPTIONS));

        expect(result).toBe(true);
        expect(deleteFunction.mock.calls).toEqual([[true], [false, 'delete-jane@example.com']]);
    });

    it('asks for the typed verification phrase and only previews when the user cancels', async () => {
        confirmationService.confirm.mockReturnValue(of(false));

        await firstValueFrom(service.run(deleteFunction, buildContent, OPTIONS), { defaultValue: undefined });

        expect(confirmationService.confirm.mock.calls[0][0]).toMatchObject({
            verification: { phrase: 'delete-jane@example.com' },
        });
        expect(deleteFunction.mock.calls).toEqual([[true]]);
    });

    it('reports failure when the confirmed deletion fails, so the caller keeps the row', async () => {
        confirmationService.confirm.mockReturnValue(of(true));
        deleteFunction.mockImplementation((dryRun: boolean) =>
            dryRun ? of(PREVIEW_REPORT) : throwError(() => new HttpErrorResponse({ status: 500 }))
        );

        const result = await firstValueFrom(service.run(deleteFunction, buildContent, OPTIONS));

        expect(result).toBe(false);
    });

    it('neither asks nor deletes when the preview fails', async () => {
        deleteFunction.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));

        const result = await firstValueFrom(service.run(deleteFunction, buildContent, OPTIONS));

        expect(result).toBe(false);
        expect(confirmationService.confirm).not.toHaveBeenCalled();
        expect(deleteFunction.mock.calls).toEqual([[true]]);
    });
});
